"""Itens do termo de referência quando o PNCP tem só um item genérico.

Ex.: o PNCP mostra 1 item "SERVIÇO DE CONFECÇÃO E IMPRESSÃO DE MATERIAL GRÁFICO", quantidade 1, e o edital traz o
"detalhamento dos quantitativos" com 59 produtos (adesivo, agenda, banner...), cada um com unidade e quantidade.
O radar lê essa tabela no texto do PDF e guarda os itens em compra_subitens.

A tabela é reconhecida por linhas numeradas em sequência (1, 2, 3...) que terminam com a unidade e a quantidade
("UND 662.393", "M² 5.165"). A descrição pode ocupar várias linhas e o número pode vir antes ou no meio dela.
"""
import re
from collections import Counter

UNIDADES = (r"UND|UNID\.?|UNIDADES?|UN|UNs?|M²|M2|M³|M3|MT|METROS?|ML|KG|G|CX|CAIXAS?|PCT|PACOTES?|RESMAS?|RS|"
            r"LITROS?|L|PAR(?:ES)?|JOGOS?|KITS?|ROLOS?|FOLHAS?|FLS?|CENTOS?|CENTO|MILHEIROS?|MIL|SERVI[CÇ]OS?|SV|SERV|"
            r"DI[AÁ]RIAS?|M[EÊ]S(?:ES)?|HORAS?|H|BLOCOS?|TAL[AÃ]O|TAL[OÕ]ES|FRASCOS?|GAL[AÃ]O|GL|FD|FARDOS?|SACOS?|"
            r"PE[CÇ]AS?|P[CÇ]|CJ|CONJUNTOS?|BOBINAS?|CARTELAS?|DZ|D[UÚ]ZIAS?|TUBOS?|VB|VERBA|EVENTOS?|SERVI[CÇ]O")
_FIM = re.compile(r"(?:^|\s)(" + UNIDADES + r")\s*[:.]?\s+(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d{1,3}))?\s*$", re.I)
_INICIO = re.compile(r"^(\d{1,3})(?:\s*[.)\-–]?\s+(.*))?$")
_SO_UN = re.compile(r"^(?:" + UNIDADES + r")$", re.I)
_SO_QTD = re.compile(r"^(?:\d{1,3}(?:\.\d{3})+|\d+)(?:,\d{1,3})?$")
_LIXO = re.compile(r"^(?:FL\.?\s*\|?\s*\d+|P[áa]gina \d+|\d+\s*/\s*\d+)$", re.I)
MAX_LINHAS_ITEM = 25     # uma descrição maior que isso é sinal de que não estamos numa tabela
MAX_PULO = 14            # linhas de cabeçalho/rodapé de página entre um item e o próximo


def _qtd(inteiro, dec):
    v = float(inteiro.replace(".", ""))
    return v + float(f"0.{dec}") if dec else v


def _limpar(texto):
    """Linhas do texto sem cabeçalhos e rodapés (linhas que se repetem em várias páginas)."""
    linhas = [re.sub(r"\s+", " ", x).strip() for x in (texto or "").splitlines()]
    freq = Counter(x for x in linhas if len(x) > 12)
    ls = [x for x in linhas if x and not _LIXO.match(x) and not (len(x) > 12 and freq[x] >= 3)]
    # unidade numa linha e quantidade na seguinte (células extraídas uma por linha): junta as duas
    out = []
    for x in ls:
        if out and _SO_QTD.match(x) and _SO_UN.match(out[-1].split(" ")[-1] if _SO_UN.match(out[-1]) else out[-1]):
            out[-1] = f"{out[-1]} {x}"
        else:
            out.append(x)
    return out


def _sequencia(ls, i0):
    """Itens numerados 1, 2, 3... a partir da linha i0 (que começa com '1'). [(n, descrição, unidade, qtd)]."""
    out, i, k = [], i0, 1
    while i < len(ls):
        # procura a linha que começa com o próximo número (pode haver cabeçalho de página antes)
        j, achou = i, None
        while j < len(ls) and j - i <= MAX_PULO:
            m = _INICIO.match(ls[j])
            if m and int(m.group(1)) == k:
                achou = j
                break
            if m and m.group(1) == "1" and out:   # outra tabela recomeçando do 1: esta acabou
                break
            j += 1
        if achou is None:
            break
        # a descrição pode começar antes do número (célula centralizada na vertical); só vale para a 1ª linha
        # anterior se ela não for o fim do item anterior
        partes = []
        if out and achou > i and not _FIM.search(ls[achou - 1]) and not _INICIO.match(ls[achou - 1]):
            pre = [x for x in ls[i:achou] if not _INICIO.match(x)]
            partes += pre[-3:]
        resto = _INICIO.match(ls[achou]).group(2) or ""
        fim, j = None, achou
        linha = resto
        while True:
            mf = _FIM.search(linha)
            if mf:
                fim = mf
                partes.append(linha[:mf.start()].strip())
                break
            partes.append(linha)
            j += 1
            if j >= len(ls) or j - achou > MAX_LINHAS_ITEM:
                break
            m = _INICIO.match(ls[j])
            if m and int(m.group(1)) == k + 1 and not _FIM.search(ls[j - 1]):
                # o número do próximo apareceu antes da quantidade deste: não é a tabela que procuramos
                break
            linha = ls[j]
        if not fim:
            break
        desc = re.sub(r"\s+", " ", " ".join(p for p in partes if p)).strip(" -–:")
        if not desc or len(desc) < 3:
            break
        out.append((k, desc, fim.group(1).upper(), _qtd(fim.group(2), fim.group(3))))
        k += 1
        i = j + 1
    return out


def detalhamento(texto, minimo=3):
    """A maior tabela de itens numerados com unidade e quantidade no texto (lista vazia se não houver)."""
    ls = _limpar(texto)
    melhor = []
    for i, x in enumerate(ls):
        m = _INICIO.match(x)
        if m and m.group(1) == "1":
            s = _sequencia(ls, i)
            if len(s) > len(melhor):
                melhor = s
    return melhor if len(melhor) >= minimo else []


def vale_a_pena(n_itens_pncp, linhas):
    """Só guarda quando o edital detalha mais que o PNCP (o PNCP tem um item genérico e o TR tem os produtos)."""
    return bool(linhas) and n_itens_pncp <= 5 and len(linhas) >= max(3, n_itens_pncp + 2)


def gravar(conn, cid, linhas, fonte):
    conn.execute("DELETE FROM compra_subitens WHERE compra_id=%s", (cid,))
    for n, desc, un, q in linhas:
        conn.execute("INSERT INTO compra_subitens (compra_id, numero, descricao, unidade, quantidade, fonte) "
                     "VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING", (cid, n, desc[:1500], un, q, fonte[:200]))


# ------------------------------------------------------------------ tabela escaneada (texto vindo do OCR)
# No OCR de uma tabela, a descrição de cada item ocupa várias linhas e o número, a unidade e a quantidade saem numa
# linha só, no meio dela (a célula é centralizada na vertical):
#     Decoração de 07 Palmeiras,
#     2 | com 100 leds cada, parado, SERVIÇO 1 R$C) R$)
#     fêmea, na cor branco frio,
# O OCR também perde números de item. Por isso a âncora de cada item é a linha com unidade + quantidade (+ preço em
# branco "R$ ( )" ou preenchido); o texto entre duas âncoras é dividido onde uma frase termina com ponto e a
# seguinte começa com maiúscula, o mais perto do meio da célula.
_ANCORA = re.compile(r"(?:^|[\s|(\[])(" + UNIDADES + r")\s*[)\]|:.]*\s*\|?\s*(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d{1,3}))?"
                     r"\s*(?:\|?\s*R\s*\$.*)?\s*\|?\s*$", re.I)
_NUM_ITEM = re.compile(r"^(\d{1,3})\s*[|\[\]I]?\s*(?=\S)")
_ROTULO = re.compile(r"^\W*[A-ZÀ-Ú][a-zà-ú]+(?:\s\w+)?\s*:")
_CAB_TABELA = re.compile(r"\bITEM\b|ESPECIFICA|DESCRI[CÇ]", re.I)
_PALAVRA = re.compile(r"(?<![A-Za-zÀ-ú])[a-zà-ú]{3,}(?![A-Za-zÀ-ú])")


def _vocab(paginas, topo):
    """Palavras que aparecem no cabeçalho (topo=True) ou rodapé de pelo menos 40% das páginas."""
    cont = Counter()
    for ls in paginas:
        zona = ls[:7] if topo else ls[-6:]
        cont.update({w.lower() for x in zona for w in re.findall(r"[A-Za-zÀ-ú]{3,}", x)})
    return {w for w, n in cont.items() if n >= max(2, 0.4 * len(paginas))}


def _lixo_ocr(x, vocab):
    ws = [w.lower() for w in re.findall(r"[A-Za-zÀ-ú]{3,}", x)]
    if len(_PALAVRA.findall(x)) < 2 and not re.search(r"\.\s*$", x) and (
            any(w in vocab for w in ws) or not re.search(r"[A-Za-zÀ-ú]?[a-zà-ú]{3,}", x)):
        return True       # quase sem palavra minúscula: logotipo, borda de tabela ("IEEE", "[[———", "Cidade de todos")
    return bool(ws) and sum(w in vocab for w in ws) >= len(ws) / 2 or bool(re.search(r"P[áa]gina \d+ de \d+", x))


def _paginas_limpas(texto):
    """Linhas do texto do OCR sem cabeçalho e rodapé de cada página (as páginas vêm separadas por \\f)."""
    paginas = [[re.sub(r"\s+", " ", x).strip() for x in p.splitlines()] for p in (texto or "").split("\f")]
    paginas = [[x for x in p if x] for p in paginas]
    paginas = [p for p in paginas if p]
    cab, rod = _vocab(paginas, True), _vocab(paginas, False)
    out = []
    for ls in paginas:
        i = 0
        while i < min(8, len(ls)) and _lixo_ocr(ls[i], cab) and not _ANCORA.search(ls[i]):
            i += 1
        j = len(ls)
        while j > i and len(ls) - j < 7 and _lixo_ocr(ls[j - 1], rod) and not _ANCORA.search(ls[j - 1]):
            j -= 1
        out += ls[i:j]
    return out


def _limpar_linha(x, ancora=False):
    """Tira da linha do OCR as colunas que não são descrição (local em maiúsculas, barras da tabela)."""
    x = re.sub(r"[|\[\]]", " ", x)
    if _PALAVRA.search(x):
        # palavras em maiúsculas no fim da linha são a coluna ao lado (ex.: "PRAÇA", "CHICO LEITE")
        x = re.sub(r"(?:\s+[A-ZÀ-Ú]{2,}[,.]?)+\s*$", "", x)
    return re.sub(r"\s+", " ", x).strip(" ,;'\"-–")


def _fim_de_frase(a, b):
    return bool(re.search(r"\.\s*[,:'\"-]?$", a.strip())) and bool(re.match(r"^[^a-záéíóúâêôãõç]*[A-ZÀ-Ú]", b))


def detalhamento_ocr(texto, minimo=3):
    """Itens de uma tabela escaneada: [(n, descrição, unidade, qtd)]. Lista vazia se não achar."""
    ls = _paginas_limpas(texto)
    ancoras = [i for i, x in enumerate(ls) if _ANCORA.search(x) and _PALAVRA.search(x[:_ANCORA.search(x).start()] or "x")]
    ancoras = [i for i, x in zip(ancoras, [ls[i] for i in ancoras]) if not re.search(r"R\s*\$\s*\(?\s*[\d.,]+\s*\)?\s*$", x)
               or _ANCORA.search(x)]
    if len(ancoras) < minimo:
        return []
    # a tabela é o maior bloco de âncoras próximas (o edital pode repetir a tabela no modelo de proposta)
    blocos, atual = [], [ancoras[0]]
    for a in ancoras[1:]:
        if a - atual[-1] <= 2 * MAX_LINHAS_ITEM + MAX_PULO:
            atual.append(a)
        else:
            blocos.append(atual)
            atual = [a]
    blocos.append(atual)
    bloco = max(blocos, key=len)
    if len(bloco) < minimo:
        return []
    # início da 1ª descrição: logo depois do cabeçalho da tabela (ITEM / ESPECIFICAÇÃO / DESCRIÇÃO)
    ini = bloco[0]
    for k in range(bloco[0] - 1, max(-1, bloco[0] - MAX_LINHAS_ITEM - 3), -1):
        if _CAB_TABELA.search(ls[k]):
            ini = k + 1
            break
    else:
        ini = max(0, bloco[0] - 6)
    antes = [list(range(ini, bloco[0]))]
    depois = []
    for a, b in zip(bloco, bloco[1:]):
        gap = list(range(a + 1, b))
        meio = len(antes[-1])          # célula centralizada: tantas linhas depois quanto antes
        candidatos = [s for s in range(len(gap) + 1)
                 if s == 0 and gap and re.match(r"^[^a-záéíóúâêôãõç]*[A-ZÀ-Ú]", ls[gap[0]]) and _fim_de_frase(ls[a], ls[gap[0]])
                 or 0 < s < len(gap) and _fim_de_frase(ls[gap[s - 1]], ls[gap[s]])
                 or s == len(gap) and gap and re.search(r"\.\s*$", ls[gap[-1]])]
        # "Materiais: ..." / "Altura: ..." depois de um ponto final continua o mesmo item, não começa outro
        candidatos = [s for s in candidatos if s == len(gap) or not _ROTULO.match(ls[gap[s]])]
        s = min(candidatos, key=lambda s: abs(s - meio)) if candidatos else min(len(gap), meio)
        depois.append(gap[:s])
        antes.append(gap[s:])
    # depois da última âncora: até o ponto final mais perto do meio da célula
    ult, fim = bloco[-1], []
    alvo = len(antes[-1])
    for k in range(ult + 1, min(len(ls), ult + MAX_LINHAS_ITEM)):
        fim.append(k)
        if re.search(r"\.\s*$", ls[k]) and len(fim) >= alvo - 2:
            break
    else:
        fim = fim[:alvo]
    depois.append(fim)
    out, esperado = [], 1
    for n, (a, pre, pos) in enumerate(zip(bloco, antes, depois), 1):
        m = _ANCORA.search(ls[a])
        meio = ls[a][:m.start()]
        mn = _NUM_ITEM.match(meio)
        if mn and int(mn.group(1)) == esperado:
            meio = meio[mn.end():]
        partes = [_limpar_linha(ls[k]) for k in pre if re.search(r"[a-zà-ú]", ls[k])] + [_limpar_linha(meio, True)] + [_limpar_linha(ls[k]) for k in pos]
        desc = re.sub(r"\s+", " ", " ".join(p for p in partes if p)).strip(" -–:.,")
        if len(desc) < 3:
            return []
        out.append((n, desc, m.group(1).upper(), _qtd(m.group(2), m.group(3))))
        esperado = n + 1
    return out
