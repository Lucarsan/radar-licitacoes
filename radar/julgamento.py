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


def _limpar_imagem(caminho):
    """Tira o fundo cinza (retícula) das faixas sombreadas das tabelas escaneadas ("LOTE 01 - ...", "VALOR GLOBAL DO
    LOTE"), que o tesseract lê como lixo: desfoca um pouco e passa para preto e branco. Sem o Pillow, não mexe."""
    try:
        from PIL import Image, ImageFilter
        im = Image.open(caminho).convert("L").filter(ImageFilter.GaussianBlur(1.0))
        im.point(lambda v: 0 if v < 140 else 255).save(caminho)
    except Exception:
        pass


def _ocr(dados, paginas=OCR_PAGINAS, psm="3", limpar=False):
    """Texto das primeiras páginas de um PDF escaneado (imagem), via pdftoppm + tesseract em português.
    psm 6 lê melhor as tabelas (linha a linha). `limpar` tira o fundo cinza das faixas sombreadas antes de ler.
    As páginas são lidas em paralelo (um tesseract por núcleo)."""
    from concurrent.futures import ThreadPoolExecutor
    with tempfile.TemporaryDirectory() as d:
        pdf = os.path.join(d, "e.pdf")
        with open(pdf, "wb") as f:
            f.write(dados)
        try:
            subprocess.run(["pdftoppm", "-r", "200", "-gray", "-f", "1", "-l", str(paginas), "-png", pdf, os.path.join(d, "p")],
                           check=True, timeout=180, capture_output=True)
        except Exception:
            return ""

        def ler(img):
            caminho = os.path.join(d, img)
            if limpar:
                _limpar_imagem(caminho)
            try:
                r = subprocess.run(["tesseract", caminho, "-", "-l", "por", "--psm", psm],
                                   timeout=120, capture_output=True, text=True, env={**os.environ, "OMP_THREAD_LIMIT": "1"})
                return r.stdout or ""
            except Exception:
                return ""

        imagens = sorted(x for x in os.listdir(d) if x.endswith(".png"))
        with ThreadPoolExecutor(max(1, min(4, os.cpu_count() or 1))) as ex:
            return "\n\f\n".join(ex.map(ler, imagens))   # \f separa as páginas (subitens tira cabeçalho/rodapé por página)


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
            nomes.sort(key=lambda n: _ordem_arquivo(os.path.basename(n), ""))   # a pasta "Edital e anexos" fazia todo anexo passar por edital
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
    if isinstance(url, (bytes, bytearray, memoryview)):   # arquivo anexado na página da licitação
        return bytes(url)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=90) as r:
        tam = int(r.headers.get("Content-Length") or 0)
        if tam and tam > MAX_PDF:
            return None
        return r.read(MAX_PDF + 1)


def _ordem_arquivo(titulo, tipo):
    if tipo == "anexado":
        return 0
    o = _ordem_nome(norm(titulo))
    return o if o < 9 else _ordem_nome(norm(tipo or ""))


def _ordem_nome(s):
    if "PARTICIPACAO" in s:            # termo de participação das cotações do Portal de Compras do Ceará
        return 0
    if "EDITAL" in s and not re.match(r"\W*(?:\w+\s+)?ANEXO", s) and "MINUTA" not in s:
        return 0                        # "Edital", "EDITAL_E_ANEXOS": o edital em si
    if "TERMO DE REFERENCIA" in s or re.search(r"\bTR\b", s):
        return 1
    if "AVISO" in s:                    # o aviso às vezes é a página do jornal com avisos de outras licitações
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
            if not tipo_j and ocr_disponivel() and _imagem_de_pagina_inteira(pdf):
                # escaneado com o texto do próprio scanner, que costuma vir ilegível: lê de novo por OCR
                texto = _ocr(pdf, OCR_PAGINAS + 4)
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
# "12.0 Frasco R$ 11,82": quantidade com ponto decimal e a unidade entre ela e o preço
_QTD_UND = re.compile(r"\s(\d{1,3}(?:\.\d{3})+|\d+)(?:[.,](\d{1,2}))?\s+(?:[A-Za-zÀ-ÿ/.]+\s+){1,3}R\$")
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
    lotes, ordem, atual, secao, vistos = {}, [], None, None, set()
    todas = (texto or "").split("\n")
    for i_l, linha in enumerate(todas):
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
            q = _QTD_UND.search(linha) or _QTD.search(linha)
            qtd = float(q.group(1).replace(".", "") + "." + (q.group(2) or "0")) if q else None
            if ult < num <= ult + 10:          # ordem crescente; descarta números soltos de descrições quebradas
                atual["linhas"][num] = qtd
            # lote com itens fora de sequência (lote 1 = itens 1 a 37 + 122 e 123; lote 2 começando no 38): guarda a
            # lista exata. Linha de item quebrada em duas ("8 CANETA ... 0.7" / "(AZUL) 5.0 Caixa R$ ..."): junta
            # com a de baixo. Aceita o número se ainda não apareceu em nenhum lote e a linha tem preço (ou segue
            # a sequência do lote).
            if "R$" not in linha and i_l + 1 < len(todas) and "R$" in todas[i_l + 1] \
                    and not _LOTE_FIM.match(todas[i_l + 1]) \
                    and not (_LINHA_ITEM.match(todas[i_l + 1]) and int(_LINHA_ITEM.match(todas[i_l + 1]).group(1)) == num + 1):
                linha = linha + " " + todas[i_l + 1]
                q = _QTD_UND.search(linha) or _QTD.search(linha)
                qtd = float(q.group(1).replace(".", "") + "." + (q.group(2) or "0")) if q else qtd
            ult_s = max(atual.get("soltos", {}), default=0)
            if num not in vistos and ("R$" in linha or ult_s < num <= ult_s + 10):
                vistos.add(num)
                atual.setdefault("soltos", {})[num] = qtd
    lotes = {n: l for n, l in lotes.items() if l["linhas"] or l.get("soltos")}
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
    faixas = {n: range(min(lotes[n]["linhas"]), max(lotes[n]["linhas"]) + 1) if lotes[n]["linhas"] else range(0) for n in ordem}
    cobertos = [x for f in faixas.values() for x in f]
    if len(cobertos) == len(set(cobertos)) and sorted(cobertos) == numeros:
        mapa = {n: {x: x for x in f} for n, f in faixas.items()}
        if _confere(mapa):
            return {_nome(n, lotes[n]): list(faixas[n]) for n in ordem}
    # 1b) itens fora de sequência: cada lote é exatamente a lista de itens lida debaixo dele
    soltos = {n: lotes[n].get("soltos", {}) for n in ordem}
    todos = [x for d in soltos.values() for x in d]
    if todos and len(todos) == len(set(todos)) and sorted(todos) == numeros:
        lin = {n: lotes[n]["linhas"] for n in ordem}
        for n in ordem:
            lotes[n]["linhas"] = soltos[n]
        if _confere({n: {x: x for x in soltos[n]} for n in ordem}):
            return {_nome(n, lotes[n]): sorted(soltos[n]) for n in ordem}
        for n in ordem:
            lotes[n]["linhas"] = lin[n]
    # 2) numeração recomeça em cada lote: tamanho = maior número lido; casa pela ordem dos itens no PNCP
    if all(lotes[n]["linhas"] and min(lotes[n]["linhas"]) <= 3 for n in ordem):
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


_DINHEIRO = re.compile(r"(\d{1,3}(?:\.\d{3})+|\d{1,3}),(\d{2})(?!\d)")
_ANCORA = re.compile(r"\b(?:LOTE|GRUPO|TOTAL|SUBTOTAL|VALOR ESTIMADO)\b|^\s*0?\d{1,2}\s*[-–—]\s*[A-Z]")
_LOTE_NUM = re.compile(r"\b(?:LOTE|GRUPO)S?\s*(?:N\s*)?0*(\d{1,2})\b")
_RETIFICA = re.compile(r"RETIFIC|ERRATA|ADENDO|ALTERAC|REPUBLICAC|ADITAMENTO")
_NAO_LER = re.compile(r"IMPUGNA|ESCLARECIMENTO|RECURSO|\bATA\b|RESULTADO|HOMOLOG|ADJUDICA|CONTRATO|EMPENHO")


def so_leia_se(texto):
    """Num adendo/errata, tira os trechos "Onde se lê" (o texto antigo) e fica com o "Leia-se" e o resto."""
    linhas, fora, out = (texto or "").split("\n"), False, []
    if not any(re.search(r"\bLEIA[- ]SE\b", norm(l)) for l in linhas):
        return texto or ""
    for l in linhas:
        n = norm(l)
        if re.search(r"\bONDE SE [LI1|]E\b", n):
            fora = True
            continue
        if re.search(r"\bLEIA[- ]SE\b", n):
            fora = False
            continue
        if not fora:
            out.append(l)
    return "\n".join(out)


def _nome_lote(texto, n):
    """Nome do lote n quando aparece legível ("LOTE 01 - KIT MATERIAL ESCOLAR" ou "01 - Kit de material escolar R$ ...")."""
    for l in texto.split("\n"):
        t = norm(l)
        # até ~10 caracteres de lixo antes (borda da faixa sombreada lida pelo OCR: "CO TT LOTE 03 - ...")
        m = (re.match(rf"^.{{0,10}}?\b(?:LOTE|GRUPO)\s*(?:N\s*)?0*{n}\s*[-–—:.]\s*([A-Z][A-Z ,/():]+)", t)
             or re.match(rf"^\W*0*{n}\s*[-–—]\s*([A-Z][A-Z ,/()]+?)\s+R\s?\$", t))
        if m:
            nome = re.sub(r"\s+", " ", m.group(1)).strip(" ,-:")
            nome = re.sub(r"(?:\s+\S{1,2})+$", "", nome)   # sobras do OCR no fim ("... EVENTOS O")
            palavras = [w for w in nome.split() if len(w) >= 3 and re.search(r"[AEIOU]", w)]
            if len(nome) >= 4 and len(palavras) >= 1 and sum(c.isalpha() or c == " " for c in nome) >= 0.9 * len(nome):
                return nome[:60].capitalize()
    return None


def grupos_por_valor(texto, itens):
    """Monta os lotes pelos valores: procura no texto os valores de cada lote ("TOTAL R$ 401.121,00",
    "02 - Fardamento escolar R$ 400.486,10", "LOTE 3 ... R$ ...") e divide os itens do PNCP, em ordem, em faixas
    cujas somas batem com esses valores. Serve para tabelas escaneadas, em que o OCR não lê os números dos itens.
    `itens` = [(numero, valor total estimado)]. Se o texto cita até o LOTE N, exige exatamente N lotes."""
    its = sorted((n, float(v)) for n, v in itens if v is not None)
    if len(its) < 2 or len(its) != len(itens):
        return None
    ancoras = set()
    for l in (texto or "").split("\n"):
        t = norm(l)
        if not _ANCORA.search(t):
            continue
        for m in _DINHEIRO.finditer(t):
            v = float(m.group(1).replace(".", "") + "." + m.group(2))
            if v >= 1:
                ancoras.add(v)
    if not ancoras:
        return None
    ancoras = sorted(ancoras)
    total = sum(v for _, v in its)

    def bate(soma):
        tol = max(0.5, soma * 0.0002)
        return soma < total - tol and any(abs(a - soma) <= tol for a in ancoras)

    cits = [int(x) for x in _LOTE_NUM.findall(norm(texto)) if 0 < int(x) <= 60]
    m_lotes = max(cits) if cits else None
    n = len(its)
    pre = [0.0]
    for _, v in its:
        pre.append(pre[-1] + v)
    # caminho[k][j]: dá para cobrir os j primeiros itens com k lotes; guarda onde o último lote começa
    alvos = [m_lotes] if m_lotes and m_lotes >= 2 else range(2, min(n, 20))
    for k_alvo in alvos:
        if k_alvo > n:
            continue
        caminho = [{0: None}]
        for k in range(1, k_alvo + 1):
            atual = {}
            for j in range(1, n + 1):
                for i in caminho[k - 1]:
                    if i < j and bate(pre[j] - pre[i]):
                        atual[j] = i
                        break
            caminho.append(atual)
        if n in caminho[k_alvo]:
            faixas, j = [], n
            for k in range(k_alvo, 0, -1):
                i = caminho[k][j]
                faixas.append([x for x, _ in its[i:j]])
                j = i
            faixas.reverse()
            grupos = {}
            for k, f in enumerate(faixas, 1):
                nome = _nome_lote(texto, k)
                grupos[f"Lote {k}" + (f": {nome}" if nome else "")] = f
            return grupos
    return None


_ROMANOS = {"I": 1, "V": 5, "X": 10, "L": 50}
_CAB_LOTE = re.compile(r"^\W{0,3}(?:LOTE|GRUPO)\s*(?:N\s*\.?\s*)?(0*\d{1,3}|[IVXL]{1,6})\b\s*[-–—:.]?\s*(.*)$")
_PARADA = {"COM", "PARA", "DE", "DA", "DO", "DAS", "DOS", "EM", "OU", "POR", "UND", "UNID", "UNIDADE", "PCT", "TIPO",
           "CAIXA", "PACOTE", "CORES", "COR", "MEDINDO", "APROXIMADAMENTE", "CARACTERISTICAS", "PRODUTO", "QUE", "SEM"}


def _num_lote(x):
    if x.isdigit():
        return int(x)
    v, ant = 0, 0
    for c in reversed(x):
        n = _ROMANOS.get(c, 0)
        v, ant = (v - n, ant) if n < ant else (v + n, n)
    return v if 0 < v <= 60 else None


def _qtd_variantes(q):
    try:
        q = float(q)
    except (TypeError, ValueError):
        return []
    if q != int(q):
        return [f"{q:.2f}".replace(".", ",")]
    i = int(q)
    return list({str(i), f"{i:,}".replace(",", ".")})


_INICIO_ITEM = re.compile(r"^\W{0,2}\d{1,3}\.\d{1,3}\b")


_NUM_EXT = {"UM": "1", "UMA": "1", "DOIS": "2", "DUAS": "2", "TRES": "3", "QUATRO": "4", "CINCO": "5", "SEIS": "6",
            "SETE": "7", "OITO": "8", "NOVE": "9", "DEZ": "10", "DOZE": "12"}


def _radical(w):
    w = _NUM_EXT.get(w, w)
    return w[:5] if len(w) >= 5 else w


def _qtd_regex(q):
    """Regex da quantidade como aparece nas tabelas: 1685 / 1.685 / 1.685,0 / 1.685,00."""
    try:
        q = float(q)
    except (TypeError, ValueError):
        return None
    if q <= 0:
        return None
    if q != int(q):
        alt = [f"{q:.2f}".replace(".", ","), f"{q:.1f}".replace(".", ",")]
    else:
        i = int(q)
        alt = sorted({str(i), f"{i:,}".replace(",", ".")}, key=len, reverse=True)
    return re.compile(r"(?<![\d.,/A-Z])(?:" + "|".join(re.escape(x) for x in alt) + r")(?:,0+)?(?![\d%A-Z]|[.,]\d)")


_NUM_ITEM = re.compile(r"^\W{0,2}\d{1,4}(?:\.\d{1,3})?\W{0,2}$|^\W{0,2}\d{1,3}\.\d{1,3}\s")


def grupos_por_descricao(texto, itens_desc):
    """Tenta cada tabela de lotes do texto (uma sequência de cabeçalhos 1, 2, 3... até a numeração recomeçar),
    na ordem, e depois o texto inteiro. Editais costumam repetir os lotes em outras tabelas (distribuição por
    secretaria, demanda), e uma quantidade igual numa delas não pode puxar o item para o lote errado."""
    brutas = (texto or "").split("\n")
    nl = [norm(l) for l in brutas]
    secoes, maior, ini = [], 0, None
    for i, t in enumerate(nl):
        m = _CAB_LOTE.match(t)
        if not (m and "R$" not in t and len(t) < 140):
            continue
        n = _num_lote(m.group(1))
        if n is None:
            continue
        if ini is None:
            ini = i
        elif n < maior and maior >= 2:          # recomeçou: começa outra tabela
            secoes.append((ini, i))
            ini, maior = i, 0
        maior = max(maior, n)
    if ini is not None:
        secoes.append((ini, len(nl)))
    for a, b in secoes[:6]:
        r = _grupos_por_descricao(nl[a:b], itens_desc, brutas[a:b])
        if r[0]:
            return r
    return _grupos_por_descricao(nl, itens_desc, brutas) if len(secoes) > 1 else (None, None)


def _grupos_por_descricao(nl, itens_desc, brutas):
    """Monta os lotes achando cada item do PNCP na tabela do edital/TR pela quantidade + descrição e vendo debaixo de
    qual cabeçalho de lote ele está ("LOTE 01 - ...", "GRUPO 2", "LOTE I", ou o lote escrito em cada linha).
    Não depende da numeração dos itens (1, 1.1, 01.001 ou o número interno do PNCP) nem de valores na tabela.
    As palavras são comparadas pelo radical (REVERSIVEL = REVERSIVEIS, TRES = 3), porque o PNCP costuma trazer a
    descrição padronizada do catálogo e o edital, a própria. `itens_desc` = [(numero, descricao, quantidade)].
    Retorna (grupos, nota) ou (None, None). A nota avisa quando o lote do edital tem bem mais linhas que os itens
    do PNCP (órgão cadastrou no PNCP só o 1º item de cada lote)."""
    cabs = []          # (linha, chave, nome)
    for i, t in enumerate(nl):
        m = _CAB_LOTE.match(t)
        if m and "R$" not in t and len(t) < 140:
            n = _num_lote(m.group(1))
            if n is None:
                continue
            resto = re.sub(r"\s+", " ", m.group(2)).strip(" -–—:.")
            nome = resto if resto and sum(c.isalpha() or c == " " for c in resto) >= 0.85 * len(resto) else ""
            cabs.append((i, (n, norm(nome)), nome))
    if len({c[1][0] for c in cabs}) < 2:
        return None, None
    eh_cab = {c[0] for c in cabs}
    # prefixos de 3 a 5 letras de cada palavra: "GEL" acha "GELEIA", "REVER" acha "REVERSIVEIS"
    rad = [{p for w in re.findall(r"[A-Z0-9,]+", t) for p in {_radical(w), w[:3], w[:4], w}} for t in nl]
    inicio = cabs[0][0]

    def lote_de(i):
        k = None
        for c in cabs:
            if c[0] <= i:
                k = c
            else:
                break
        return k

    def bloco(L):
        """Palavras da linha da quantidade e das linhas logo acima (a descrição), sem passar de um cabeçalho de lote."""
        w = set(rad[L]) | (rad[L + 1] if L + 1 < len(nl) and L + 1 not in eh_cab else set())
        for k in range(L - 1, max(inicio, L - 25) - 1, -1):
            w |= rad[k]
            if k in eh_cab or _NUM_ITEM.match(nl[k]):   # chegou no começo do item ("92", "1.1") ou no cabeçalho
                break
        return w

    blocos = {}

    def bl(L):
        if L not in blocos:
            blocos[L] = bloco(L)
        return blocos[L]

    todos = []          # (num, [(score, L)])
    for num, desc, qtd in itens_desc:
        toks = []
        for w in re.findall(r"[A-Z0-9]+", norm(desc)):
            if (len(w) >= 3 or w in _NUM_EXT.values()) and w not in _PARADA and not w.isdigit() or w in _NUM_EXT:
                r = _radical(w)
                if r not in toks:
                    toks.append(r)
            if len(toks) >= 8:
                break
        # medidas ("200L", "5000ML", "40CM") separam produtos quase iguais (saco de 100 L x saco de 200 L)
        medidas = [m for m in dict.fromkeys(re.findall(r"\b\d+(?:,\d+)?(?:L|ML|KG|G|M|CM|MM)\b", norm(desc)))][:3]
        rq = _qtd_regex(qtd)
        if len(toks) < 2 or rq is None:
            return None, None
        cands = []
        for L in range(inicio, len(nl)):
            if not rq.search(brutas[L].upper()):   # no texto original: "200mts" não é quantidade, "1.685,0 Litro" é
                continue
            b = bl(L)
            # o nome do produto (1ª palavra) pesa o dobro: é o que sempre aparece igual no PNCP e no edital
            sc = (2 * (toks[0] in b) + sum(t in b for t in toks[1:])) / (len(toks) + 1)
            if medidas:
                sc += 0.2 * sum(m in b for m in medidas) / len(medidas)
            if sc >= 0.3 and toks[0] in b:
                cands.append((sc, -L, L))
        cands.sort(reverse=True)
        todos.append((num, cands))
    # os itens mais inequívocos escolhem primeiro (maior nota e maior folga para o 2º lugar), para um produto não
    # pegar a linha de outro que tem a mesma quantidade
    def certeza(x):
        c = x[1]
        return (c[0][0], c[0][0] - (c[1][0] if len(c) > 1 else 0))
    grupos, usados, perdidos = {}, set(), []
    for num, cands in sorted(todos, key=lambda x: certeza(x) if x[1] else (0, 0), reverse=True):
        livres = [c for c in cands if c[2] not in usados]
        if livres and livres[0][0] < 0.5:
            empatados = [c for c in livres if c[0] > livres[0][0] - 0.15]
            if len({lote_de(c[2])[1][0] for c in empatados}) > 1:   # empate entre lotes diferentes: não dá para saber
                livres = []
        if not livres:
            perdidos.append(num)
            # até 10% dos itens (no mínimo 1) podem não ser achados (o PNCP às vezes tem outra quantidade que a do
            # edital); mais que isso, a leitura não é confiável
            if len(perdidos) > max(1, len(itens_desc) // 10):
                return None, None
            continue
        L = livres[0][2]
        usados.add(L)
        cab = lote_de(L)
        grupos.setdefault(cab[1], (cab, []))[1].append(num)
    # "GRUPO 1" sem nome (repetido em outra tabela ou em cada linha) é o mesmo "GRUPO 1 - EXCLUSIVO" quando só há um
    for k in [k for k in grupos if not k[1]]:
        nomeados = [x for x in grupos if x[0] == k[0] and x[1]]
        if len(nomeados) == 1:
            grupos[nomeados[0]][1].extend(grupos.pop(k)[1])
    if len(grupos) < 2:
        return None, None
    ordem = sorted(grupos.values(), key=lambda x: x[0][0])
    out = {}
    for cab, nums in ordem:
        n, nome = cab[1][0], cab[2]
        rot = f"Lote {n}" + (f": {nome[:60].capitalize()}" if nome else "")
        while rot in out:
            rot += " "
        out[rot] = sorted(nums)
    # quantas linhas de item cada lote tem no edital (números "1", "1.1", "01.001" no começo da linha)
    nota = None
    linhas_lote = []
    chaves = {k for k in grupos}
    for k, c in enumerate(cabs):
        fim = cabs[k + 1][0] if k + 1 < len(cabs) else len(nl)
        if c[1] in chaves and c is grupos[c[1]][0]:
            n_linhas = sum(1 for t in nl[c[0] + 1: fim] if re.match(r"^\W{0,2}(?:\d{1,3}\.\d{1,3}\b|\d{1,3}\s+[A-Z]{3})", t))
            linhas_lote.append((n_linhas, len(grupos[c[1]][1])))
    if perdidos:
        nota = (f"{len(perdidos)} {'item não foi achado' if len(perdidos) == 1 else 'itens não foram achados'} na tabela "
                f"dos lotes com a mesma quantidade do PNCP (item {', '.join(str(x) for x in sorted(perdidos))}); confira no edital")
    if linhas_lote and all(n >= 3 * m and n >= 3 for n, m in linhas_lote):
        media = round(sum(n for n, _ in linhas_lote) / len(linhas_lote))
        nota = (nota + "; " if nota else "") + (f"atenção: no PNCP cada lote aparece só com {'o 1º item' if all(m == 1 for _, m in linhas_lote) else 'parte dos itens'}; "
                f"no edital cada lote tem cerca de {media} itens, então o preço do PNCP não é o do lote inteiro")
    return out, nota


def _imagem_de_pagina_inteira(dados):
    """True se as primeiras páginas são escaneadas (uma imagem grande por página), mesmo com texto do scanner."""
    from pypdf import PdfReader
    try:
        rd = PdfReader(io.BytesIO(dados))
        paginas = rd.pages[:3]
        for pg in paginas:
            xo = (pg.get("/Resources") or {}).get("/XObject") or {}
            grande = False
            for k in xo:
                o = xo[k].get_object()
                if o.get("/Subtype") == "/Image" and int(o.get("/Width") or 0) * int(o.get("/Height") or 0) >= 1_000_000:
                    grande = True
            if not grande:
                return False
        return bool(paginas)
    except Exception:
        return False


def _n_paginas(dados):
    from pypdf import PdfReader
    try:
        return len(PdfReader(io.BytesIO(dados)).pages)
    except Exception:
        return 0


OCR_TABELAS_MAX = 90   # páginas lidas por OCR quando os lotes estão numa tabela escaneada (a do TR pode ir longe)


def _compor(texto, numeros, itens, valores, descs=None):
    """(grupos, nota) ou (None, None)."""
    t = so_leia_se(texto)
    g = grupos_termo_estado(t, numeros) or grupos_tabela_edital(t, itens)
    if g:
        return g, None
    if descs:
        g, nota = grupos_por_descricao(t, descs)
        if g:
            return g, nota
    g = grupos_por_valor(t, valores)
    return (g, None) if g else (None, None)


def composicao_arquivos(arquivos, numeros, itens, valores, texto_criterio=None, nome_criterio=None, prazo_s=150, descs=None):
    """Procura quais itens formam cada lote em todos os arquivos da licitação: primeiro as retificações/erratas/
    adendos (o mais novo vence, porque podem ter mudado os lotes), depois o arquivo onde estava o critério e, por
    fim, os outros anexos (TR etc.). Quando o PDF é escaneado e a tabela não sai do texto, lê por OCR.
    Retorna (grupos, nome do arquivo, nota) ou (None, None, None)."""
    inicio = time.time()
    validos = [(i, a) for i, a in enumerate(arquivos) if a[2] and not _NAO_LER.search(norm(f"{a[0]} {a[1]}"))]
    anexados = [a for _, a in validos if a[1] == "anexado"]
    retif = [a for i, a in sorted(validos, key=lambda x: -x[0])
             if a not in anexados and _RETIFICA.search(norm(f"{a[0]} {a[1]}"))]
    outros = sorted([a for _, a in validos if a not in retif and a not in anexados], key=lambda a: _ordem_arquivo(a[0], a[1]))
    fila = [("arq", a) for a in anexados + retif] + ([("texto", (nome_criterio, texto_criterio))] if texto_criterio else []) \
        + [("arq", a) for a in outros]
    lidos = set()
    for tipo, x in fila[:8]:
        if time.time() - inicio > prazo_s:
            break
        if tipo == "texto":
            g, nota = _compor(x[1], numeros, itens, valores, descs)
            if g:
                return g, x[0], nota
            continue
        titulo, _, url = x
        chave = url if isinstance(url, str) else id(url)
        if chave in lidos:
            continue
        lidos.add(chave)
        try:
            dados = baixar(url)
        except Exception:
            continue
        if not dados or len(dados) > MAX_PDF:
            continue
        for nome, pdf in _pdfs(dados, titulo):
            if nome_criterio and nome == nome_criterio and texto_criterio:
                texto = texto_criterio
            else:
                texto = ler_pdf(pdf)
            g, nota = _compor(texto, numeros, itens, valores, descs)
            if g:
                return g, nome, nota
            if ocr_disponivel() and _imagem_de_pagina_inteira(pdf):
                pags = min(_n_paginas(pdf) or OCR_TABELAS_MAX, OCR_TABELAS_MAX)
                # primeiro sem o fundo cinza das faixas sombreadas (onde ficam "LOTE 01 - ..." e o valor de cada
                # lote); se não sair, a leitura crua, que às vezes pega melhor as linhas dos itens
                for limpar in (True, False):
                    if time.time() - inicio >= prazo_s:
                        break
                    g, nota = _compor(_ocr(pdf, pags, psm="6", limpar=limpar), numeros, itens, valores, descs)
                    if g:
                        return g, nome, nota
    return None, None, None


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
def _viva(conn):
    """A mesma conexão, ou uma nova se o banco a encerrou durante uma leitura demorada (download + OCR)."""
    try:
        conn.execute("SELECT 1").fetchone()
        return conn
    except Exception:
        from . import db
        try:
            conn.close()
        except Exception:
            pass
        return db.conectar()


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
    linhas = conn.execute("""SELECT numero, quantidade, coalesce(valor_total, valor_unit_est * quantidade), descricao
                             FROM compra_itens WHERE compra_id=%s ORDER BY numero""", (cid,)).fetchall()
    itens = [(r[0], r[1]) for r in linhas]
    valores = [(r[0], r[2]) for r in linhas]
    descs = [(r[0], r[3], r[1]) for r in linhas]
    numeros = [r[0] for r in itens]
    gov = id_comprasgov(link)
    if gov:
        conn.commit()   # a consulta ao Compras.gov.br é lenta (pausas entre as chamadas): sem transação aberta
        g = grupos_comprasgov(gov)
        conn = _viva(conn)
        if g is not None:
            soltos = set(numeros) - {n for xs in g.values() for n in xs}
            modo = "item" if not g else ("global" if len(g) == 1 and not soltos else "grupo")
            gravar(conn, cid, modo, "Compras.gov.br", None, g or None)
            conn.commit()
            return conn
    arqs = [(f"anexado: {r[0]}", "anexado", bytes(r[1])) for r in conn.execute(
        "SELECT nome, dados FROM compra_anexos WHERE compra_id=%s ORDER BY id DESC", (cid,)).fetchall()]
    arqs += conn.execute("SELECT titulo, tipo, url FROM compra_arquivos WHERE compra_id=%s ORDER BY seq", (cid,)).fetchall()
    # a leitura dos arquivos (download + OCR) pode levar minutos: não deixa transação aberta enquanto isso, senão o
    # banco derruba a conexão por "idle in transaction" e a rodada inteira do robô cai
    conn.commit()
    tipo, fonte, trecho, texto = criterio_arquivos(arqs)
    grupos = None
    if tipo in ("grupo", "global"):
        nome_crit = fonte[len("edital ("):-1] if fonte and fonte.startswith("edital (") else None
        grupos, origem, nota = composicao_arquivos(arqs, numeros, itens, valores, texto, nome_crit, descs=descs)
        if grupos and origem and origem != nome_crit:
            fonte = f"{fonte}; lotes: {origem}"
        if grupos and nota:
            fonte = f"{fonte}; {nota}"
        if grupos and len(grupos) == 1:
            tipo = "global"
    if tipo == "global" and not grupos and numeros:
        grupos = {"Lote único": sorted(numeros)}
    conn = _viva(conn)
    gravar(conn, cid, tipo, fonte, trecho, grupos)
    conn.commit()
    return conn


def classificar_pendentes(conn, limite=25, prazo_s=240):
    """Classifica as licitações abertas que deram match e ainda não foram lidas (as que fecham antes vêm primeiro).
    Também tenta de novo, a cada 6 h, as que ficaram sem tipo por falha de leitura; as escaneadas, só onde há OCR."""
    from . import db
    ocr = ocr_disponivel()
    pend = conn.execute("""SELECT c.id, c.link_origem, c.plataforma FROM compras c
                           WHERE c.itens_ok AND c.encerramento > %s AND c.modalidade_id <> 4 AND c.duplicata_de IS NULL
                             AND (c.julgamento_manual OR EXISTS (SELECT 1 FROM matches m WHERE m.compra_id=c.id))
                             AND (NOT c.julgamento_ok
                                  OR (c.julgamento IS NULL AND NOT c.julgamento_manual
                                      AND coalesce(c.julgamento_fonte, 'não lido') LIKE 'não lido%%'
                                      AND (%s OR coalesce(c.julgamento_fonte, '') NOT LIKE '%%escaneado%%')
                                      AND (c.julgamento_em IS NULL OR c.julgamento_em < now() - interval '6 hours'))
                                  -- ganhou um arquivo anexado depois da última leitura
                                  OR (NOT c.julgamento_manual AND EXISTS (SELECT 1 FROM compra_anexos x WHERE x.compra_id=c.id
                                      AND x.criado_em > coalesce(c.julgamento_em, '-infinity')))
                                  -- por lote sem a composição: relê uma vez por dia (o leitor de tabelas pode ter melhorado)
                                  OR (c.julgamento = 'grupo' AND NOT c.julgamento_manual
                                      AND NOT EXISTS (SELECT 1 FROM compra_itens ci WHERE ci.compra_id=c.id AND ci.grupo IS NOT NULL)
                                      AND (c.julgamento_em IS NULL OR c.julgamento_em < now() - interval '24 hours')))
                           ORDER BY NOT c.julgamento_ok DESC, c.encerramento LIMIT %s""", (db.agora(), ocr, limite)).fetchall()
    conn.commit()
    inicio, n = time.time(), 0
    for cid, link, plat in pend:
        if time.time() - inicio > prazo_s:
            break
        # conexão própria para cada licitação: a leitura (download + OCR) pode levar minutos e o banco encerra
        # conexões paradas; assim uma leitura demorada não derruba a rodada inteira
        c = db.conectar()
        try:
            c = classificar(c, cid, link, plat) or c   # devolve a conexão que gravou (pode ser outra, nova)
            n += 1
        except Exception as ex:
            print("julgamento falhou", cid, ex)
            try:
                c.close()
            except Exception:
                pass
            c = db.conectar()
            c.execute("UPDATE compras SET julgamento_ok=true, julgamento_em=now() WHERE id=%s", (cid,))
            c.commit()
        finally:
            try:
                c.close()
            except Exception:
                pass
    return n
