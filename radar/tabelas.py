"""Tabelas de preço completas dos fornecedores (planilhas com código, produto, marca, estoque e preço).

- importar(): troca a tabela de uma loja do fornecedor pela planilha nova.
- atualizar_cotacoes(): cotações ligadas a um código da tabela passam a seguir o preço da tabela.
- estoques(): estoque somado de todas as lojas, por cotação ligada.
- buscar(): procura nas tabelas produtos parecidos com a descrição de um item de edital.

Cotação ligada: cotacoes.cod_fornecedor = código na tabela e cotacoes.mult_tabela = quantas unidades da tabela
formam uma unidade do catálogo (ex.: tinta vendida por frasco, catálogo em caixa com 12 -> 12; borracha vendida
em pacote com 100, catálogo por unidade -> 0,01). custo_unit = preço da tabela × mult_tabela.
"""
import io
import re

from .normaliza import cabeca, norm

COLUNAS = {
    "cod": ("COD", "CODIGO", "COD.", "CODPROD", "SKU", "REFERENCIA"),
    "produto": ("PRODUTO", "DESCRICAO", "DESCRICAO DO PRODUTO", "NOME", "ITEM"),
    "marca": ("MARCA", "FABRICANTE"),
    "estoque": ("ESTOQUE", "QTD", "QUANTIDADE", "SALDO", "DISPONIVEL"),
    "preco": ("PRECO", "PRECO UNITARIO", "VALOR", "PRECO VENDA", "VALOR UNITARIO"),
}


def _numero(v):
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace("R$", "").strip()
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def ler_planilha(conteudo: bytes):
    """Linhas (cod, produto, marca, estoque, preco) de uma planilha .xlsx. Acha o cabeçalho pelos nomes das colunas."""
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(conteudo), read_only=True, data_only=True)
    ws = wb.worksheets[0]
    pos, out = None, []
    for row in ws.iter_rows(values_only=True):
        if pos is None:
            nomes = [norm(str(c or "")).rstrip(":") for c in row]
            achou = {}
            for campo, aceitos in COLUNAS.items():
                for i, n in enumerate(nomes):
                    if n in aceitos and campo not in achou:
                        achou[campo] = i
            if "cod" in achou and "produto" in achou and "preco" in achou:
                pos = achou
            continue
        cod = row[pos["cod"]] if pos["cod"] < len(row) else None
        prod = row[pos["produto"]] if pos["produto"] < len(row) else None
        if cod in (None, "") or not prod:
            continue
        if isinstance(cod, float) and cod.is_integer():
            cod = int(cod)
        get = lambda k: row[pos[k]] if k in pos and pos[k] < len(row) else None  # noqa: E731
        out.append((str(cod).strip(), " ".join(str(prod).split()), (str(get("marca") or "").strip() or None),
                    _numero(get("estoque")), _numero(get("preco"))))
    wb.close()
    if pos is None:
        raise ValueError("Não achei o cabeçalho da planilha (precisa ter colunas de código, produto e preço).")
    return out


def importar(conn, fornecedor_id, loja, linhas, data):
    """Substitui a tabela de uma loja do fornecedor. Retorna o nº de produtos gravados."""
    loja = (loja or "").strip()
    conn.execute("DELETE FROM tabela_fornecedor WHERE fornecedor_id=%s AND loja=%s", (fornecedor_id, loja))
    vistos = set()
    with conn.cursor() as cur:
        with cur.copy("COPY tabela_fornecedor(fornecedor_id, loja, cod, produto, produto_norm, marca, estoque, preco, data) "
                      "FROM STDIN") as cp:
            for cod, prod, marca, est, preco in linhas:
                if cod in vistos:
                    continue
                vistos.add(cod)
                cp.write_row((fornecedor_id, loja, cod, prod, norm(prod), marca, est, preco, data))
    return len(vistos)


def atualizar_cotacoes(conn, fornecedor_id=None):
    """Cotações ligadas a um código passam a ter o menor preço da tabela (lojas com estoque primeiro). Retorna nº atualizado."""
    filtro, args = ("AND co.fornecedor_id=%s", (fornecedor_id,)) if fornecedor_id else ("", ())
    r = conn.execute(f"""
        WITH t AS (
          SELECT DISTINCT ON (fornecedor_id, cod) fornecedor_id, cod, preco, data, loja
          FROM tabela_fornecedor WHERE preco > 0
          ORDER BY fornecedor_id, cod, (coalesce(estoque,0) > 0) DESC, preco)
        UPDATE cotacoes co SET custo_unit = round(t.preco * co.mult_tabela, 4), data = t.data
        FROM t WHERE t.fornecedor_id = co.fornecedor_id AND t.cod = co.cod_fornecedor
          AND co.mult_tabela IS NOT NULL {filtro}
          AND co.custo_unit IS DISTINCT FROM round(t.preco * co.mult_tabela, 4)""", args)
    return r.rowcount


def estoques(conn):
    """{cotacao_id: (estoque somado em unidades da tabela, mult_tabela)} das cotações ligadas a uma tabela."""
    rows = conn.execute("""
        SELECT co.id, sum(greatest(coalesce(t.estoque, 0), 0)), co.mult_tabela
        FROM cotacoes co JOIN tabela_fornecedor t ON t.fornecedor_id = co.fornecedor_id AND t.cod = co.cod_fornecedor
        WHERE co.cod_fornecedor IS NOT NULL GROUP BY co.id, co.mult_tabela""").fetchall()
    return {r[0]: (float(r[1] or 0), float(r[2]) if r[2] else None) for r in rows}


_PARADAS = {"DE", "DA", "DO", "DAS", "DOS", "PARA", "P/", "COM", "C/", "EM", "E", "TIPO", "COR", "CORES", "MATERIAL",
            "UNIDADE", "UND", "UN", "ITEM", "EMBALAGEM", "PRODUTO", "MODELO", "SEM", "NA", "NO", "AO", "A", "O",
            "PAPEL", "VARIADAS", "DIVERSAS", "SORTIDAS", "QUALIDADE", "OU", "SIMILAR", "REFERENCIA", "MINIMO", "MINIMA"}
# nomes que os fornecedores usam diferente dos editais
_SINONIMOS = {"PINCEL": "MARCADOR", "ESFEROGRAFICA": "CANETA", "HIDROGRAFICA": "HIDROCOR", "CLIPE": "CLIPS",
              "CLIPES": "CLIPS", "COLCHETE": "COLCHETE", "SULFITE": "A-4", "A4": "A-4"}


def _palavras(desc):
    t = norm(desc or "")
    cab = cabeca(t, 8)
    if "MARCA TEXTO" in cab:            # "caneta marca texto" -> "marca texto"
        cab = cab[cab.index("MARCA TEXTO"):]
    if re.search(r"\bSACOS? (PARA |P/ ?|DE )?LIXO", cab):   # fornecedores escrevem "S.LIXO"
        cab = re.sub(r"\bSACOS? (PARA |P/ ?|DE )?LIXO", "LIXO", cab)
    ws = []
    for w in re.split(r"[\s,;:()\-]+", cab):
        w = w.strip(".")
        if w == "PINCEL" and "QUADRO" in t and "ATOMICO" not in t:
            w = "MARCADOR"
        elif w != "PINCEL":
            w = _SINONIMOS.get(w, w)
        if len(w) < 2 or w in _PARADAS or re.fullmatch(r"[\d.,]+", w) or w in ws:
            continue
        ws.append(w)
    return ws[:5]


def buscar(conn, desc, limite=3):
    """Produtos das tabelas que lembram a descrição do edital.
    Pontos: nome do produto (1ª palavra) inteiro = 3, começando o nome = +1, cada outra palavra (4 primeiras letras) = 1.
    Precisa de 4 pontos (o nome + uma característica) ou de 3 características. Ordena por pontos, estoque e preço.
    Estoque vazio (NULL) = fornecedor sem controle de estoque no catálogo: conta como disponível."""
    ws = _palavras(desc)
    if not ws or (len(ws) == 1 and len(ws[0]) < 6):
        return []
    principal, extras = ws[0], ws[1:]
    p_any = r"\m" + re.escape(principal) + r"\M"
    p_ini = r"^" + re.escape(principal) + r"\M"
    # 4 primeiras letras, ou 3 + ponto (abreviações: "ESC." = escolar, "REC." = recarregável)
    pats = [r"\m" + re.escape(e[:4]) if len(e) <= 4 or not e[:4].isalpha()
            else r"\m" + re.escape(e[:3]) + "(" + re.escape(e[3]) + r"|\.)" for e in extras]
    soma = " + ".join(["(produto_norm ~ %s)::int"] * len(pats)) or "0"
    rows = conn.execute(f"""
        WITH c AS (
          SELECT t.*, 3 * (produto_norm ~ %s)::int + (produto_norm ~ %s)::int AS pn, ({soma}) AS pe
          FROM tabela_fornecedor t WHERE t.preco > 0 AND (t.estoque IS NULL OR t.estoque > 0))
        SELECT c.fornecedor_id, coalesce(f.nome, c.fornecedor_id), c.cod, c.produto, c.marca, c.preco,
               sum(c.estoque) OVER (PARTITION BY c.fornecedor_id, c.cod) AS est, c.pn + c.pe AS pontos
        FROM c LEFT JOIN fornecedores f ON f.id = c.fornecedor_id
        WHERE (c.pn >= 3 AND (c.pe >= 1 OR %s)) OR c.pe >= 3
        ORDER BY pontos DESC, c.preco LIMIT 40""", (p_any, p_ini, *pats, not extras)).fetchall()
    out, vistos = [], set()
    for fid, fnome, cod, prod, marca, preco, est, pontos in rows:
        if (fid, cod) in vistos:
            continue
        vistos.add((fid, cod))
        out.append(dict(forn=fnome, cod=cod, produto=prod, marca=marca, preco=float(preco), estoque=float(est) if est is not None else None, pontos=pontos))
        if len(out) >= limite:
            break
    return out


def resumo(conn):
    """{fornecedor_id: [(loja, nº produtos, com estoque, data)]}"""
    out = {}
    for fid, loja, n, ne, d in conn.execute("""SELECT fornecedor_id, loja, count(*), count(*) FILTER (WHERE estoque > 0), max(data)
                                               FROM tabela_fornecedor GROUP BY 1, 2 ORDER BY 1, 2""").fetchall():
        out.setdefault(fid, []).append((loja, n, ne, d))
    return out
