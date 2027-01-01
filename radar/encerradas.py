"""Licitações de sistemas já encerradas: quem ganhou, por quanto, e os documentos da disputa (ata, resultado).

O robô (coletor) chama `atualizar` a cada rodada: marca quais licitações do banco são de sistemas, busca no PNCP o
resultado das que já fecharam (vencedor e valor de cada item) e a lista de arquivos (onde fica a ata).
`importar` traz licitações antigas pelo número do PNCP (ex.: as de sistemas de 2026 da varredura), para o histórico:

    python -m radar.encerradas                       # rodada normal (o coletor já chama)
    python -m radar.encerradas --importar dados/sistemas_2026_ids.csv

O PNCP só tem o vencedor de cada item (e, no registro de preços, os demais classificados). Quem mais disputou, os
lances e por que alguém foi desclassificado ficam na ata da sessão, que aparece entre os arquivos.
"""
import argparse
import csv
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from . import acesso, db, modulos, pncp, portal_ce, servicos

MIGRACOES = [
    "ALTER TABLE compras ADD COLUMN IF NOT EXISTS eh_sistema boolean",
    "ALTER TABLE compras ADD COLUMN IF NOT EXISTS historico boolean NOT NULL DEFAULT false",
    "ALTER TABLE compras ADD COLUMN IF NOT EXISTS valor_homologado numeric",
    "ALTER TABLE compras ADD COLUMN IF NOT EXISTS resultado_em timestamptz",
    "ALTER TABLE compras ADD COLUMN IF NOT EXISTS resultado_ok boolean NOT NULL DEFAULT false",
    # última busca do contrato assinado no PNCP (quando o órgão não manda o resultado por item)
    "ALTER TABLE compras ADD COLUMN IF NOT EXISTS contrato_em timestamptz",
    """CREATE TABLE IF NOT EXISTS compra_resultados (
         compra_id text REFERENCES compras(id) ON DELETE CASCADE, item int, seq int, fornecedor text, cnpj_forn text,
         porte text, quantidade numeric, valor_unit numeric, valor_total numeric, ordem int, situacao text, data date,
         PRIMARY KEY (compra_id, item, seq))""",
    "CREATE INDEX IF NOT EXISTS compras_sistema_enc ON compras (encerramento) WHERE eh_sistema",
    # como a licitação estava aberta para entrar, lido à mão nos documentos (ex.: as 585 dispensas de 2026)
    "CREATE TABLE IF NOT EXISTS acesso_conhecido (compra_id text PRIMARY KEY, acesso text)",
] + acesso.MIGRACOES

# Como deu para entrar em cada licitação (c = compras, acesso_provas p, acesso_conhecido k).
# Regra (Lucas, 16/12/2026): dispensa só conta como disputável com PROVA; sem prova, fica escondida.
#   lances    = pregão/concorrência ou dispensa com disputa no PNCP
#   fechada   = proposta fechada (sem lances)
#   aviso     = o radar viu aberta (prazo de propostas no PNCP), ou o documento convida os interessados com prazo
#               e chegou ao PNCP antes do prazo (radar/acesso.py)
#   tarde     = tinha aviso com prazo, mas o PNCP só recebeu depois do prazo (Groaíras: publicado já com o vencedor)
#   direta    = dispensa sem aviso, lida no documento (13/12)
#   sem_prova = nenhum documento prova que era aberta (ou ainda não lido)
# O título do arquivo ("DISPENSA SEM CONCORRENCIA" do SILGOV/UMUPP) não prova nada: vale para aberta e para fechada.
ACESSO_SQL = """CASE
    WHEN c.modalidade_id <> 8 THEN CASE WHEN c.disputa = 'Fechado' THEN 'fechada' ELSE 'lances' END
    WHEN c.disputa ILIKE '%%com disputa%%' THEN 'lances'
    WHEN NOT c.historico AND c.encerramento IS NOT NULL THEN 'aviso'
    WHEN p.acesso IS NOT NULL THEN p.acesso
    WHEN k.acesso = 'direta' THEN 'direta'
    ELSE 'sem_prova' END"""
# junte assim na consulta: FROM compras c LEFT JOIN acesso_provas p ON ... LEFT JOIN acesso_conhecido k ON ...
ACESSO_JOIN = """LEFT JOIN acesso_provas p ON p.compra_id = c.id LEFT JOIN acesso_conhecido k ON k.compra_id = c.id"""
ACESSO_NOME = {"lances": "Disputa com lances", "fechada": "Proposta fechada", "aviso": "Aviso público (proposta)",
               "tarde": "Aviso só chegou ao PNCP depois do prazo", "direta": "Direta, sem aviso",
               "sem_prova": "Sem prova de que era aberta"}
DISPUTAVEIS = ("lances", "fechada", "aviso")

# Depois de tanto tempo sem resultado no PNCP, não desiste: passa a conferir só 1x por semana
# (muito órgão manda a homologação ao PNCP meses depois, ex.: cotações do Estado)
DESISTE_DIAS = 150


def tirar_revenda(conn):
    """Revenda de licença de outra empresa (Office, antivírus, Power BI...) não é sistema que a gente entrega:
    eh_sistema = false, e assim some do Raio-X, do Acompanhando e dos alertas."""
    rows = conn.execute("""
        SELECT c.id, c.objeto, (SELECT left(string_agg(ci.descricao, ' | ' ORDER BY ci.numero), 4000)
                                FROM compra_itens ci WHERE ci.compra_id = c.id)
        FROM compras c WHERE c.eh_sistema IS NOT FALSE AND c.objeto IS NOT NULL""").fetchall()
    ids = [i for i, obj, itens in rows if modulos.e_terceiro(obj, itens)]
    if ids:
        conn.execute("UPDATE compras SET eh_sistema = false WHERE id = ANY(%s)", (ids,))
    conn.commit()
    return len(ids)


def tirar_outra_coisa(conn):
    """Regra nova vale para trás: a que já estava marcada como sistema, mas cujo objeto compra outra coisa, sai também.
    A que foi selecionada à mão fica."""
    rows = conn.execute("SELECT id, objeto FROM compras WHERE eh_sistema AND NOT selecionada AND objeto IS NOT NULL").fetchall()
    ids = [i for i, obj in rows if servicos.objeto_de_outra_coisa(obj)]
    if ids:
        conn.execute("UPDATE compras SET eh_sistema = false WHERE id = ANY(%s)", (ids,))
    conn.commit()
    return len(ids)


def tirar_fora(conn):
    """Compras conferidas uma a uma que não são sistema nosso (equipamento, licença de terceiro, outro serviço)."""
    with open(db.RAIZ / "dados" / "fora_sistemas.csv", encoding="utf-8") as f:
        ids = [r["id_pncp"] for r in csv.DictReader(f, delimiter=";")]
    conn.execute("UPDATE compras SET eh_sistema = false WHERE id = ANY(%s) AND eh_sistema IS NOT FALSE", (ids,))
    conn.commit()


def preparar(conn):
    _migrar(conn)
    if not conn.execute("SELECT 1 FROM acesso_conhecido LIMIT 1").fetchone():
        arq = db.RAIZ / "dados" / "acesso_dispensas_2026.csv"
        if arq.exists():
            with open(arq, encoding="utf-8") as f:
                linhas = [(r["id_pncp"], r["acesso"]) for r in csv.DictReader(f, delimiter=";") if r.get("acesso")]
            with conn.cursor() as cur:
                cur.executemany("INSERT INTO acesso_conhecido VALUES (%s,%s) ON CONFLICT DO NOTHING", linhas)
    conn.commit()
    tirar_revenda(conn)
    tirar_outra_coisa(conn)
    tirar_fora(conn)


def _migrar(conn):
    for m in MIGRACOES:
        x = re.match(r"ALTER TABLE (\w+) ADD COLUMN IF NOT EXISTS (\w+)", m)
        if x and conn.execute("""SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema()
                                 AND table_name=%s AND column_name=%s""", x.groups()).fetchone():
            continue
        conn.execute(m)
    conn.commit()


def classificar(conn):
    """Marca eh_sistema nas licitações ainda não olhadas (objeto + itens, a mesma regra das oportunidades)."""
    rows = conn.execute("""
        SELECT c.id, c.objeto, (SELECT left(string_agg(ci.descricao, ' | ' ORDER BY ci.numero), 4000)
                                FROM compra_itens ci WHERE ci.compra_id = c.id)
        FROM compras c WHERE c.eh_sistema IS NULL AND c.itens_ok""").fetchall()
    sim = [r[0] for r in rows if servicos.SISTEMAS in servicos.classificar(r[1], r[2])]
    nao = [r[0] for r in rows if r[0] not in set(sim)]
    conn.execute("UPDATE compras SET eh_sistema = true WHERE id = ANY(%s)", (sim,))
    conn.execute("UPDATE compras SET eh_sistema = false WHERE id = ANY(%s)", (nao,))
    conn.commit()
    tirar_revenda(conn)
    return len(sim), len(nao)


def _resultados(cnpj, ano, seq):
    """Compra (situação, valor homologado), itens e resultados de cada item, direto do PNCP."""
    c = pncp.get(f"{pncp.BASE}/consulta/v1/orgaos/{cnpj}/compras/{ano}/{seq}", tentativas=3) or {}
    its = pncp.itens(cnpj, ano, seq)
    res = []
    for i in its:
        if not i.get("temResultado"):
            continue
        for x in pncp.get(f"{pncp.BASE}/pncp/v1/orgaos/{cnpj}/compras/{ano}/{seq}/itens/{i['numeroItem']}/resultados",
                          tentativas=3) or []:
            res.append((i["numeroItem"], x))
    arqs = pncp.arquivos(cnpj, ano, seq)
    return c, its, res, arqs


def _gravar(conn, cid, c, its, res, arqs, encerramento):
    if its:
        conn.execute("DELETE FROM compra_itens WHERE compra_id=%s", (cid,))
        with conn.cursor() as cur:
            cur.executemany("""INSERT INTO compra_itens(compra_id,numero,descricao,quantidade,unidade,valor_unit_est,
                               valor_total,beneficio,situacao,catmat) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                               ON CONFLICT DO NOTHING""",
                            [(cid, i["numeroItem"], " ".join((i.get("descricao") or "").split()), i.get("quantidade"),
                              i.get("unidadeMedida"), i.get("valorUnitarioEstimado"), i.get("valorTotal"),
                              i.get("tipoBeneficioNome"), i.get("situacaoCompraItemNome"), i.get("catalogoCodigoItem"))
                             for i in its])
    conn.execute("DELETE FROM compra_resultados WHERE compra_id=%s", (cid,))
    with conn.cursor() as cur:
        cur.executemany("""INSERT INTO compra_resultados VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                           ON CONFLICT DO NOTHING""",
                        [(cid, item, x.get("sequencialResultado") or k, x.get("nomeRazaoSocialFornecedor"),
                          x.get("niFornecedor"), x.get("porteFornecedorNome"), x.get("quantidadeHomologada"),
                          x.get("valorUnitarioHomologado"), x.get("valorTotalHomologado"), x.get("ordemClassificacaoSrp"),
                          x.get("situacaoCompraItemResultadoNome"), (x.get("dataResultado") or "")[:10] or None)
                         for k, (item, x) in enumerate(res)])
    for a in arqs or []:
        conn.execute("INSERT INTO compra_arquivos VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                     (cid, a.get("sequencialDocumento"), a.get("titulo"), a.get("tipoDocumentoNome"), a.get("url")))
    sit = c.get("situacaoCompraNome")
    # pronto quando todo item tem resultado (ou foi cancelado/deserto), a compra caiu, ou já passou tempo demais
    itens_fechados = its and all(i.get("temResultado") or (i.get("situacaoCompraItemId") or 1) != 1 for i in its)
    ok = bool(itens_fechados or (sit or "").lower().startswith(("revogada", "anulada")))
    conn.execute("""UPDATE compras SET situacao = coalesce(%s, situacao), valor_homologado = %s, resultado_em = now(),
                    resultado_ok = %s, itens_ok = true, arquivos_ok = arquivos_ok OR %s WHERE id = %s""",
                 (sit, c.get("valorTotalHomologado"), ok, bool(arqs), cid))


def atualizar(conn, limite=150, segundos=240):
    """Resultado das licitações de sistemas encerradas (as mais recentes primeiro) e arquivos das abertas."""
    print("sistemas marcados (sim, não):", classificar(conn), flush=True)
    pend = conn.execute("""
        SELECT id, cnpj, ano, seq, encerramento FROM compras
        WHERE eh_sistema AND NOT resultado_ok AND duplicata_de IS NULL
          AND (encerramento < %(agora)s OR NOT arquivos_ok)
          AND cnpj <> ''
          AND (resultado_em IS NULL OR resultado_em < now() - interval '20 hours')
          AND (encerramento >= %(velha)s OR resultado_em IS NULL OR resultado_em < now() - interval '7 days')
        ORDER BY (encerramento < %(agora)s) DESC, encerramento DESC LIMIT %(lim)s""",
        dict(agora=db.agora(), velha=db.agora() - timedelta(days=DESISTE_DIAS), lim=limite)).fetchall()
    fim = time.time() + segundos
    feitas = 0

    def um(r):
        if time.time() > fim:
            return r, None
        try:
            return r, _resultados(r[1], r[2], r[3])
        except Exception as ex:  # noqa: BLE001
            print("resultado falhou", r[0], ex, flush=True)
            return r, None

    with ThreadPoolExecutor(4) as ex:
        for r, dados in ex.map(um, pend):
            if dados is None:
                continue
            c, its, res, arqs = dados
            if r[4] and r[4] > db.agora():  # ainda aberta: só os arquivos (o resultado vem depois)
                for a in arqs or []:
                    conn.execute("INSERT INTO compra_arquivos VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                                 (r[0], a.get("sequencialDocumento"), a.get("titulo"), a.get("tipoDocumentoNome"), a.get("url")))
                conn.execute("UPDATE compras SET arquivos_ok = true WHERE id = %s", (r[0],))
            else:
                _gravar(conn, r[0], c, its, res, arqs, r[4])
            conn.commit()
            feitas += 1
    print(f"encerradas: {feitas} de {len(pend)} pendentes atualizadas", flush=True)
    return feitas


_ID = re.compile(r"(\d{14})-\d-0*(\d+)/(\d{4})")


def importar(conn, arquivo):
    """Traz para o banco as licitações de um CSV com a coluna id_pncp (ex.: varredura de sistemas de 2026)."""
    from .coletor import gravar_compras
    with open(arquivo, encoding="utf-8-sig") as f:
        ids = [r["id_pncp"] for r in csv.DictReader(f, delimiter=";") if r.get("id_pncp")]
    ja = {r[0] for r in conn.execute("SELECT id FROM compras WHERE id = ANY(%s) AND resultado_ok", (ids,)).fetchall()}
    ids = [i for i in ids if i not in ja]
    print(f"importar: {len(ids)} licitações ({len(ja)} já estavam completas)", flush=True)

    def um(cid):
        m = _ID.match(cid)
        if not m:
            return cid, None
        try:
            return cid, _resultados(m.group(1), int(m.group(3)), int(m.group(2)))
        except Exception as ex:  # noqa: BLE001
            print("importar falhou", cid, ex, flush=True)
            return cid, None

    n = 0
    with ThreadPoolExecutor(4) as ex:
        for cid, dados in ex.map(um, ids):
            if not dados or not dados[0].get("numeroControlePNCP"):
                continue
            c, its, res, arqs = dados
            novas, _ = gravar_compras(conn, [c])
            if novas:  # não estava no radar: entra como histórico
                conn.execute("UPDATE compras SET historico = true WHERE id = %s", (cid,))
            obj = conn.execute("SELECT objeto FROM compras WHERE id=%s", (cid,)).fetchone()
            conn.execute("UPDATE compras SET eh_sistema = %s WHERE id = %s",
                         (not modulos.e_terceiro(obj[0] if obj else ""), cid))
            enc = conn.execute("SELECT encerramento FROM compras WHERE id=%s", (cid,)).fetchone()[0]
            _gravar(conn, cid, c, its, res, arqs, enc)
            conn.commit()
            n += 1
            if n % 50 == 0:
                print(f"  {n} importadas", flush=True)
    print(f"importar: {n} gravadas", flush=True)


def _contratos_orgao(cnpj, desde, ate, cache):
    """Contratos publicados no PNCP pelo órgão entre duas datas (cache por rodada)."""
    k = (cnpj, desde, ate)
    if k not in cache:
        out = []
        for p in range(1, 4):
            d = pncp.get(f"{pncp.BASE}/consulta/v1/contratos?dataInicial={desde:%Y%m%d}&dataFinal={ate:%Y%m%d}"
                         f"&cnpjOrgao={cnpj}&pagina={p}&tamanhoPagina=200", tentativas=2) or {}
            out += d.get("data") or []
            if p >= (d.get("totalPaginas") or 0):
                break
        cache[k] = out
    return cache[k]


def contratos(conn, limite=60, segundos=300):
    """Vencedor pelo contrato: muito órgão (ASSESI, BNC, ASP, BLL...) nunca manda o resultado por item ao PNCP, mas
    publica lá o contrato assinado, que aponta para a compra (numeroControlePncpCompra). Grava como item 0
    ("contrato inteiro"). Confere 1x por semana as encerradas há mais de 10 dias sem resultado."""
    pend = conn.execute("""
        SELECT id, cnpj, encerramento FROM compras c
        WHERE eh_sistema AND duplicata_de IS NULL AND cnpj <> '' AND encerramento < now() - interval '10 days'
          AND coalesce(situacao, '') !~* '^(revogada|anulada)'
          AND NOT EXISTS (SELECT 1 FROM compra_resultados r WHERE r.compra_id = c.id)
          AND (contrato_em IS NULL OR contrato_em < now() - interval '7 days')
          AND cnpj <> %s
        ORDER BY contrato_em NULLS FIRST, encerramento LIMIT %s""", (portal_ce.CNPJ_ESTADO, limite)).fetchall()
    fim = time.time() + segundos
    cache, achou, lidas = {}, 0, 0
    hoje = db.agora().date()
    for cid, cnpj, enc in pend:
        if time.time() > fim:
            break
        desde = enc.date()
        try:
            cs = [x for x in _contratos_orgao(cnpj, desde, min(hoje, desde + timedelta(days=120)), cache)
                  if x.get("numeroControlePncpCompra") == cid]
        except Exception as ex:  # noqa: BLE001 (PNCP lento: tenta na próxima semana)
            print("contratos do PNCP falharam:", cid, ex, flush=True)
            cs = None
        lidas += 1
        print(f"contrato {cid}: {'achou ' + str(len(cs)) if cs else 'nada'}", flush=True)
        if cs:
            with conn.cursor() as cur:
                cur.executemany("""INSERT INTO compra_resultados (compra_id, item, seq, fornecedor, cnpj_forn, valor_total,
                                   ordem, situacao, data) VALUES (%s, 0, %s, %s, %s, %s, 1, 'Contrato (PNCP)', %s)
                                   ON CONFLICT DO NOTHING""",
                                [(cid, k + 1, x.get("nomeRazaoSocialFornecedor"), x.get("niFornecedor"),
                                  x.get("valorGlobal") or x.get("valorInicial"), (x.get("dataAssinatura") or "")[:10] or None)
                                 for k, x in enumerate(cs)])
            conn.execute("UPDATE compras SET resultado_ok = true WHERE id = %s", (cid,))
            achou += 1
        conn.execute("UPDATE compras SET contrato_em = now() WHERE id = %s", (cid,))
        conn.commit()
    print(f"contratos no PNCP: {achou} vencedores achados em {lidas} licitações conferidas", flush=True)
    return achou, lidas


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--importar")
    ap.add_argument("--limite", type=int, default=150)
    a = ap.parse_args()
    cx = db.conectar()
    db.preparar(cx)
    preparar(cx)
    if a.importar:
        importar(cx, a.importar)
    else:
        atualizar(cx, a.limite)
        try:
            contratos(cx)
        except Exception as ex:  # noqa: BLE001
            cx.rollback()
            print("contratos falhou:", ex)
