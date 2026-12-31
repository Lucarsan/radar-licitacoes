"""Nomes curtos para as telas: o órgão ("Câmara de Ipu") e o que está sendo comprado, sem o palavrório do objeto."""
import re

from .normaliza import norm

_MINUSCULAS = {"a", "o", "as", "os", "e", "de", "da", "do", "das", "dos", "em", "no", "na", "nos", "nas", "para", "por",
               "com", "ao", "à", "aos", "às", "um", "uma", "ou"}
_SIGLAS = {"SAAS", "CPAAS", "ERP", "TI", "TIC", "TR", "CE", "WEB", "BI", "IA", "ALECE", "SAAE", "SUS", "PNCP", "NFS-E", "ISS", "IPTU",
           "RPPS", "EJA", "DFD", "ETP", "LGPD", "LAI", "RH", "GPS", "PIX", "IOS", "SMS", "API", "PNTP", "ATRICON", "SIAFIC",
           "PCA", "CRM", "GED", "DET", "INSS", "FGTS", "QR", "PDF", "SQL", "VPN", "MEI", "ME", "EPP", "IFCE", "UFC", "UECE"}
_MARCAS = {"whatsapp": "WhatsApp", "android": "Android", "ceará": "Ceará", "nfse": "NFS-e", "nf-e": "NF-e", "e-sic": "e-SIC"}


def _titulo_caso(s):
    """'CAMARA MUNICIPAL DE IPU' -> 'Camara Municipal de Ipu' (siglas ficam)."""
    out = []
    for i, p in enumerate(s.split()):
        b = p.strip("(),.-").upper()
        out.append(p.upper() if b in _SIGLAS else p.lower() if i and p.lower() in _MINUSCULAS else p[:1].upper() + p[1:].lower())
    return " ".join(out)


def orgao(nome, unidade="", municipio="", uf="CE"):
    """Nome curto do órgão, como a gente fala: Prefeitura de X, Câmara de X, Governo do Estado.
    Fora do Ceará leva a sigla: Prefeitura de Picos, PI."""
    if uf and uf != "CE":
        return f"{orgao(nome, unidade, municipio)}, {uf}"
    n, u = norm(nome or ""), norm(unidade or "")
    mun = municipio or ""
    if "ASSEMBLEIA LEGISLATIVA" in n:
        return "Assembleia Legislativa"
    if re.search(r"\bCAMARA (DOS DEPUTADOS|LEGISLATIVA)\b", n):
        return "Câmara dos Deputados" if "DEPUTADOS" in n else "Câmara Legislativa"
    if re.search(r"\bCAMARA\b", n) and mun:
        return f"Câmara de {mun}"
    if re.match(r"(GOVERNO DO )?ESTADO D[AEO]\b", n):
        return "Governo do Estado" if not u or "GOVERNO" in u or u == n else _corta(_titulo_caso(unidade.strip()), 34)
    if mun and re.search(r"\bFUNDO MUNICIPAL\b", n):
        area = re.search(r"FUNDO MUNICIPAL (?:DE |DA |DO |DOS )?(SAUDE|EDUCACAO|ASSISTENCIA SOCIAL)", n)
        nomes = {"SAUDE": "Saúde", "EDUCACAO": "Educação", "ASSISTENCIA SOCIAL": "Assistência Social"}
        return f"{nomes[area[1]]} de {mun}" if area else f"Prefeitura de {mun}"
    if mun and re.match(r"(MUNICIPIO|PREFEITURA)\b", n):
        return f"Prefeitura de {mun}"
    if mun and re.search(r"\bSAAE\b|SERVICO AUTONOMO DE AGUA", n):
        return f"SAAE de {mun}"
    return _corta(_titulo_caso((nome or "").strip()), 34)


def _corta(s, n):
    if len(s) <= n:
        return s
    return s[:n - 1].rsplit(" ", 1)[0].rstrip(" ,;:-–") + "…"


def frase(s):
    """Texto todo em maiúsculas vira frase normal; o que já vem escrito direito fica como está."""
    s = re.sub(r"^\[[^\]]*\]\s*-\s*", "", " ".join((s or "").split()))   # "[Portal de Compras Públicas] - "
    letras = [c for c in s if c.isalpha()]
    if not letras or sum(c.isupper() for c in letras) / len(letras) < 0.5:
        return s
    def palavra(m):
        p = m[0]
        return p if p.upper() in _SIGLAS or any(c.isdigit() for c in p) else _MARCAS.get(p.lower(), p.lower())
    s = re.sub(r"[\w\-]+", palavra, s)
    s = re.sub(r"\bios\b", "iOS", s, flags=re.I)
    return re.sub(r"(^|[.!?]\s+)([a-zà-ú])", lambda m: m[1] + m[2].upper(), s)


_E = r"(?:\s*(?:,|/|e|E|ou|–|-)\s*(?:a |o |as |os )?)"
_PALAVRAS = (r"(?:contrata[çc][ãa]o|presta[çc](?:[ãa]o|[õo]es)|modelo de software como servi[çc]o|fornecimento|aquisi[çc][ãa]o|loca[çc][ãa]o|licenciamento|licen[çc]a|cess[ãa]o|"
             r"disponibiliza[çc][ãa]o|implanta[çc][ãa]o|implementa[çc][ãa]o|execu[çc][ãa]o|realiza[çc][ãa]o|customiza[çc][ãa]o|"
             r"manuten[çc][ãa]o|suporte(?: t[ée]cnico)?|treinamento|fornecedor[ae]s?|arrendamento|hospedagem|instala[çc][ãa]o|configura[çc][ãa]o|gerenciamento|operacionaliza[çc][ãa]o|opera[çc][ãa]o|"
             r"uso|direito de uso|servi[çc]os?|empresas?|pessoa jur[íi]dica|solu[çc][ãa]o|solu[çc][õo]es)")
_ADJ = (r"(?:\s+(?:especializad[ao]s?|t[ée]cnic[ao]s?|profissionais|continuad[ao]s?|cont[íi]nu[ao]s?|comuns?|tempor[áa]ri[ao]|"
        r"integrad[ao]s?|informatizad[ao]s?|tecnol[óo]gic[ao]s?|permanente|mensal|futur[ao]s?|eventua(?:l|is)|sob demanda|e(?=\s+eventua))|\s*,\s*sob demanda)*")
_LIGA = r"(?:\s*,)?(?:\s+(?:de uma?|com|nos|nas|de|do|da|dos|das|para|por|pela|visando|com vistas|compost[ao]s? por|destinad[ao]s?|que|em|no ramo|na|no|ao|à|a|o|as|os))+\s+"
_ABRE = re.compile(r"^(?:o presente \w+ tem (?:por|como) objeto|o objeto da presente \w+ [ée]|objeto\s*:|(?:sistema de )?registro de pre[çc]os?" + _LIGA + r")\s*(?:a |o )?", re.I)
_PREFIXO = re.compile(rf"^(?:a |o )?(?:futuras? e eventua(?:l|is) |eventua(?:l|is) )?{_PALAVRAS}{_ADJ}(?:{_E}{_PALAVRAS}{_ADJ})*{_LIGA}", re.I)
_FIM = re.compile(r"\s*(?:,|;|\.\s|–|\s-\s|\()|\s+(?:para (?:atender|atendimento|suprir|a secretaria|as secretarias|o munic|uso d)|"
                  r"visando|(?:no|em) modelo\b|destinad[ao]s? (?:a|ao|à|às)\b|de interesse|junto (?:a|à|ao)\b|conforme|nas condi|no munic[íi]pio|do munic[íi]pio|"
                  r"da c[âa]mara|d[ea] prefeitura|em atendimento|a fim de|de acordo|bem como|incluindo|mediante|compreendendo|pelo per[íi]odo|"
                  r"com (?:o objetivo|a finalidade|vistas))", re.I)


def titulo(objeto, limite=78):
    """O que está sendo comprado, em poucas palavras, tirado do próprio objeto (sem inventar nada)."""
    s = re.sub(r"\s*\([^)]*\)|\[[^\]]*\]\s*-?\s*", " ", frase(objeto))   # siglas e explicações entre parênteses
    s = " ".join(s.split()).replace(" ,", ",")
    s = _ABRE.sub("", s)
    for _ in range(10):
        novo = _PREFIXO.sub("", s, count=1)
        if novo == s or len(novo) < 12:
            break
        s = novo
    for m in _FIM.finditer(s):
        if m.start() >= (34 if m[0].strip()[:1] in ",;" else 18):
            s = s[:m.start()]
            break
    s = s.strip(" ,;:.-–—")
    return _corta(s[:1].upper() + s[1:], limite) if s else "Sem descrição"


# nome curto de cada módulo do catálogo, para o título das licitações em que o módulo foi reconhecido
def _modulo(nome):
    partes = re.sub(r"\s*\([^)]*\)", "", nome).split(" / ")
    return (" e ".join(partes[:2]) if len(partes[0]) < 6 else partes[0]).strip()


# sozinhos dizem pouco do que o órgão quer: o objeto explica melhor
_VAGOS = {"Acesso remoto", "Aplicativo móvel", "Inteligência artificial", "Hospedagem"}


def compra(objeto, modulos=()):
    """Título da licitação: os sistemas pedidos, quando reconhecidos; senão, o próprio objeto encurtado."""
    nomes = [_modulo(m) for m in modulos]
    if not nomes or nomes[0] in _VAGOS and len(nomes) == 1:
        return titulo(objeto)
    if len(nomes) > 3:
        return f"{nomes[0]}, {nomes[1]} e mais {len(nomes) - 2} sistemas"
    nomes = nomes[:1] + [" ".join(p.lower() if p[1:].islower() else p for p in n.split()) for n in nomes[1:]]
    return nomes[0] if len(nomes) == 1 else ", ".join(nomes[:-1]) + " e " + nomes[-1]


# o PNCP traz a razão social de quem fez o portal; aqui fica o nome que a gente conhece, com o começo do nome em `portais`
_PORTAIS = [(r"ECUSTOMIZE|PORTAL DE COMPRAS PUBLICAS", "Portal de Compras Públicas"), (r"LICITANET", "Licitanet"), (r"\bBNC\b|BOLSA NACIONAL DE COMPRAS", "BNC"),
            (r"BBMNET", "BBMNET"), (r"LICITAR DIGITAL", "Licitar Digital"), (r"LICITACOES-E", "Licitações-e (Banco do Brasil)"), (r"LICITA ?\+ ?BRASIL|LICITA ?MAIS ?BRASIL", "Licita+Brasil"),
            (r"\bBLL\b", "BLL Compras"), (r"\bM2A\b", "M2A"), (r"BR ?CONECTADO", "BR Conectado"), (r"SILGOV", "SilGov"), (r"COMPRAS\.GOV\.BR|COMPRASNET", "Compras.gov.br")]
_PELO_LINK = [("portaldecompraspublicas.com", "Portal de Compras Públicas"), ("licitanet.com", "Licitanet"), ("bnc.org", "BNC"), ("bll.org", "BLL Compras"),
              ("licitamaisbrasil.com", "Licita+Brasil"), ("licitardigital.com", "Licitar Digital"), ("bbmnet", "BBMNET")]


def portal(plataforma, link=""):
    """Nome do portal da disputa: o link diz melhor que a razão social."""
    achou = next((n for d, n in _PELO_LINK if d in (link or "").lower()), None)
    return achou or next((n for r, n in _PORTAIS if re.search(r, norm(plataforma or ""))), plataforma or "")
