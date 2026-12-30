"""O que o edital pede junto do atestado de capacidade técnica (ACT): cópia do contrato e nota fiscal.

Quatro níveis, do mais forte para o mais fraco:
- junto:    obrigatório, vai com o atestado ("acompanhado do respectivo contrato")
- duvida:   obrigatório só se o atestado não deixar claro o serviço ("caso não explicite com clareza...")
- pedido:   basta ter guardado ("quando solicitado", "em diligência", "disponibilizará cópia do contrato")
- opcional: pode mandar para reforçar ("poderá, facultativamente, vir acompanhado")
"""
import re

NIVEIS = ("junto", "duvida", "pedido", "opcional")
NIVEL_NOME = {"junto": "obrigatório junto", "duvida": "obrigatório se o atestado não for claro",
              "pedido": "só se pedirem", "opcional": "opcional"}
DOCS = {"contrato": "contrato", "nota": "nota fiscal"}

# o documento, não o ateste da nota ("devidamente atestada pelo gestor")
_ATEST = re.compile(r"(?<!DEVIDAMENTE )\bATESTADOS?\b(?! PEL[OA])|CAPACIDADE TECNIC[AO]")
# "contrato social" e o contrato que está sendo licitado não são prova do atestado
_CONTRATO = re.compile(
    r"\bCONTRATOS?\b(?! (SOCIA(L|IS)|DE TRABALHO|ADMINISTRATIVO|DECORRENTE|A SER))|INSTRUMENTOS? CONTRATUA(L|IS)")
_NOTA = re.compile(r"NOTAS? ?(FISCA(L|IS)|\W?SCAL)|\bNF-?E?S?\b(?! ?-? ?NACIONAL)")
_ACOMP = re.compile(r"(?<!RECEBIMENTO )ACOMPANHAD ?[OA]?S?\b")
# quem vem acompanhado é outra coisa (carteira de trabalho, nota de cobrança, planilha...)
_OUTRO = re.compile(r"CTPS|CARTEIRA DE TRABALHO|RECEBIMENTO PROVISORIO|COBRANCA|BALANCO|PROCURACAO|QUADRO PERMANENTE|VINCULO"
                    r"|RELATORIO|PAGAMENTO|FATURA|(LICITANTE|EMPRESA) APRESENTOU|NAO EXIGE")
# numa frase sobre diligência é normal citar relatório e quadro de pessoal: só estas palavras dizem que o assunto é outro
_OUTRO_FRASE = re.compile(r"CTPS|CARTEIRA DE TRABALHO|RECEBIMENTO PROVISORIO|COBRANCA|LIQUIDACAO|PAGAMENTO|(LICITANTE|EMPRESA) APRESENTOU")
_PODE = re.compile(r"FACULT|PODERA|PODERAO|PODENDO|PODE VIR|OPCIONAL|PREFERENCIALMENTE")
_CLAREZA = re.compile(r"NAO (EXPLICIT|DESCREV|ESPECIFIC|CONTE(NHA|R)|DETALH|FOR(EM)? CLAR|ESTIVER)|(FALTA|AUSENCIA) DE CLAREZA|DUVIDA")
_PEDIDO = re.compile(
    r"(QUANDO|SE|CASO|SEMPRE QUE|DESDE QUE|SER|SEREM|VIR A SER) (FOR(EM)? |SEJA(M)? |VIER A SER )?(SOLICITAD|REQUERID|EXIGID|REQUISITAD|NECESSARI)"
    r"|DILIGENCIA|DISPONIBILIZARA|A CRITERIO D|PODERA(O)? (SER )?(SOLICITA|EXIGI|REQUERE|REQUISITA)|RESERVA-SE|LEGITIMIDADE DOS? ATESTADOS?")


def _frase(t, i, antes=420):
    """Começo da frase de t[i]: o último ponto final ou ponto e vírgula, sem confundir com '6.1.4' ou 'N. 8'."""
    ini = max(0, i - antes)
    cortes = [m.end() for m in re.finditer(r"(?<![\d ][\dN])(?<!\bART)[.;](?=\s)", t[ini:i])]
    return ini + (cortes[-1] if cortes else 0)


def _fim(t, i, depois=220):
    m = re.search(r"(?<![\d ][\dN])[.;](?=\s|$)", t[i:i + depois])
    return i + (m.start() if m else depois)


def _alternativa(seg):
    """'nota fiscal OU contrato': um dos dois basta."""
    c, n = _CONTRATO.search(seg), _NOTA.search(seg)
    if not c or not n:
        return False
    a, b = sorted((c, n), key=lambda m: m.start())
    return bool(re.search(r"\bOU\b|/", seg[a.end():b.start()])) and not re.search(r"\bE/OU\b.*\bE\b", seg[a.end():b.start()])


def ler(t):
    """{"contrato": [nível, trecho, basta um dos dois], "nota": [...]} a partir do texto normalizado. {} = não cita."""
    achados = {}

    def por(doc, nivel, ini, fim, ou=False):
        atual = achados.get(doc)
        if not atual or NIVEIS.index(nivel) < NIVEIS.index(atual[0]):
            achados[doc] = [nivel, t[ini:min(fim, ini + 600)].strip(), ou]

    for m in _ACOMP.finditer(t):
        ini = _frase(t, m.start())
        antes, fim = t[ini:m.start()], _fim(t, m.end())
        if not _ATEST.search(t[ini:fim]) or _OUTRO.search(antes[-160:]):
            continue
        # só o que vem logo depois de "acompanhado de"; "que comprove..." já fala de outra coisa
        seg = re.split(r"\bDEVENDO\b|\bO ATESTADO DEVERA\b|\bREFERENTE A PRESENTE\b", t[m.end():fim])[0][:170]
        # "atestado OU, alternativamente, nota fiscal acompanhada de contrato": troca o atestado, não vai com ele
        nivel = "opcional" if _PODE.search(antes[-70:]) or "ALTERNATIVAMENTE" in antes else "duvida" if _CLAREZA.search(antes) else \
                "pedido" if _PEDIDO.search(t[ini:fim]) else "junto"
        for doc, regra in (("contrato", _CONTRATO), ("nota", _NOTA)):
            if regra.search(seg):
                por(doc, nivel, ini, fim, _alternativa(seg))
    for doc, regra in (("contrato", _CONTRATO), ("nota", _NOTA)):
        for m in regra.finditer(t):
            ini, fim = _frase(t, m.start(), 330), _fim(t, m.end(), 200)
            frase = t[ini:fim]
            # o PDF escaneado às vezes corta a frase no meio, mas "contrato que deu suporte à contratação" é do atestado
            if re.search(r"(DEU|DERAM) SUPORTE A CONTRATACAO", frase) and not _OUTRO_FRASE.search(frase):
                por(doc, "pedido", ini, fim, _alternativa(frase))
            elif _ATEST.search(frase) and re.search(r"COPIAS?|APRESENTA|DISPONIBILIZ|JUNTA|ENCAMINH|COMPROV", frase) and not _OUTRO_FRASE.search(frase):
                if _PEDIDO.search(frase):
                    por(doc, "pedido", ini, fim, _alternativa(frase))
                elif _PODE.search(frase):
                    por(doc, "opcional", ini, fim, _alternativa(frase))
    return achados


def resumo(provas):
    """Lista curta para as telas: [(documento, nível, frase)], do mais forte para o mais fraco."""
    provas = provas or {}
    if len(provas) == 2 and provas["contrato"][0] == provas["nota"][0]:
        nivel, _, ou = provas["contrato"]
        return [("contrato ou nota fiscal" if ou else "contrato e nota fiscal", nivel, NIVEL_NOME[nivel])]
    itens = [(DOCS[d], v[0], NIVEL_NOME[v[0]]) for d, v in provas.items()]
    return sorted(itens, key=lambda i: NIVEIS.index(i[1]))


def obrigatorios(provas):
    """"contrato e nota fiscal", "contrato"... do que tem de ir junto. "" = nada obrigatório."""
    return " e ".join(doc for doc, nivel, _ in resumo(provas) if nivel == "junto")


def juntar(a, b):
    """Une a leitura de dois arquivos da mesma licitação: vale a exigência mais forte."""
    r = dict(a or {})
    for doc, v in (b or {}).items():
        if doc not in r or NIVEIS.index(v[0]) < NIVEIS.index(r[doc][0]):
            r[doc] = v
    return r
