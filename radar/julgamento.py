"""Descobre se a licitação é disputada por item, por grupo/lote ou pelo valor global, e quais itens formam cada grupo.

Fontes, da mais confiável para a menos:
  1. Compras.gov.br: a consulta pública dos itens de cada grupo (grupos têm número negativo: -1, -2, ...).
     Funciona para dispensas e pregões que rodam no Compras.gov.br.
  2. Texto do edital ou do aviso no PNCP: procura o critério ("menor preço por item", "por lote", "global").
     Diz o tipo de disputa, mas não monta os grupos; quando é por lote, o painel avisa para conferir a composição.
  3. Ajuste manual na página da licitação (sempre vence).
"""
import io
import json
import re
import time
import urllib.error
import urllib.request

from .normaliza import norm

CNET = "https://cnetmobile.estaleiro.serpro.gov.br/comprasnet-fase-externa/public/v1/compras"
UA = "radar-licitacoes/1.0 (LK Infortech)"
PAUSA = 1.5            # segundos entre chamadas ao Compras.gov.br (o servidor limita a frequência)
MAX_PDF = 25_000_000   # não baixa editais maiores que isso
MAX_PAGINAS = 60


# ------------------------------------------------------------------ Compras.gov.br
def id_comprasgov(link):
    m = re.search(r"compra=(\d{12,20})", link or "")
    return m.group(1) if m else None


def _get_cnet(url):
    """(status, json, cabeçalhos). Repete devagar se o servidor pedir calma (429)."""
    for i in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=40) as r:
                corpo = r.read()
                return r.status, (json.loads(corpo) if corpo else None), dict(r.headers)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(10 * (i + 1))
                continue
            return e.code, None, {}
        except Exception:
            time.sleep(3 * (i + 1))
    return None, None, {}


def grupos_comprasgov(compra_gov, max_grupos=60):
    """{'G1': [1, 2, ...], ...} ou {} se a compra não tem grupos. None se não deu para consultar."""
    grupos = {}
    for g in range(1, max_grupos + 1):
        itens, pagina = [], 0
        while True:
            time.sleep(PAUSA)
            st, js, hd = _get_cnet(f"{CNET}/{compra_gov}/itens/-{g}/itens-grupo?tamanhoPagina=20&pagina={pagina}")
            if st is None or st >= 400:
                return None if g == 1 else grupos
            itens += [int(x["numero"]) for x in (js or []) if str(x.get("numero", "")).lstrip("-").isdigit()]
            paginas = int(hd.get("pages-count") or hd.get("Pages-Count") or 1)
            pagina += 1
            if not js or pagina >= paginas:
                break
        if not itens:
            break
        grupos[f"G{g}"] = sorted(itens)
    # os grupos vêm do último para o primeiro (-1 é o último); renumera na ordem dos itens
    ordenados = sorted(grupos.values(), key=lambda xs: xs[0])
    return {f"Grupo {i + 1}": xs for i, xs in enumerate(ordenados)}


# ------------------------------------------------------------------ texto do edital
_CRIT = r"(?:M?ENOR PRECO|MENOR LANCE|MAIOR DESCONTO|MENOR VALOR|MAIOR PERCENTUAL DE DESCONTO)"
_PADROES = [
    # (tipo, regex, peso)
    ("grupo", rf"{_CRIT}(?: GLOBAL| UNITARIO| TOTAL)?,?(?: -)? (?:POR|DO|DE CADA) (?:LOTE|GRUPO)", 3),
    ("item", rf"{_CRIT}(?: UNITARIO| TOTAL)?,?(?: -)? (?:POR|DO|DE CADA) ITEM", 3),
    ("grupo", r"(?:LICITACAO|CONTRATACAO|DISPUTA|ADJUDICACAO) POR (?:LOTE|GRUPO)S?\b", 1),
    ("item", r"(?:LICITACAO|DISPUTA|ADJUDICACAO) POR ITENS?\b", 1),
    ("global", rf"{_CRIT} GLOBAL(?! POR (?:LOTE|GRUPO|ITEM))", 2),
    ("grupo", r"(?:ADJUDICACAO|JULGAMENTO|DISPUTA|PROPOSTAS?) (?:SERA |SERAO |SE DARA |DAR-SE-A |OCORRERA |SERA REALIZAD[AO] )?(?:FEITA |REALIZADA |EFETUADA )?(?:POR|POR MEIO DE) (?:LOTE|GRUPO)", 2),
    ("item", r"(?:ADJUDICACAO|JULGAMENTO|DISPUTA|PROPOSTAS?) (?:SERA |SERAO |SE DARA |DAR-SE-A |OCORRERA |SERA REALIZAD[AO] )?(?:FEITA |REALIZADA |EFETUADA )?(?:POR|POR MEIO DE) ITEM", 2),
    ("item", r"CRITERIO DE JULGAMENTO:? (?:O )?(?:DE )?MENOR PRECO,? (?:POR|DO) ITEM", 3),
]
_RES = [(t, re.compile(p), w) for t, p, w in _PADROES]


def ler_pdf(dados):
    from pypdf import PdfReader
    try:
        rd = PdfReader(io.BytesIO(dados))
        partes = []
        for i, pg in enumerate(rd.pages):
            if i >= MAX_PAGINAS:
                break
            try:
                partes.append(pg.extract_text() or "")
            except Exception:
                continue
        return "\n".join(partes)
    except Exception:
        return ""


def criterio_texto(texto):
    """('item'|'grupo'|'global'|None, trecho que decidiu)."""
    t = norm(texto)
    pontos, trecho = {}, {}
    for tipo, rx, w in _RES:
        for m in rx.finditer(t):
            pontos[tipo] = pontos.get(tipo, 0) + w
            trecho.setdefault(tipo, t[max(0, m.start() - 40): m.end() + 40])
    if not pontos:
        return None, None
    tipo = max(pontos, key=lambda k: (pontos[k], k == "grupo"))
    # "global" sozinho perde para item/grupo quando os dois aparecem (ex.: "valor global estimado"),
    # e vira "grupo" quando o edital divide os itens em lotes (ex.: "menor preço global" de cada lote)
    if tipo == "global" and (pontos.get("item") or pontos.get("grupo")):
        tipo = "grupo" if pontos.get("grupo", 0) >= pontos.get("item", 0) else "item"
    elif tipo == "global" and re.search(r"\b(?:LOTE|GRUPO) (?:N )?0?[12]\b", t):
        tipo = "grupo"
    return tipo, trecho.get(tipo)


def baixar(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=90) as r:
        tam = int(r.headers.get("Content-Length") or 0)
        if tam and tam > MAX_PDF:
            return None
        return r.read(MAX_PDF + 1)


def _ordem_arquivo(titulo, tipo):
    s = norm(f"{tipo} {titulo}")
    if "PARTICIPACAO" in s:            # termo de participação das cotações do Portal de Compras do Ceará
        return 0
    if "EDITAL" in s and "ANEXO" not in s:
        return 0
    if "AVISO" in s:
        return 1
    if "TERMO DE REFERENCIA" in s or re.search(r"\bTR\b", s):
        return 2
    if "EDITAL" in s:
        return 3
    return 9


def criterio_arquivos(arquivos, max_arquivos=3):
    """Lê os arquivos que interessam (edital, termo de participação, aviso, TR) até achar o critério.
    Retorna (tipo, fonte, trecho, texto do arquivo)."""
    candidatos = sorted([a for a in arquivos if a[2] and _ordem_arquivo(a[0], a[1]) < 9],
                        key=lambda a: _ordem_arquivo(a[0], a[1]))[:max_arquivos]
    for titulo, tipo, url in candidatos:
        try:
            dados = baixar(url)
        except Exception:
            continue
        if not dados or len(dados) > MAX_PDF or not dados.startswith(b"%PDF"):
            continue
        texto = ler_pdf(dados)
        tipo_j, trecho = criterio_texto(texto)
        if tipo_j:
            return tipo_j, f"edital ({titulo})", trecho, texto
    return None, None, None, None


# ------------------------------------------------------------------ composição dos grupos
_ITEM_ESTADO = re.compile(r"(?:^|[^\d])(\d{1,4}) (\d{1,3}(?:\.\d{3})*,\d{2})\d*\s*$")
_GRUPO_ESTADO = re.compile(r"^\s*(\d{1,3})\s{2,}([A-Za-zÀ-ÿ0-9][A-Za-zÀ-ÿ0-9 ,./()&-]*)\s*$")


def grupos_termo_estado(texto, numeros):
    """Composição dos grupos no termo de participação do Portal de Compras do Ceará (seção 6, que se espalha
    pelas páginas). Só devolve se os itens lidos baterem exatamente com os do PNCP."""
    a = texto.find("6. DAS ESPECIFICA")
    if a < 0:
        return None
    grupos, atual, vistos = {}, None, set()
    for linha in texto[a:].split("\n"):
        m = _ITEM_ESTADO.search(linha)
        if m and atual:
            n = int(m.group(1))
            if n not in vistos:
                vistos.add(n)
                grupos[atual].append(n)
            continue
        g = _GRUPO_ESTADO.match(linha)
        if g:
            nome = g.group(2).strip()
            atual = f"Grupo {int(g.group(1))}" + (f": {nome.capitalize()}" if not nome.isdigit() else "")
            grupos.setdefault(atual, [])
    grupos = {k: v for k, v in grupos.items() if v}
    if not grupos or sorted(vistos) != sorted(numeros):
        return None
    return grupos


def grupos_manual(txt, numeros):
    """Lê 'Lote 1: 1-11' / '2: 12, 13, 20-25' (uma linha por grupo). Itens fora da lista são ignorados."""
    validos, grupos = set(numeros), {}
    for i, linha in enumerate(l for l in (txt or "").splitlines() if l.strip()):
        if ":" in linha:
            nome, resto = linha.split(":", 1)
        else:
            nome, resto = f"Grupo {i + 1}", linha
        nome = nome.strip()
        if nome.isdigit():
            nome = f"Grupo {nome}"
        itens = []
        for parte in re.split(r"[,;\s]+", resto.strip()):
            r = re.fullmatch(r"(\d+)\s*[-–a]\s*(\d+)", parte) or re.fullmatch(r"(\d+)-(\d+)", parte)
            if r:
                itens += range(int(r.group(1)), int(r.group(2)) + 1)
            elif parte.isdigit():
                itens.append(int(parte))
        itens = [n for n in itens if n in validos]
        if itens:
            grupos[nome] = sorted(set(itens))
    return grupos


# ------------------------------------------------------------------ gravação
def gravar(conn, cid, tipo, fonte, trecho, grupos):
    conn.execute("UPDATE compra_itens SET grupo=NULL WHERE compra_id=%s", (cid,))
    for nome, itens in (grupos or {}).items():
        conn.execute("UPDATE compra_itens SET grupo=%s WHERE compra_id=%s AND numero = ANY(%s)", (nome, cid, list(itens)))
    conn.execute("""UPDATE compras SET julgamento=%s, julgamento_fonte=%s, julgamento_trecho=%s, julgamento_ok=true,
                    julgamento_em=now() WHERE id=%s""", (tipo, fonte, (trecho or "")[:400] or None, cid))


def aplicar_manual(conn, cid, tipo, txt):
    """Ajuste feito na página da licitação. tipo '' volta para a leitura automática."""
    numeros = [r[0] for r in conn.execute("SELECT numero FROM compra_itens WHERE compra_id=%s", (cid,)).fetchall()]
    if not tipo:
        conn.execute("UPDATE compras SET julgamento_manual=false, grupos_manual=NULL, julgamento_ok=false WHERE id=%s", (cid,))
        return
    grupos = grupos_manual(txt, numeros) if tipo == "grupo" else None
    if tipo == "global":
        grupos = {"Lote único": sorted(numeros)}
    conn.execute("UPDATE compras SET julgamento_manual=true, grupos_manual=%s WHERE id=%s", (txt or None, cid))
    gravar(conn, cid, tipo, "ajuste manual", None, grupos)


def classificar(conn, cid, link, plataforma):
    """Descobre o tipo de disputa e os grupos de uma licitação e grava."""
    manual = conn.execute("SELECT julgamento_manual, julgamento, grupos_manual FROM compras WHERE id=%s", (cid,)).fetchone()
    if manual and manual[0]:  # itens baixados de novo: reaplica o ajuste manual
        return aplicar_manual(conn, cid, manual[1], manual[2])
    numeros = [r[0] for r in conn.execute("SELECT numero FROM compra_itens WHERE compra_id=%s", (cid,)).fetchall()]
    gov = id_comprasgov(link)
    if gov:
        g = grupos_comprasgov(gov)
        if g is not None:
            soltos = set(numeros) - {n for xs in g.values() for n in xs}
            if not g:
                return gravar(conn, cid, "item", "Compras.gov.br", None, None)
            if len(g) == 1 and not soltos:
                return gravar(conn, cid, "global", "Compras.gov.br", None, g)
            return gravar(conn, cid, "grupo", "Compras.gov.br", None, g)
    arqs = conn.execute("SELECT titulo, tipo, url FROM compra_arquivos WHERE compra_id=%s ORDER BY seq", (cid,)).fetchall()
    tipo, fonte, trecho, texto = criterio_arquivos(arqs)
    grupos = None
    if tipo in ("grupo", "global") and texto:
        grupos = grupos_termo_estado(texto, numeros)
        if grupos and len(grupos) == 1:
            tipo = "global"
    if tipo == "global" and not grupos and numeros:
        grupos = {"Lote único": sorted(numeros)}
    gravar(conn, cid, tipo, fonte, trecho, grupos)


def classificar_pendentes(conn, limite=25, prazo_s=240):
    """Classifica as licitações abertas que deram match e ainda não foram lidas (as que fecham antes vêm primeiro)."""
    from . import db
    pend = conn.execute("""SELECT c.id, c.link_origem, c.plataforma FROM compras c
                           WHERE NOT c.julgamento_ok AND c.itens_ok AND c.encerramento > %s
                             AND (c.julgamento_manual OR EXISTS (SELECT 1 FROM matches m WHERE m.compra_id=c.id))
                           ORDER BY c.encerramento LIMIT %s""", (db.agora(), limite)).fetchall()
    inicio, n = time.time(), 0
    for cid, link, plat in pend:
        if time.time() - inicio > prazo_s:
            break
        try:
            classificar(conn, cid, link, plat)
            n += 1
        except Exception as ex:
            print("julgamento falhou", cid, ex)
            conn.rollback()
            conn.execute("UPDATE compras SET julgamento_ok=true, julgamento_em=now() WHERE id=%s", (cid,))
        conn.commit()
    return n
