"""Normalização de texto dos editais e leitura de embalagem/quantidade."""
import re
import unicodedata


def norm(s: str) -> str:
    """Maiúsculas, sem acento, espaços simples e medidas coladas ("20 L" -> "20L")."""
    s = unicodedata.normalize("NFD", s or "")
    s = "".join(c for c in s if unicodedata.category(c) != "Mn").upper()
    s = s.replace("º", "").replace("°", "").replace("ª", "")
    s = re.sub(r"(\d+)\s*/\s*(\d+)", r"\1/\2", s)                       # 26 / 6 -> 26/6
    s = re.sub(r"(\d+(?:[.,]\d+)*)\s*X\s*(\d+(?:[.,]\d+)*)", r"\1X\2", s)     # 40 X 60 -> 40X60
    s = re.sub(r"(\d+(?:[.,]\d+)*)\s*(LITROS|LITRO|LTS|LT|L)\b", r"\1L", s)
    s = re.sub(r"(\d+(?:[.,]\d+)*)\s*(MILILITROS|MILILITRO|ML)\b", r"\1ML", s)
    s = re.sub(r"(\d+(?:[.,]\d+)*)\s*(QUILOGRAMAS|QUILOS|KGS|KG)\b", r"\1KG", s)
    s = re.sub(r"(\d+(?:[.,]\d+)*)\s*(GRAMAS|GRAMA|GRS|GR|G)\b", r"\1G", s)
    s = re.sub(r"(\d+(?:[.,]\d+)*)\s*(METROS|METRO|MTS|MT|M)\b", r"\1M", s)
    s = re.sub(r"(\d+)\s*GB\b", r"\1GB", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _tok_re(tok: str):
    tok = norm(tok)
    if tok.endswith("*"):
        body, right = re.escape(tok[:-1].strip()), ""
    else:
        body, right = re.escape(tok), r"(?![A-Z0-9])"
    body = body.replace(r"\ ", r"\s*")
    return re.compile(r"(?<![A-Z0-9])" + body + right)


_cache = {}


def tem(texto_norm: str, tok: str) -> bool:
    r = _cache.get(tok)
    if r is None:
        r = _cache[tok] = _tok_re(tok)
    return bool(r.search(texto_norm))


def _num(s):
    """'5.000' -> 5000, '5000.0' -> 5000, '1,5' -> 1.5, '1.234,5' -> 1234.5"""
    if not s:
        return None
    s = s.strip()
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+", s):
        s = s.replace(".", "")
    try:
        return float(s)
    except ValueError:
        return None


# --------------------------------------------------------------- embalagem
# Devolve a quantidade da unidade-base (UN, ML, G, FOLHA, M) que o edital pede por unidade vendida.
_UN_PATS = [
    r"\b(?:C/|COM|CONTENDO|CX\.?|CAIXA|PCT\.?|PACOTE|EMB\.?|EMBALAGEM|POTE|ESTOJO|BLOCO|KIT|FARDO|CARTELA)\s*(?:COM\s*|C/\s*|DE\s*)?(\d+(?:[.,]\d+)*)\s*(?:UNIDADES|UNIDADE|UNID\.?|UN\b|PECAS|CORES|FOLHAS|FLS|ROLOS|PARES)?",
    r"\b(\d+(?:[.,]\d+)*)\s*(?:UNIDADES|UNIDADE|UNID\.?|UND|UN)\b",
    r"\b(\d+)\s*CORES\b",
]
_FOLHA_PATS = [r"(\d+(?:[.,]\d+)*)\s*(?:FOLHAS|FLS|FL)\b", r"(?:C/|COM)\s*(\d{1,3}(?:\.\d{3})*|\d+)\s*(?:UNIDADES|UN)\b"]


_DILUICAO = re.compile(r"(RENDIMENTO|RENDE|DILUI\w*|DILUICAO)\W+(\S+\W+){0,4}$")


def _volumes(t):
    """Volumes (número, ML|L) do texto, ignorando diluição e rendimento ("1/250 litros", "rende 100 L")."""
    out = []
    for m in re.finditer(r"(\d+(?:[.,]\d+)*)\s?(ML|L)\b", t):
        antes = t[max(0, m.start() - 40):m.start()]
        if antes.endswith("/") or _DILUICAO.search(antes):
            continue
        out.append((m.group(1), m.group(2)))
    return out


def embalagem(texto_norm: str, base_un: str):
    """Quantidade de unidades-base por unidade do edital, ou None se não der para saber."""
    t = texto_norm
    if base_un == "ML":
        m = _volumes(t)
        if m:
            v, u = m[-1]
            v = _num(v)
            return v * 1000 if u == "L" else v
        return None
    if base_un == "G":
        m = re.findall(r"(\d+(?:[.,]\d+)*)(G|KG)\b", t)
        m = [x for x in m if not re.search(re.escape(x[0]) + "G/M", t)]  # ignora gramatura (75G/M2)
        if m:
            v, u = m[-1]
            v = _num(v)
            return v * 1000 if u == "KG" else v
        m = _volumes(t)  # cola em litro: ~1 kg por litro
        if m:
            v, u = m[-1]
            v = _num(v)
            return v * 1000 if u == "L" else v
        return None
    if base_un == "M":
        m = re.findall(r"(\d+(?:[.,]\d+)*)\s*(?:M|MT|MTS|METROS?)\b", t)
        vals = [_num(v) for v in m if _num(v) and _num(v) >= 5]
        return vals[-1] if vals else None
    if base_un == "FOLHA":
        m = re.findall(r"(?:\b(\d+(?:[.,]\d+)*)\s*)?RESMAS?\b", t)   # \b: o "4" de "A4" não é nº de resmas
        if m:
            n = _num(m[-1]) or 1
            return n * 500
        for p in _FOLHA_PATS:
            m = re.findall(p, t)
            if m:
                return _num(m[-1])
        m = re.findall(r"\b1\s*/\s*(\d+)\b", t)          # "guardanapo 1/50"
        if m and _num(m[-1]) >= 10:
            return _num(m[-1])
        vals = [_num(v) for p in _UN_PATS[:2] for v in re.findall(p, t)]   # "pacote 50 unidades", "pct com 50 und"
        vals = [v for v in vals if v and v >= 10]
        return vals[-1] if vals else None
    # UN
    vals = []
    for p in _UN_PATS:
        for v in re.findall(p, t):
            n = _num(v)
            if n and n >= 1:
                vals.append(n)
    if not vals:
        return None
    return vals[-1]


_NUMERACAO = re.compile(r"^\s*(ITEM\s*)?\d+\s*[-–.)]*\s*")


def cabeca(desc_norm: str, palavras=4) -> str:
    """Começo da descrição (onde fica o nome do produto), sem a numeração do item."""
    d = _NUMERACAO.sub("", desc_norm)
    return " ".join(re.split(r"[\s,;:]+", d)[:palavras])
