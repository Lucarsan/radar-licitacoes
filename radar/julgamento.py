"""Descobre se a licitação é disputada por item, por grupo/lote ou pelo valor global, e quais itens formam cada grupo.

Fontes, da mais confiável para a menos:
  1. Compras.gov.br: a consulta pública dos itens de cada grupo (grupos têm número negativo: -1, -2, ...).
     Funciona para dispensas e pregões que rodam no Compras.gov.br.
  2. Texto do edital ou do aviso no PNCP: procura o critério ("menor preço por item", "por lote", "global") e,
     quando é por lote, monta os lotes pelas tabelas do edital ("LOTE 01 - ..." e as linhas dos itens).
     Se as tabelas não conferirem com os itens do PNCP, o painel avisa para conferir a composição.
  3. Ajuste manual na página da licitação (sempre vence).
"""
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
import zipfile

from .normaliza import norm

CNET = "https://cnetmobile.estaleiro.serpro.gov.br/comprasnet-fase-externa/public/v1/compras"
UA = "radar-licitacoes/1.0 (LK Infortech)"
PAUSA = 1.5            # segundos entre chamadas ao Compras.gov.br (o servidor limita a frequência)
MAX_PDF = int(float(os.environ.get("EDITAL_MAX_MB") or 25) * 1_000_000)   # não baixa editais maiores que isso
MAX_PAGINAS = 150      # as tabelas dos lotes costumam ficar no meio do edital ou no TR anexo
OCR_PAGINAS = 6        # páginas lidas por OCR quando o edital é escaneado (o critério costuma estar no começo)


def ocr_disponivel():
    return bool(shutil.which("tesseract") and shutil.which("pdftoppm"))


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
_Q = r"[\"“”']?"   # aspas em volta do critério: “MENOR PREÇO”, POR GRUPO
_PADROES = [
    # (tipo, regex, peso)
    ("grupo", rf"{_CRIT}{_Q}(?: GLOBAL| UNITARIO| TOTAL)?{_Q},?(?: -)? (?:POR|DO|DE CADA) (?:LOTE|GRUPO)", 3),
    ("item", rf"{_CRIT}{_Q}(?: UNITARIO| TOTAL)?{_Q},?(?: -)? (?:(?:POR|DO|DE CADA) )?ITEM\b", 3),
    ("grupo", r"(?:LICITACAO|CONTRATACAO|DISPUTA|ADJUDICACAO) POR (?:LOTE|GRUPO)S?\b", 1),
    ("item", r"(?:LICITACAO|DISPUTA|ADJUDICACAO) POR ITENS?\b", 1),
    ("global", rf"{_CRIT} GLOBAL(?! POR (?:LOTE|GRUPO|ITEM))", 2),
    ("grupo", r"(?:ADJUDICACAO|JULGAMENTO|DISPUTA|PROPOSTAS?) (?:SERA |SERAO |SE DARA |DAR-SE-A |OCORRERA |SERA REALIZAD[AO] )?(?:FEITA |REALIZADA |EFETUADA )?(?:POR|POR MEIO DE) (?:LOTE|GRUPO)", 2),
    ("item", r"(?:ADJUDICACAO|JULGAMENTO|DISPUTA|PROPOSTAS?) (?:SERA |SERAO |SE DARA |DAR-SE-A |OCORRERA |SERA REALIZAD[AO] )?(?:FEITA |REALIZADA |EFETUADA )?(?:POR|POR MEIO DE) ITEM", 2),
    ("item", r"CRITERIO DE JULGAMENTO:? (?:O )?(?:DE )?MENOR PRECO,? (?:POR|DO) ITEM", 3),
]
_RES = [(t, re.compile(p), w) for t, p, w in _PADROES]


def _ocr(dados, paginas=OCR_PAGINAS):
    """Texto das primeiras páginas de um PDF escaneado (imagem), via pdftoppm + tesseract em português."""
    with tempfile.TemporaryDirectory() as d:
        pdf = os.path.join(d, "e.pdf")
        with open(pdf, "wb") as f:
            f.write(dados)
        try:
            subprocess.run(["pdftoppm", "-r", "200", "-gray", "-f", "1", "-l", str(paginas), "-png", pdf, os.path.join(d, "p")],
                           check=True, timeout=180, capture_output=True)
        except Exception:
            return ""
        partes = []
        for img in sorted(x for x in os.listdir(d) if x.endswith(".png")):
            try:
                r = subprocess.run(["tesseract", os.path.join(d, img), "-", "-l", "por", "--psm", "3"],
                                   timeout=120, capture_output=True, text=True)
                partes.append(r.stdout or "")
            except Exception:
                continue
        return "\n".join(partes)


def ler_pdf(dados):
    """Texto do PDF. Se for escaneado (quase sem texto) e houver OCR, lê as primeiras páginas por OCR."""
    from pypdf import PdfReader
    texto, n = "", 0
    try:
        rd = PdfReader(io.BytesIO(dados))
        partes = []
        for i, pg in enumerate(rd.pages):
            if i >= MAX_PAGINAS:
                break
            n += 1
            try:
                partes.append(pg.extract_text() or "")
            except Exception:
                continue
        texto = "\n".join(partes)
    except Exception:
        pass
    if len(texto.strip()) < 200 * max(1, min(n, 3)) and ocr_disponivel():
        texto = (texto + "\n" + _ocr(dados)).strip()
    return texto


def _escaneado(texto):
    return len((texto or "").strip()) < 200


def _pdfs(dados, titulo):
    """[(nome, bytes do PDF)]: o próprio arquivo, ou os PDFs de dentro de um ZIP (edital primeiro)."""
    if dados.startswith(b"%PDF"):
        return [(titulo, dados)]
    if dados.startswith(b"PK"):
        try:
            z = zipfile.ZipFile(io.BytesIO(dados))
            nomes = [n for n in z.namelist() if n.lower().endswith(".pdf") and z.getinfo(n).file_size <= MAX_PDF]
            nomes.sort(key=lambda n: _ordem_arquivo(n, ""))
            return [(f"{titulo} › {os.path.basename(n)}", z.read(n)) for n in nomes[:4]]
        except Exception:
            return []
    return []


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
    """Lê os arquivos que interessam (edital, termo de participação, aviso, TR) até achar o critério. Sem nenhum
    com nome conhecido, lê os primeiros arquivos publicados. Retorna (tipo, fonte, trecho, texto do arquivo);
    quando não acha, tipo é None e fonte diz o motivo (começa com 'não lido' quando vale tentar de novo)."""
    validos = [a for a in arquivos if a[2]]
    candidatos = sorted([a for a in validos if _ordem_arquivo(a[0], a[1]) < 9],
                        key=lambda a: _ordem_arquivo(a[0], a[1]))[:max_arquivos] or validos[:max_arquivos]
    if not candidatos:
        return None, "não lido: nenhum arquivo publicado no PNCP", None, None
    falhas, grandes, escaneados, lidos = 0, 0, 0, 0
    for titulo, tipo, url in candidatos:
        try:
            dados = baixar(url)
        except Exception:
            falhas += 1
            continue
        if not dados:
            grandes += 1
            continue
        if len(dados) > MAX_PDF:
            grandes += 1
            continue
        for nome, pdf in _pdfs(dados, titulo):
            texto = ler_pdf(pdf)
            if _escaneado(texto):
                escaneados += 1
                continue
            lidos += 1
            tipo_j, trecho = criterio_texto(texto)
            if tipo_j:
                return tipo_j, f"edital ({nome})", trecho, texto
    if lidos:
        return None, "edital lido, mas o critério (por item ou por lote) não está escrito de forma reconhecível", None, None
    if escaneados:
        return None, ("não lido: o edital é escaneado (imagem) e o OCR não achou o critério" if ocr_disponivel()
                      else "não lido: o edital é escaneado (imagem); vai ser lido por OCR na próxima rodada do robô"), None, None
    if grandes:
        return None, "não lido: o arquivo do edital é grande demais para baixar aqui", None, None
    if falhas:
        return None, "não lido: o PNCP não entregou o arquivo; tento de novo mais tarde", None, None
    return None, "não lido: o arquivo publicado não é PDF", None, None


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


_LOTE_CAB = re.compile(r"^\s*(?:LOTE|GRUPO)\s*(?:N\.?\s*[º°O]?\.?\s*)?0*(\d{1,3})\b\s*[-–—:.]?\s*(.*)$", re.I)
_LOTE_FIM = re.compile(r"^\s*(?:VALOR\s+(?:TOTAL|GLOBAL|ESTIMADO)|SUBTOTAL|TOTAL\s+(?:DO|DE|DA|GERAL))\b", re.I)
_LINHA_ITEM = re.compile(r"^\s*(\d{1,4})\s+[A-Za-zÀ-ÿ]")
_QTD = re.compile(r"\s(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d+))?\s+R\$")
_SECAO_COTA = re.compile(r"^\s*(?:COTA\s+RESERVADA|EXCLUSIV|RESERVAD)", re.I)
_SECAO_AMPLA = re.compile(r"^\s*AMPLA\s+(?:CONCORR|PARTICIPA)", re.I)


def grupos_tabela_edital(texto, itens):
    """Composição dos lotes nas tabelas do edital/TR ("LOTE 01 - NOME" seguido das linhas dos itens).
    `itens` = [(numero no PNCP, quantidade)]. Aceita os dois jeitos de numerar:
      - contínuo (lote 2 começa no 91): usa os números como estão;
      - recomeçando em cada lote (1, 2, ... de novo): casa pela ordem, lote a lote.
    Só devolve se a soma bater com os itens do PNCP e as quantidades lidas conferirem."""
    numeros = sorted(n for n, _ in itens)
    qtd_pncp = {n: q for n, q in itens}
    lotes, ordem, atual, secao = {}, [], None, None
    for linha in (texto or "").split("\n"):
        if _SECAO_COTA.match(linha):
            secao = "cota"
        elif _SECAO_AMPLA.match(linha):
            secao = "ampla"
        cab = _LOTE_CAB.match(linha)
        if cab and "R$" not in linha:
            n = int(cab.group(1))
            if n not in lotes:
                nome = re.sub(r"\s+", " ", cab.group(2)).strip(" -–—:.")
                lotes[n] = dict(nome=nome, secao=secao, linhas={})
                ordem.append(n)
            atual = lotes[n]
            continue
        if _LOTE_FIM.match(linha):
            atual = None
            continue
        it = _LINHA_ITEM.match(linha)
        if atual is not None and it:
            num = int(it.group(1))
            ult = max(atual["linhas"], default=0)
            if ult < num <= ult + 10:          # ordem crescente; descarta números soltos de descrições quebradas
                q = _QTD.search(linha)
                atual["linhas"][num] = float(q.group(1).replace(".", "") + "." + (q.group(2) or "0")) if q else None
    lotes = {n: l for n, l in lotes.items() if l["linhas"]}
    if not lotes:
        return None

    def _nome(n, l):
        rotulo = f"Lote {n}"
        if l["nome"]:
            rotulo += f": {l['nome'][:60].capitalize()}"
        if l["secao"] == "cota":
            rotulo += " (cota ME/EPP)"
        return rotulo

    def _confere(mapa):
        """mapa: {numero no edital do lote n: numero no PNCP}. Quantidades lidas precisam bater (>= 80%)."""
        testes = acertos = 0
        for n, l in lotes.items():
            for num, q in l["linhas"].items():
                pn = mapa[n].get(num)
                if q is None or pn is None or qtd_pncp.get(pn) is None:
                    continue
                testes += 1
                acertos += abs(float(qtd_pncp[pn]) - q) < 0.01
        return testes == 0 or acertos >= 0.8 * testes

    ordem = [n for n in ordem if n in lotes]
    # 1) numeração contínua: cada lote é a faixa do menor ao maior item lido
    faixas = {n: range(min(lotes[n]["linhas"]), max(lotes[n]["linhas"]) + 1) for n in ordem}
    cobertos = [x for f in faixas.values() for x in f]
    if len(cobertos) == len(set(cobertos)) and sorted(cobertos) == numeros:
        mapa = {n: {x: x for x in f} for n, f in faixas.items()}
        if _confere(mapa):
            return {_nome(n, lotes[n]): list(faixas[n]) for n in ordem}
    # 2) numeração recomeça em cada lote: tamanho = maior número lido; casa pela ordem dos itens no PNCP
    if all(min(lotes[n]["linhas"]) <= 3 for n in ordem):
        tamanhos = [max(lotes[n]["linhas"]) for n in ordem]
        if sum(tamanhos) == len(numeros):
            mapa, grupos, i = {}, {}, 0
            for n, t in zip(ordem, tamanhos):
                fatia = numeros[i:i + t]
                mapa[n] = {k + 1: pn for k, pn in enumerate(fatia)}
                grupos[_nome(n, lotes[n])] = fatia
                i += t
            if _confere(mapa):
                return grupos
    return None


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
    itens = conn.execute("SELECT numero, quantidade FROM compra_itens WHERE compra_id=%s", (cid,)).fetchall()
    numeros = [r[0] for r in itens]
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
        grupos = grupos_termo_estado(texto, numeros) or grupos_tabela_edital(texto, itens)
        if grupos and len(grupos) == 1:
            tipo = "global"
    if tipo == "global" and not grupos and numeros:
        grupos = {"Lote único": sorted(numeros)}
    gravar(conn, cid, tipo, fonte, trecho, grupos)


def classificar_pendentes(conn, limite=25, prazo_s=240):
    """Classifica as licitações abertas que deram match e ainda não foram lidas (as que fecham antes vêm primeiro).
    Também tenta de novo, a cada 6 h, as que ficaram sem tipo por falha de leitura; as escaneadas, só onde há OCR."""
    from . import db
    ocr = ocr_disponivel()
    pend = conn.execute("""SELECT c.id, c.link_origem, c.plataforma FROM compras c
                           WHERE c.itens_ok AND c.encerramento > %s AND c.modalidade_id <> 4
                             AND (c.julgamento_manual OR EXISTS (SELECT 1 FROM matches m WHERE m.compra_id=c.id))
                             AND (NOT c.julgamento_ok
                                  OR (c.julgamento IS NULL AND NOT c.julgamento_manual
                                      AND coalesce(c.julgamento_fonte, 'não lido') LIKE 'não lido%%'
                                      AND (%s OR coalesce(c.julgamento_fonte, '') NOT LIKE '%%escaneado%%')
                                      AND (c.julgamento_em IS NULL OR c.julgamento_em < now() - interval '6 hours'))
                                  -- por lote sem a composição: relê uma vez por dia (o leitor de tabelas pode ter melhorado)
                                  OR (c.julgamento = 'grupo' AND NOT c.julgamento_manual
                                      AND NOT EXISTS (SELECT 1 FROM compra_itens ci WHERE ci.compra_id=c.id AND ci.grupo IS NOT NULL)
                                      AND (c.julgamento_em IS NULL OR c.julgamento_em < now() - interval '24 hours')))
                           ORDER BY NOT c.julgamento_ok DESC, c.encerramento LIMIT %s""", (db.agora(), ocr, limite)).fetchall()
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
