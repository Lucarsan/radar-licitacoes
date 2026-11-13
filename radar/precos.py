"""Atualiza o "preço vencedor" de cada item do catálogo com os resultados homologados no PNCP (Ceará).

Roda toda noite (GitHub Actions). Na primeira vez lê os últimos ~120 dias; depois, só as licitações
atualizadas nos últimos dias. Para cada item homologado que casa com o catálogo, guarda o preço
convertido para a unidade do catálogo e recalcula a mediana por tipo (dispensa, pregão, todos).

    python -m radar.precos            # incremental (ou carga inicial se ainda não há histórico)
    python -m radar.precos --dias 90  # força reler os últimos 90 dias
"""
import argparse
import os
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

from . import db, match, pncp
from .normaliza import norm, cabeca, tem

JANELA_DIAS = 180      # histórico usado na mediana
MIN_AMOSTRAS = 5       # abaixo disso, não troca a referência
MODALIDADES = (8, 6, 7)


def _ts(s):
    return datetime.fromisoformat(s) if s else None


def janelas(ini: date, fim: date, dias=14):
    d = ini
    while d <= fim:
        ate = min(d + timedelta(days=dias), fim)
        yield d, ate
        d = ate + timedelta(days=1)


def listar(ini: date, fim: date, modo: str):
    """Contratações do CE publicadas (modo='publicacao') ou atualizadas (modo='atualizacao') no período.
    Uma página que falha é pulada (com aviso) em vez de derrubar a rodada."""
    out = []
    for d, ate in janelas(ini, fim):
        for mod in MODALIDADES:
            p, total = 1, 1
            while p <= total:
                url = (f"{pncp.BASE}/consulta/v1/contratacoes/{modo}?dataInicial={d:%Y%m%d}&dataFinal={ate:%Y%m%d}"
                       f"&codigoModalidadeContratacao={mod}&uf=CE&pagina={p}&tamanhoPagina=50")
                try:
                    j = pncp.get(url, tentativas=6)
                except Exception as ex:
                    print(f"  aviso: página pulada ({d:%d/%m}-{ate:%d/%m}, modalidade {mod}, página {p}): {ex}")
                    p += 1
                    continue
                if not j or not j.get("data"):
                    break
                out += j["data"]
                total = j.get("totalPaginas") or 1
                p += 1
    vistos, unicos = set(), []
    for c in out:
        if c["numeroControlePNCP"] not in vistos:
            vistos.add(c["numeroControlePNCP"])
            unicos.append(c)
    return unicos


def _ler_compra(c, itens_cat):
    """Resultados homologados que casam com o catálogo."""
    cnpj, ano, seq = c["orgaoEntidade"]["cnpj"], c["anoCompra"], c["sequencialCompra"]
    try:
        its = pncp.itens(cnpj, ano, seq)
    except Exception:
        return c, None
    linhas = []
    grupo = match.grupo_modalidade(c.get("modalidadeId"))
    for i in its:
        if not i.get("temResultado") or i.get("materialOuServico") == "S":
            continue
        desc, un = i.get("descricao") or "", i.get("unidadeMedida") or ""
        t = norm(f"{desc} {un}")
        casados = []
        for it in match.casar(t, itens_cat, cabeca(norm(desc))):
            fator, conf, _ = match.fator_embalagem(desc, un, it)
            if fator and conf != "baixa":
                casados.append((it, fator, conf))
        if not casados:
            continue
        try:
            res = pncp.get(f"{pncp.BASE}/pncp/v1/orgaos/{cnpj}/compras/{ano}/{seq}/itens/{i['numeroItem']}/resultados") or []
        except Exception:
            continue
        for r in res:
            vu = r.get("valorUnitarioHomologado")
            if not vu or r.get("situacaoCompraItemResultadoId") in (2, 3):  # cancelado / revogado
                continue
            for it, fator, conf in casados:
                base = float(vu) / fator
                ref = it.get("ref_seed")
                if ref and not (ref / 8 <= base <= ref * 8):   # preço absurdo para o item: provavelmente outro produto
                    continue
                linhas.append((c["numeroControlePNCP"], i["numeroItem"], it["id"], grupo, (r.get("dataResultado") or "")[:10] or None,
                               (c.get("unidadeOrgao") or {}).get("municipioNome"), c["orgaoEntidade"].get("razaoSocial"),
                               " ".join(desc.split())[:500], un, r.get("quantidadeHomologada") or i.get("quantidade"),
                               vu, base, i.get("valorUnitarioEstimado"), r.get("nomeRazaoSocialFornecedor"), r.get("niFornecedor"), conf))
            break  # um resultado por item basta (o vencedor)
    return c, linhas


def coletar(conn, compras, limite_tempo=None):
    itens_cat = match.carregar_catalogo(conn)
    lidos = {r[0]: r[1] for r in conn.execute("SELECT compra_id, lido FROM precos_lidos").fetchall()}
    conn.commit()  # não deixa transação aberta enquanto espera o PNCP (o Neon derruba a conexão parada)
    pend = []
    for c in compras:
        if not c.get("valorTotalHomologado"):
            continue
        cid = c["numeroControlePNCP"]
        atual = _ts(c.get("dataAtualizacaoGlobal") or c.get("dataAtualizacao"))
        if cid in lidos and (not atual or atual <= lidos[cid].replace(tzinfo=None)):
            continue
        pend.append(c)
    print(f"{len(compras)} contratações, {len(pend)} homologadas para ler")
    inicio, n, novos = time.time(), 0, 0
    with ThreadPoolExecutor(12) as ex:
        for c, linhas in ex.map(lambda c: _ler_compra(c, itens_cat), pend):
            n += 1
            if linhas is None:
                continue
            cid = c["numeroControlePNCP"]
            conn.execute("DELETE FROM precos_vencedores WHERE compra_id=%s", (cid,))
            if linhas:
                with conn.cursor() as cur:
                    cur.executemany("""INSERT INTO precos_vencedores(compra_id,item_numero,catalogo_id,grupo,data,municipio,orgao,
                                       descricao,unidade,quantidade,valor_unit,valor_base,valor_estimado,fornecedor,cnpj_fornecedor,confianca)
                                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""", linhas)
                novos += len(linhas)
            conn.execute("""INSERT INTO precos_lidos(compra_id, lido) VALUES (%s, now())
                            ON CONFLICT (compra_id) DO UPDATE SET lido=now()""", (cid,))
            conn.commit()  # grava cada licitação: entre uma e outra pode haver minutos esperando o PNCP
            if n % 50 == 0:
                print(f"  {n}/{len(pend)} lidas, {novos} preços")
            if limite_tempo and time.time() - inicio > limite_tempo:
                print("limite de tempo; continua na próxima rodada")
                break
    conn.commit()
    return novos


def _quartis(v):
    if len(v) < 4:
        return min(v), max(v)
    q = statistics.quantiles(v, n=4)
    return q[0], q[2]


def recalcular_refs(conn):
    desde = date.today() - timedelta(days=JANELA_DIAS)
    rows = conn.execute("""SELECT p.catalogo_id, p.grupo, p.valor_unit, p.descricao, p.unidade,
                                  i.base_un, i.base_qtd, i.pack_exato, i.excluir
                           FROM precos_vencedores p JOIN itens_catalogo i ON i.id = p.catalogo_id
                           WHERE (p.data IS NULL OR p.data >= %s) AND p.valor_unit > 0""", (desde,)).fetchall()
    if not rows:
        return 0
    amostras = {}
    for cat, grupo, vu, desc, un, base_un, base_qtd, pack_exato, excluir in rows:
        # o histórico já gravado passa pelas mesmas regras do casamento de hoje: termos excluídos do item
        # (ex.: pistola na cola para isopor) e a leitura atual da embalagem (líquidos só em embalagem parecida etc.)
        if any(tem(norm(desc or ""), x) for x in (excluir or [])):
            continue
        it = dict(base_un=base_un or "UN", base_qtd=float(base_qtd or 1), pack_exato=pack_exato)
        fator, conf, _ = match.fator_embalagem(desc or "", un or "", it)
        if not fator or conf == "baixa":
            continue
        v = float(vu) / fator
        amostras.setdefault((cat, grupo), []).append(float(v))
        amostras.setdefault((cat, "todos"), []).append(float(v))
    n_ok = 0
    validos = set()
    for (cat, grupo), v in amostras.items():
        if len(v) < MIN_AMOSTRAS:
            continue
        q1, q3 = _quartis(v)
        iqr = q3 - q1
        filtrado = [x for x in v if q1 - 1.5 * iqr <= x <= q3 + 1.5 * iqr] or v
        med = statistics.median(filtrado)
        p25, p75 = _quartis(filtrado)
        nome = {"dispensa": "dispensas", "pregao": "pregões", "todos": "licitações"}[grupo]
        conn.execute("""INSERT INTO refs(catalogo_id, grupo, mediana, p25, p75, n, fonte, atualizado)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,now())
                        ON CONFLICT (catalogo_id, grupo) DO UPDATE SET mediana=excluded.mediana, p25=excluded.p25,
                          p75=excluded.p75, n=excluded.n, fonte=excluded.fonte, atualizado=now()""",
                     (cat, grupo, med, p25, p75, len(filtrado),
                      f"mediana de {len(filtrado)} {nome} homologadas no CE nos últimos {JANELA_DIAS} dias"))
        n_ok += 1
        validos.add((cat, grupo))
    # referência que deixou de ter amostra suficiente (ex.: depois de tirar produtos trocados) sai
    for cat, grupo in conn.execute("SELECT catalogo_id, grupo FROM refs").fetchall():
        if (cat, grupo) not in validos:
            conn.execute("DELETE FROM refs WHERE catalogo_id=%s AND grupo=%s", (cat, grupo))
    conn.commit()
    return n_ok


def rodar(dias=None, limite_tempo=None):
    if not os.environ.get("DATABASE_URL"):
        print("DATABASE_URL não configurado; nada a fazer.")
        return
    conn = db.conectar()
    db.preparar(conn)
    hoje = date.today()
    primeira = conn.execute("SELECT count(*) FROM precos_lidos").fetchone()[0] == 0
    conn.commit()
    inicio = time.time()
    novos = 0
    if dias or primeira:
        dias = dias or 120
        print(f"Carga do histórico: publicadas nos últimos {dias} dias, 15 dias por vez (da mais recente para a mais antiga)")
        for d, ate in reversed(list(janelas(hoje - timedelta(days=dias), hoje))):
            resta = limite_tempo - (time.time() - inicio) if limite_tempo else None
            if resta is not None and resta <= 0:
                print("limite de tempo; o resto entra na próxima rodada")
                break
            print(f"Janela {d:%d/%m} a {ate:%d/%m}")
            novos += coletar(conn, listar(d, ate, "publicacao"), resta)
            recalcular_refs(conn)
    else:
        novos = coletar(conn, listar(hoje - timedelta(days=3), hoje, "atualizacao"), limite_tempo)
    n_refs = recalcular_refs(conn)
    n_m = match.recalcular(conn, db.cfg(conn))
    conn.commit()
    print(f"preços novos={novos} referências atualizadas={n_refs} matches recalculados={n_m}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dias", type=int, help="reler as licitações publicadas nos últimos N dias")
    ap.add_argument("--limite-min", type=int, default=50, help="parar depois de N minutos (continua na próxima rodada)")
    a = ap.parse_args()
    dias = a.dias or (int(os.environ["DIAS"]) if os.environ.get("DIAS", "").isdigit() else None)
    rodar(dias, a.limite_min * 60)
