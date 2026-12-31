"""O que cada licitação pede para habilitar, e se a empresa (LCC) entrava com os documentos que tem hoje.

Duas partes separadas, para o resultado mudar sozinho quando a empresa evolui:
- `analisar` lê edital/aviso/TR e diz o que é exigido (atestado, balanço, conselho, CRC do Estado, prova de
  conceito...). Fica gravado em habilitacao_lida, com o trecho que prova.
- `situacao` cruza a exigência com o cofre de documentos (tabela documentos) e com o cadastro no Estado (tabela
  portais) na hora de mostrar. Chegou o atestado ou o balanço no cofre, as licitações mudam de "faltou" para "entrava".

"Falta" no cofre = a observação do documento começa com "Falta", ou a validade venceu.

    python -m radar.habilitacao             # lê as pendentes (o coletor chama)
    python -m radar.habilitacao --todas     # relê tudo
"""
import argparse
import json
import re
import time
import urllib.error

from . import db, encerradas, provas_atestado, valor_edital
from . import julgamento as J
from .normaliza import norm

MIGRACOES = [
    """CREATE TABLE IF NOT EXISTS habilitacao_lida (
         compra_id text PRIMARY KEY REFERENCES compras(id) ON DELETE CASCADE, lida boolean NOT NULL,
         exige jsonb NOT NULL DEFAULT '{}'::jsonb, fonte text, versao int NOT NULL DEFAULT 1,
         lido_em timestamptz NOT NULL DEFAULT now())""",
    # a versão 1 gravava como lida mesmo quando o PNCP recusava o arquivo: só vale a que já achou atestado e balanço
    "DELETE FROM habilitacao_lida WHERE versao = 1 AND (exige->'atestado' IS NULL OR exige->'balanco' IS NULL)",
    "UPDATE habilitacao_lida SET versao = 2 WHERE versao = 1",
    # registro em conselho tirado de texto padrão (empresa estrangeira, "quando for o caso"): o robô lê de novo
    "DELETE FROM habilitacao_lida WHERE exige->>'conselho' ~ 'ESTRANGEIR|(QUANDO|SE) FOR O CASO|CONFORME O CASO|QUANDO APLICAVEL'",
    """DELETE FROM habilitacao_lida WHERE exige->>'conselho' ~
       '[^A-Z]DNS[^A-Z]|TECNICO-CONTABIL|AREA ?CONTABIL|INADEQUACAO DE EXIGENCIA|CONFEA/CREA|REGISTRO CREA, CATEGORIA'""",
]
VERSAO = 3   # suba quando a regra mudar: o robô relê as antigas

# "exceto para atestados de capacidade técnica" (matriz/filial), o ateste da nota fiscal e o atestado de vistoria
# não são exigência de atestado
_RUIDO = re.compile(
    r"(EXCETO|COM EXCECAO|SALVO|COMO E O CASO)[^.;]{0,120}ATESTADOS? DE CAPACIDADE( TECNICA)?"
    r"|ATESTADOS? DE CAPACIDADE TECNICA,? E NO CASO DAQUELES|ATESTADO DE (VISTORIA|VISITA)")
_ATESTADO = re.compile(
    r"ATESTADOS? (OU CERTID(OES|AO) |OU DECLARAC(AO|OES) |E/OU DECLARAC(AO|OES) )?(TECNICOS? )?DE (CAPACIDADE|CAPACITACAO|APTIDAO|QUALIFICACAO|DESEMPENHO)"
    r"|ATESTADOS?[^.;]{0,90}PESSOAS? JURIDICAS?|(APTIDAO|CAPACIDADE TECNICA|QUALIFICACAO TECNICA)[^;]{0,260}ATESTADOS?\b"
    r"|COMPROVAC(AO|OES) DE APTIDAO|ATESTADO DE CAPACIDADE")
_SEM_ATESTADO = re.compile(
    r"(NAO (SERA|SERAO|HAVERA)|DISPENSAD[AO]S?|DISPENSA-SE)[^.;]{0,60}(QUALIFICACAO TECNICA|ATESTADOS? DE CAPACIDADE)"
    r"|(QUALIFICACAO TECNICA|ATESTADOS? DE CAPACIDADE)[^.;]{0,40}(NAO SERA(O)? EXIGID|DISPENSAD|NAO SE APLICA)")
_SO_PUBLICO = re.compile(r"ATESTADOS?[^.;]{0,140}DIREITO PUBLICO(?! ?(OU|E|E/OU|/|,|\()? ?(DE DIREITO )?PRIVAD)")
_BALANCO = re.compile(r"BALANCOS? PATRIMONIA(L|IS)|BALANCO DE ABERTURA")
# quem não precisa: MEI, ou empresa que entrega bem à pronta entrega (a LCC não é nenhum dos dois)
_SEM_BALANCO = re.compile(r"(?<!PRONTA ENTREGA, )NAO (SERA|SERAO) EXIGID[AO]S? (A |AS )?(APRESENTACAO D[EO] |O )?(BALANCO|QUALIFICACAO ECONOMICO)")
_MEI = re.compile(r"(MICROEMPREENDEDOR|\bMEI\b|TRATAMENTO DIFERENCIADO|PRONTA ENTREGA)[^;]{0,420}?BALANCO PATRIMONIAL")
# alguns avisos dispensam também a ME/EPP do balanço
_ME_SEM_BALANCO = re.compile(r"MICROEMPRESAS? E [^.;]{0,30}PEQUENO PORTE QUE PRETENDA[^;]{0,330}DISPENSAD[^;]{0,200}BALANCO PATRIMONIAL")
_PATRIMONIO = re.compile(r"(PATRIMONIO LIQUIDO|CAPITAL SOCIAL|CAPITAL) MINIMO[^;]{0,60}?(\d{1,2}) ?%")
_CONSELHO = re.compile(
    r"(REGISTRO|INSCRICAO|REGISTRAD[AO])[^.;]{0,110}?(\bCRA\b|\bCREA\b|CONSELHO REGIONAL DE (ADMINISTRACAO|ENGENHARIA)"
    r"|ENTIDADE (DE CLASSE|PROFISSIONAL) COMPETENTE|CONSELHO DE CLASSE)")
# texto padrão que não exige registro: empresa estrangeira, "quando for o caso"
# nem o que só cita o conselho: registros de DNS do site do CREA, contador que assina o balanço, tela que guarda o nº do CREA
_SEM_CONSELHO = re.compile(r"ESTRANGEIR|(QUANDO|SE) FOR O CASO|CONFORME O CASO|QUANDO APLICAVEL|\bDNS\b|TECNICO-CONTABIL|AREA ?CONTABIL"
                           r"|INADEQUACAO DE EXIGENCIA|CONFEA/CREA|REGISTRO CREA, CATEGORIA")
_CRC_CE = re.compile(r"(REGULAR(IDADE)?|INSCREVER-SE|INSCRIT[AO]S?)[^.;]{0,40}CADASTRO DE FORNECEDORES DO (GOVERNO DO )?ESTADO")
_SEM_POC = re.compile(r"NAO (SERA|SERAO|HAVERA)[^.;]{0,40}PROVA DE CONCEITO")
_POC = re.compile(r"PROVA ?DE CONCEITO|PROVA DE AMOSTRA|DEMONSTRACAO D[EO]S? (SISTEMA|SOFTWARE|SOLUCAO)")
_FALENCIA = re.compile(r"CERTID[^.;]{0,90}FALENCIA|FALENCIA[^.;]{0,80}EXPEDIDA")
# prova de que o texto lido traz mesmo a parte de habilitação (senão não dá para dizer que "não pede")
_HABILITACAO = re.compile(
    r"HABILITACAO[^;]{0,60}(JURIDICA|FISCAL|TECNICA)|REGULARIDADE FISCAL|REGULARIDADE (RELATIVA|PERANTE)|DOCUMENTOS? (DE|PARA) HABILITACAO")
_CERTIDOES = re.compile(r"FGTS|FUNDO DE GARANTIA|DEBITOS TRABALHISTAS|JUSTICA DO TRABALHO|FAZENDA (NACIONAL|ESTADUAL|MUNICIPAL)")


def _trecho(t, m, antes=60, depois=200):
    return t[max(0, m.start() - antes):m.end() + depois].strip()


def analisar(texto):
    """(leu a parte de habilitação?, {exigência: trecho que prova})."""
    t = re.sub(r"\((S|ES)\)", r"\1", norm(texto))
    exige = {}
    limpo = _RUIDO.sub(" ", t)
    m = _ATESTADO.search(limpo)
    if m and not _SEM_ATESTADO.search(limpo):
        exige["atestado"] = _trecho(limpo, m)
        p = _SO_PUBLICO.search(limpo)
        if p:
            exige["atestado_publico"] = _trecho(limpo, p)
    sem_mei = _MEI.sub(" ", t)
    m = _BALANCO.search(sem_mei)
    if m and not _SEM_BALANCO.search(sem_mei) and not _ME_SEM_BALANCO.search(t):
        exige["balanco"] = _trecho(sem_mei, m)
    for chave, regra in (("patrimonio", _PATRIMONIO), ("conselho", _CONSELHO), ("crc_ce", _CRC_CE), ("poc", _POC),
                         ("falencia", _FALENCIA)):
        achados = regra.finditer(t)
        if chave == "conselho":
            achados = (a for a in achados if not _SEM_CONSELHO.search(_trecho(t, a, 160, 200)))
        m = next(achados, None)
        if m and not (chave == "poc" and _SEM_POC.search(t)):
            exige[chave] = _trecho(t, m)
    if "patrimonio" in exige:
        exige["patrimonio_pct"] = _PATRIMONIO.search(t).group(2)
    exige["provas"] = provas_atestado.ler(t)   # contrato e nota fiscal junto do atestado; {} = não cita
    lida = bool((_HABILITACAO.search(t) and _CERTIDOES.search(t)) or "atestado" in exige or "crc_ce" in exige)
    return lida, exige


# ------------------------------------------------------------------ a empresa tem o que pedem?
# exigência -> (rótulo do que falta, como resolver)
EXIGENCIAS = {
    "atestado": ("atestado", "Atestado de capacidade técnica (vale de cliente privado)"),
    "atestado_publico": ("atestado de órgão público", "Este edital só aceita atestado dado por órgão público"),
    "balanco": ("balanço", "Balanço registrado (empresa nova usa o balanço de abertura, feito pelo contador)"),
    "patrimonio": ("patrimônio mínimo", "Patrimônio líquido maior que o capital da empresa"),
    "conselho": ("registro em conselho", "Registro da empresa ou do responsável em conselho (CRA/CREA)"),
    "crc_ce": ("CRC do Estado", "Cadastro de fornecedor do Estado do Ceará (CRC)"),
}
CAPITAL = 50000.0   # capital integralizado da LCC: é o patrimônio líquido de quem acabou de abrir

GRUPOS = [("entrava", "LCC entrava"), ("so_balanco", "Faltou só o balanço"), ("so_crc", "Faltou só o CRC do Estado"),
          ("so_atestado", "Faltou só o atestado"), ("atestado_balanco", "Faltou atestado e balanço"),
          ("outros", "Faltou mais coisa"), ("sem_leitura", "Abrir o edital e conferir"),
          ("lendo", "Ainda lendo o edital")]
GRUPO_NOME = dict(GRUPOS)


def empresa(conn, hoje=None):
    """O que a empresa já tem, pelo cofre de documentos e pelo painel de portais: {exigência: True/False}."""
    hoje = hoje or db.agora().date()
    docs = [(norm(n), not (obs or "").strip().lower().startswith("falta") and (val is None or val >= hoje))
            for n, obs, val in conn.execute("SELECT nome, obs, validade FROM documentos").fetchall()]

    def tem(regra):
        return any(ok for n, ok in docs if re.search(regra, n))

    crc = conn.execute("SELECT 1 FROM portais WHERE nome ILIKE 'Estado do Cear%' AND situacao = 'pronto'").fetchone()
    return dict(atestado=tem(r"^ATESTADO"), atestado_publico=tem(r"^ATESTADO.*PUBLICO"), balanco=tem(r"^BALANCO"),
                conselho=tem(r"CONSELHO|\bCRA\b|\bCREA\b"), crc_ce=bool(crc), falencia=tem(r"FALENCIA"))


def _act(lida, exige):
    """O que o edital pede de atestado (ACT) e o que tem de ir junto dele, já com a frase das telas.

    provas = [(documento, nível, frase)]. relendo = a leitura é de antes desta regra: o robô vai ler de novo."""
    pede, relendo = "atestado" in exige, "provas" not in exige
    provas = provas_atestado.resumo(exige.get("provas")) if pede else []
    if not lida:
        texto = "Ainda lendo o edital" if lida is None else "Abrir o edital e conferir"
    elif not pede:
        texto = "Não achei pedido de atestado"
    elif relendo:
        texto = "Pede atestado. Contrato e nota fiscal: ainda lendo"
    elif not provas:
        texto = "Pede atestado. Não achei pedido de contrato nem de nota fiscal junto"
    else:
        texto = "Pede atestado. " + ". ".join(f"{doc.capitalize()}: {frase}" for doc, _, frase in provas)
    return dict(pede=pede, provas=provas, relendo=pede and relendo, texto=texto,
                junto=provas_atestado.obrigatorios(exige.get("provas")) if pede else "")


def situacao(lida, exige, valor, tem):
    """dict(grupo, nome, faltam=[rótulos], avisos=[...], juntar, act) de uma licitação para a empresa de hoje.

    juntar = documentos que ainda falta providenciar para uma licitação aberta (None = edital sem leitura)."""
    exige = exige or {}
    avisos = []
    if "poc" in exige:
        avisos.append("prova de conceito")
    if "falencia" in exige:
        avisos.append("certidão de falência")
    act = _act(lida, exige)
    if not lida:   # None = ainda não foi lida; False = leu os arquivos e não achou a lista de documentos
        g = "lendo" if lida is None else "sem_leitura"
        return dict(grupo=g, nome=GRUPO_NOME[g], faltam=[], avisos=avisos, juntar=None, act=act)
    faltam = [k for k in ("atestado", "balanco", "conselho", "crc_ce") if k in exige and not tem.get(k)]
    if "atestado_publico" in exige and not tem.get("atestado_publico"):
        faltam = ["atestado_publico"] + [k for k in faltam if k != "atestado"]
    if "patrimonio" in exige and valor and float(valor) * float(exige.get("patrimonio_pct") or 10) / 100 > CAPITAL:
        faltam.append("patrimonio")
    grupo = {(): "entrava", ("balanco",): "so_balanco", ("crc_ce",): "so_crc", ("atestado",): "so_atestado",
             ("atestado", "balanco"): "atestado_balanco"}.get(tuple(faltam), "outros")
    rotulos = [EXIGENCIAS[k][0] for k in faltam]
    juntar = rotulos + (["certidão de falência"] if "falencia" in exige and not tem.get("falencia") else [])
    return dict(grupo=grupo, faltam=rotulos, avisos=avisos, juntar=juntar, act=act,
                nome="LCC entrava" if grupo == "entrava" else "Faltou " + " + ".join(rotulos))


def texto_juntar(lcc):
    """Frase curta para licitação aberta. Documento que falta é aviso: não tira a licitação da lista."""
    if lcc["juntar"] is None:
        return "Documentos: ainda lendo o edital" if lcc["grupo"] == "lendo" else "Documentos: abrir o edital e conferir"
    texto = "Falta juntar: " + ", ".join(lcc["juntar"]) if lcc["juntar"] else "Documentos: a LCC já tem os principais"
    return texto + (f". O atestado vai com {lcc['act']['junto']}" if lcc["act"]["junto"] else "")


def lidas(conn, ids):
    """{compra_id: (lida, exige)} das já lidas."""
    return {r[0]: (r[1], r[2]) for r in conn.execute(
        "SELECT compra_id, lida, exige FROM habilitacao_lida WHERE compra_id = ANY(%s)", (list(ids),)).fetchall()}


def marcar(conn, lista):
    """Põe o["lcc"] em cada licitação da lista (dicts com id, valor/estimado)."""
    tem, li = empresa(conn), lidas(conn, [o["id"] for o in lista])
    for o in lista:
        lida, exige = li.get(o["id"], (None, {}))
        o["exige"] = exige
        o["lcc"] = situacao(lida, exige, o.get("estimado") or o.get("valor"), tem)
    return lista


# ------------------------------------------------------------------ leitura dos arquivos
MAX_ARQUIVOS = 8
_NAO_LER = re.compile(r"HOMOLOGA|ADJUDICA|\bATA\b|PARECER|EXTRATO|PROPOSTA (REGISTRADA|VENCEDORA|READEQUADA)|COMPROVANTE|REVOGA|AUTORIZACAO")


def preparar(conn):
    for m in MIGRACOES:
        conn.execute(m)
    conn.commit()


def _arquivos(conn, cid):
    arqs = [(t, tp, u) for t, tp, u in conn.execute(
        "SELECT titulo, tipo, url FROM compra_arquivos WHERE compra_id=%s AND url LIKE 'http%%' ORDER BY seq", (cid,)).fetchall()]
    arqs += [(n, "anexado", bytes(d)) for n, d in conn.execute(
        """SELECT nome, dados FROM compra_anexos WHERE compra_id=%(c)s UNION ALL
           SELECT nome, dados FROM portal_arquivos WHERE compra_id=%(c)s AND dados IS NOT NULL""", dict(c=cid)).fetchall()]
    arqs = [a for a in arqs if not _NAO_LER.search(norm(a[0] or ""))]
    return sorted(arqs, key=lambda a: J._ordem_arquivo(a[0] or "", a[1]))


class Incompleta(Exception):
    """O site não entregou algum arquivo: a leitura não vale e fica para a próxima rodada."""


def _baixar(url, esperas=(5, 20, 60)):
    """Baixa com novas tentativas (o PNCP recusa quando recebe muitos pedidos). None = o arquivo não existe mais."""
    for espera in (*esperas, None):
        try:
            return J.baixar(url)
        except urllib.error.HTTPError as e:
            if e.code in (404, 410, 422):   # 422 é como o PNCP responde quando o órgão retirou o arquivo
                return None
            erro = e
        except Exception as e:  # noqa: BLE001
            erro = e
        if espera is not None:
            time.sleep(espera)
    raise Incompleta(f"{type(erro).__name__}: {erro}")


def examinar(arqs, prazo_s=240):
    """Lê os arquivos e junta as exigências. Não usa o banco (roda em paralelo). Devolve (lida, exige, fonte)."""
    inicio, lida, exige, fontes = time.time(), False, {}, []
    for titulo, tipo, url in arqs[:MAX_ARQUIVOS]:
        if time.time() - inicio > prazo_s:
            break
        dados = _baixar(url)
        if not dados or len(dados) > J.MAX_PDF:
            continue
        for nome, pdf in J._pdfs(dados, titulo or tipo or "arquivo"):
            texto = valor_edital._texto(pdf)
            # já achou o que mais barra: o resto só interessa pelo contrato e a nota do atestado, sem gastar com OCR
            if J._escaneado(texto) and J.ocr_disponivel() and not ("atestado" in exige and "balanco" in exige):
                texto = J._ocr(pdf, 45)
            if J._escaneado(texto):
                continue
            ok, ex = analisar(texto)
            lida = lida or ok
            fontes.append(nome)
            exige["provas"] = provas_atestado.juntar(exige.get("provas"), ex.pop("provas"))
            for k, v in ex.items():
                exige.setdefault(k, v)
    return lida, exige, " | ".join(fontes)[:300] or "sem arquivo legível"


def pendentes(conn, todas=False):
    """Abertas primeiro (as que mudaram no PNCP são relidas), depois as encerradas que dava para disputar."""
    rows = conn.execute(f"""
        SELECT c.id FROM compras c {encerradas.ACESSO_JOIN} LEFT JOIN habilitacao_lida h ON h.compra_id = c.id
        WHERE c.eh_sistema AND c.duplicata_de IS NULL
          AND (c.encerramento > %(agora)s OR ({encerradas.ACESSO_SQL}) = ANY(%(disp)s))
          AND (%(todas)s OR h.compra_id IS NULL OR h.versao < %(v)s
               OR (c.encerramento > %(agora)s AND h.lido_em < now() - interval '12 hours'))
        ORDER BY coalesce(c.encerramento > %(agora)s, false) DESC, (coalesce(c.uf, 'CE') = 'CE') DESC, (c.modalidade_id = 8) DESC,
                 coalesce(c.encerramento, c.publicado) DESC""",
        dict(agora=db.agora(), disp=list(encerradas.DISPUTAVEIS), todas=todas, v=VERSAO)).fetchall()
    conn.commit()
    return [r[0] for r in rows]


def gravar(conn, cid, lida, exige, fonte):
    # alguns PDFs trazem o caractere nulo no texto, e o Postgres não aceita
    conn.execute("""INSERT INTO habilitacao_lida (compra_id, lida, exige, fonte, versao, lido_em) VALUES (%s,%s,%s,%s,%s,now())
                    ON CONFLICT (compra_id) DO UPDATE SET lida=EXCLUDED.lida, exige=EXCLUDED.exige, fonte=EXCLUDED.fonte,
                      versao=EXCLUDED.versao, lido_em=now()""", (cid, lida, json.dumps(exige, ensure_ascii=False).replace("\\u0000", " "), fonte.replace("\0", " "), VERSAO))
    conn.commit()


MAX_RECUSAS = 10   # seguidas: o site está recusando, melhor parar e tentar na próxima rodada


def rodar(conn, ids, segundos=None, paralelo=3):
    from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
    inicio, fila, cont, recusas = time.time(), list(ids), {}, 0
    with ThreadPoolExecutor(paralelo) as ex:
        rodando = {}
        while fila or rodando:
            while fila and len(rodando) < paralelo and recusas < MAX_RECUSAS and not (segundos and time.time() - inicio > segundos):
                cid = fila.pop(0)
                conn = J._viva(conn)
                rodando[ex.submit(examinar, _arquivos(conn, cid))] = cid
                conn.commit()
            if not rodando:
                break
            for f in wait(rodando, return_when=FIRST_COMPLETED)[0]:
                cid = rodando.pop(f)
                try:
                    lida, exige, fonte = f.result()
                    conn = J._viva(conn)
                    gravar(conn, cid, lida, exige, fonte)
                    recusas = 0
                except Incompleta as e:
                    recusas += 1
                    cont["incompleta"] = cont.get("incompleta", 0) + 1
                    print(cid, "INCOMPLETA", e, flush=True)
                    continue
                except Exception as e:  # noqa: BLE001
                    print("falhou", cid, e, flush=True)
                    continue
                cont["lida" if lida else "não lida"] = cont.get("lida" if lida else "não lida", 0) + 1
                print(cid, "lida" if lida else "NÃO LIDA", sorted(exige), "|", fonte[:80], flush=True)
    print("habilitação:", cont, "| ficaram para a próxima:", len(fila), flush=True)
    return cont


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--todas", action="store_true")
    ap.add_argument("--segundos", type=int, default=240)
    a = ap.parse_args()
    cx = db.conectar()
    encerradas.preparar(cx)
    preparar(cx)
    rodar(cx, pendentes(cx, a.todas), a.segundos)
