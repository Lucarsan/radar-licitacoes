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
