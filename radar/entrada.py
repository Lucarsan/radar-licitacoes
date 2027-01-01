"""O que impede a LCC de entrar, separado do que só vem depois de ganhar (pedido do Lucas em 01/01/2027).

Antes de ganhar não dá para viajar: disputa no local, visita técnica obrigatória e demonstração no local impedem. Treinamento,
implantação e suporte no local só vêm com o contrato assinado, e aí o dinheiro da viagem aparece: não impedem.
O outro impedimento é o tamanho: equipe que a LCC não tem por enquanto. Nada some da lista: só aparece com o motivo.
"""
import re

from .normaliza import norm
from .poc import NAO_EXIGE

EQUIPE_IMPEDE = 3   # a LCC é o Lucas sozinho: 2 pessoas é "talvez", daqui para cima impede
PERTO_KM = 50       # até aqui dá para ir e voltar no dia

# ------------------------------------------------------------------ equipe que o edital exige
_EXTENSO = dict(UM=1, UMA=1, DOIS=2, DUAS=2, TRES=3, QUATRO=4, CINCO=5, SEIS=6, SETE=7, OITO=8, NOVE=9, DEZ=10, DOZE=12, QUINZE=15, VINTE=20)
_N = r"(?P<n>\d{1,3}|" + "|".join(_EXTENSO) + r") ?(\([A-Z0-9 ]+\) ?)?"
_GENTE = r"(PROFISSIONA(L|IS)|FUNCIONARIOS?|COLABORADOR(ES)?|TECNICOS?|ANALISTAS?|PROGRAMADOR(ES)?|DESENVOLVEDOR(ES)?|CONSULTOR(ES)?|ATENDENTES?|INSTRUTOR(ES)?|OPERADOR(ES)?)\b"
_PEDE = re.compile(r"(DISPONIBILIZ|MANTER|DISPOR|DISPORA|ALOCA|CONTAR COM|CONTINGENTE|REALIZADO POR|EQUIPE[^.;]{0,60}(COMPOSTA|MINIMA|FORMADA|CONSTITUIDA))[^.;]{0,130}?"
                   r"(NO MINIMO|PELO MENOS|AO MENOS|MINIMO DE|COMPOSTA|CONTINGENTE)[^.;0-9]{0,25}?\b" + _N + r"([A-Z]+ ){0,2}?" + _GENTE)
_POSTOS = re.compile(r"\b" + _N + r"(POSTOS DE (SERVICO|TRABALHO)(?! ?[-/] ?MES)|PROFISSIONAIS (ALOCADOS )?SIMULTANE|PROFISSIONAIS ALOCADOS)")
_NAO_EQUIPE = re.compile(r"TREINAMENTO (PARA|DE)|CAPACITAR|CAPACITACAO DE|LICITANTE PODERA|\bMAXIMO|COMISSAO|MENORES|COMPUTADORES|ESTACOES|USUARIOS?\b[^.;]{0,20}SIMULT"
                         r"|ACESSOS|LICENCAS|ATESTADO|COTA|DEFICIENCIA|CONTRATO ANTERIOR|ATUALMENTE|NAO (SERA|HAVERA|EXIG)")
_FUNCAO = re.compile(r"^\W*[\d.,) ]*(O SISTEMA |A SOLUCAO |O MODULO )?(DEVE(RA)? )?(PERMIT|POSSIBILIT|CADASTR|REGISTR|EMITI|GERAR|CONTROLA|EXIBI|CONSULTA)")
_LISTA = re.compile(r"EQUIPE[^.;]{0,80}(COMPOSTA|FORMADA|CONSTITUIDA|MINIMA)[^.;]{0,40}:\W*$|^\W*[\d.]*\W*EQUIPE (TECNICA )?MINIMA\W*$")
_ITEM = re.compile(r"^\W*([A-Z]\)|[IVX]+\W|[\d.]+\)?)?\W*" + _N + r"([A-Z]+ ){0,2}?(" + _GENTE[:-2] + r"|COORDENADOR|GERENTE|ESPECIALISTA|ENGENHEIRO|ARQUITETO|LIDER|SUPERVISOR)")
_MAO = re.compile(r"(COM|EM) (REGIME DE )?DEDICACAO EXCLUSIVA DE MAO")
_MAO_MODELO = re.compile(r"COM E SEM|QUANDO|ESPECIALMENTE|\bCASO\b|TIPIC|FISCA(L|IS)|N?OS CONTRATOS|CONTRATOS (DE|PARA|COM)|SOMENTE SE|MODELO|SE APLIC|SERA PREVISTA|NAO (SE|E|HA|HAVERA|CONFIG|CARACT)|SEM QUE|EXEMPLO|HIPOTESE|UTILIZADA PARA"
                         r"|EM SE TRATANDO|PLANILHA DE CUSTOS|MAO DE OBRA ?\?|INSTRUCAO NORMATIVA")
_SEM_MAO = re.compile(r"(SEM|NAO (HA|HAVERA|ENVOLVE|CONFIGURA|CARACTERIZA)[^.;]{0,40}) (REGIME DE )?DEDICACAO EXCLUSIVA")


def _num(m):
    x = m.group("n")
    return int(x) if x.isdigit() else _EXTENSO[x]


def ler_equipe(cls):
    """{n, dedicada, pagina, doc, trecho} da maior equipe que o edital obriga, ou None. n None = mão de obra dedicada sem número."""
    melhor, mao, sem_mao = None, None, False

    def por(n, c, trecho=None):
        nonlocal melhor
        if 2 <= n <= 400 and (melhor is None or n > melhor["n"]):
            melhor = dict(n=n, pagina=c["p"], doc=c["d"], trecho=re.sub(r"\s+", " ", trecho or c["t"]).strip()[:330])

    for i, c in enumerate(cls):
        n = c["n"]
        if NAO_EXIGE.search(norm(c["d"])) or "RESPOSTA" in norm(c["d"]) or len(n) > 1500:
            continue
        sem_mao = sem_mao or bool(_SEM_MAO.search(n))
        if not mao and _MAO.search(n) and not _MAO_MODELO.search(n) and not _SEM_MAO.search(n):
            mao = c
        if _FUNCAO.search(n):
            continue
        for regra in (_PEDE, _POSTOS):
            m = regra.search(n)
            if m and not _NAO_EQUIPE.search(n[max(0, m.start() - 60):m.end() + 40]):
                por(_num(m), c)
        if _LISTA.search(n):   # "equipe mínima composta de:" e cada função numa linha
            itens = []
            for x in cls[i + 1:i + 30]:
                if x["d"] != c["d"] or x["p"] > c["p"] + 2:
                    break
                m = _ITEM.search(x["n"])
                if m:
                    itens.append(_num(m))
            if itens and sum(itens) <= 60:
                por(sum(itens), c)
    if mao and not sem_mao:
        melhor = melhor or dict(n=None, pagina=mao["p"], doc=mao["d"], trecho=re.sub(r"\s+", " ", mao["t"]).strip()[:330])
        melhor["dedicada"] = True
    return melhor


# ------------------------------------------------------------------ antes de ganhar x depois do contrato
_DEPOIS = dict(implantacao="implantação", treinamento="treinamento", geral="todo o serviço", fixo="alguém fixo no local",
               escritorio="escritório na região", suporte="suporte", reuniao="reuniões", preposto="representante no local")
_PARA_ENTRAR = re.compile(r"ADMITID|HABILITA|PARTICIPA|LICITANTE|PROPOSTAS? DE EMPRESAS")
_POC_LA = re.compile(r"PROVAS? ?DE CONCEITO|\bPOC\b|DEMONSTRA|CONFORMIDADE")
_POC_OUTRO = re.compile(r"ACOMPANHA|ALEGA|QUESTIONAMENT|IMPUGNA|RISCO|FACULTAD|REPRESENTANTES OFICIAIS")
_PREFERE = re.compile(r"PREFERENCIALMENTE|PODERA SER (REALIZADA|FEITA) (DE FORMA )?PRESENCIA|\bOU (EM |POR |DE FORMA )?(AMBIENTE |MEIO )?VIRTUAL")
_DOS_OUTROS = re.compile(r"(FACULTAD|ASSEGURAD|DIREITO)[^.;]{0,90}ACOMPANHA\w*[^.;]{0,20}PRESENCIAL")
_SEM_PREPOSTO = re.compile(r"\bNAO (NECESSIT|PRECIS|SERA|E |HAVERA|HA )|DISPENSAD|DISPENSA-SE")


def _e(xs):
    return ", ".join(xs[:-1]) + " e " + xs[-1] if len(xs) > 1 else "".join(xs)


def avaliar(presenca, prova=None, equipe=None, modalidade="", km=None):
    """{impede, talvez: [{tipo, curto, frase, pagina, trecho, doc}], depois: [nomes], depois_talvez: [nomes]}"""
    impede, talvez, depois, se_chamarem = [], [], [], []
    mod, perto = norm(modalidade or ""), km is not None and km <= PERTO_KM
    ms = {m["momento"]: m for m in (presenca or {}).get("momentos", [])}

    def por(lista, tipo, curto, frase, x=None):
        x = x or {}
        lista.append(dict(tipo=tipo, curto=curto, frase=frase, pagina=x.get("pagina"), trecho=x.get("trecho"), doc=x.get("doc")))

    def presencial(tipo, curto, frase, x=None):
        if perto:
            por(talvez, tipo, curto + (f", a {km} km" if km else ", em Fortaleza"), frase + (f". Fica a {km} km, dá para ir" if km else ". É em Fortaleza, dá para ir"), x)
        else:
            por(impede, tipo, curto, frase, x)

    m = ms.get("sessao")
    # no pregão eletrônico, "pregão presencial" no texto é de outro processo citado ou de função do sistema
    if "PRESENCIAL" in mod or m and m["nivel"] == "obriga" and "ELETRON" not in mod:
        presencial("disputa", "disputa no local", "A disputa é no local, com alguém nosso na sala", m)
    m = ms.get("visita")
    if m and m["nivel"] == "obriga":
        presencial("visita", "visita técnica obrigatória", "Visita técnica obrigatória antes da proposta", m)
    elif m and m["nivel"] == "depende":
        por(talvez, "visita", "visita técnica", "Fala em visita técnica antes da proposta e não diz se é obrigatória", m)
    m = ms.get("poc")
    if prova and prova.get("exige") == "sim":
        onde = prova.get("onde")
        x = next((d for d in prova.get("detalhes") or [] if d["rotulo"] == "Onde" and d.get("pagina")), None)
        x = dict(pagina=x["pagina"] if x else prova.get("pagina"), trecho=prova.get("onde_trecho") or prova.get("trecho"), doc=prova.get("doc"))
        if onde in ("a_marcar", "nao_diz", None) and m and m["nivel"] == "obriga" and _POC_LA.search(norm(m["trecho"])) and not _POC_OUTRO.search(norm(m["trecho"])):
            onde, x = "local", m   # a frase do local estava longe da que convoca
        if onde == "local" and _PREFERE.search(norm(x["trecho"] or "")):
            onde = "excecao"
        elif onde == "local" and _DOS_OUTROS.search(norm(x["trecho"] or "")):
            onde = "nao_diz"   # quem assiste vai lá; de quem demonstra, não fala
        if onde == "local":
            presencial("poc", "demonstração no local", "O primeiro colocado demonstra o sistema no local, antes de assinar", x)
        elif onde == "excecao":
            por(talvez, "poc", "demonstração no local, internet se aceitarem", "A demonstração é no local, e pela internet só se o órgão aceitar", x)
        elif onde in ("a_marcar", "nao_diz", None):
            por(talvez, "poc", "demonstração, não diz onde", "Pede demonstração do sistema antes de assinar e não diz se pode ser pela internet", x)
    elif m and m["nivel"] == "obriga" and (prova or {}).get("exige") != "nao":
        por(talvez, "poc", "demonstração", "Fala em demonstração no local: conferir no edital", m)
    m = ms.get("escritorio")
    if m and m["nivel"] == "obriga" and _PARA_ENTRAR.search(norm(m["trecho"])) and "CONTRATADA" not in norm(m["trecho"]):
        por(impede, "base", "só empresa da região", "Só aceita empresa com base na região", m)
        ms.pop("escritorio")
    if equipe and equipe.get("dedicada") and not equipe.get("n") and _MAO_MODELO.search(norm(equipe.get("trecho") or "")):
        equipe = None   # leitura guardada antes de a regra saber que isto é texto de modelo
    if equipe:
        n = equipe.get("n")
        if equipe.get("dedicada"):
            por(impede, "equipe", f"equipe dedicada de {n}" if n else "equipe dedicada", f"Pede equipe só para este contrato{f', de {n} pessoas' if n else ''}", equipe)
        elif n:
            por(impede if n >= EQUIPE_IMPEDE else talvez, "equipe", f"equipe de {n} pessoas", f"Pede equipe de {n} pessoas no mínimo", equipe)
    for k, nome in _DEPOIS.items():
        m = ms.get(k)
        if not m or k == "preposto" and _SEM_PREPOSTO.search(norm(m.get("trecho") or "")):
            continue
        (depois if m["nivel"] == "obriga" else se_chamarem).append(nome)
    if len(depois) + len(se_chamarem) > 1 and "representante no local" in se_chamarem:
        se_chamarem.remove("representante no local")
    return dict(impede=impede, talvez=talvez, depois=depois, depois_talvez=se_chamarem)


def frase(a):
    """Uma frase para "Precisa ir até lá?", dizendo quando."""
    idas = ("disputa", "visita", "poc", "base")
    antes, duvida = [x["curto"] for x in a["impede"] if x["tipo"] in idas], [x["curto"] for x in a["talvez"] if x["tipo"] in idas]
    partes = []
    if antes:
        partes.append("Sim, antes de ganhar: " + _e(antes))
    if duvida:
        partes.append(("Talvez também: " if antes else "Talvez, antes de ganhar: ") + _e(duvida))
    if a["depois"]:
        partes.append(("Depois do contrato: " if partes else "Só se ganhar: ") + _e(a["depois"]))
    if a["depois_talvez"]:
        partes.append(("Se chamarem, depois do contrato: " if not a["depois"] else "Se chamarem: ") + _e(a["depois_talvez"]))
    return ". ".join(partes)


SIM = dict(nao="Não impede", depende="Talvez", sim="Impede", sem="Sem resposta", ler="Ainda não lido")


def coluna(a, resposta, lida=True, calado=False):
    """(grau, resposta, detalhe curto) da lista. Ordem: nao < depende < sim; sem leitura fica no fim."""
    if a["impede"]:
        cs = [x["curto"] for x in a["impede"]]
        return "sim", SIM["sim"], _e(cs) if len(cs) < 3 else f"{cs[0]}, {cs[1]} e mais {len(cs) - 2}"
    if not lida:
        return "sem", SIM["sem"], "abrir o edital"
    if a["talvez"]:
        return "depende", SIM["depende"], _e([x["curto"] for x in a["talvez"]][:2])
    if resposta == "nao_achei":
        return "sem", SIM["sem"], "só tem o aviso"
    if a["depois"]:
        return "nao", SIM["nao"], "ir lá só se ganhar"
    if a["depois_talvez"]:
        return "nao", SIM["nao"], "ir lá só se ganhar e chamarem"
    if calado:
        return "nao", SIM["nao"], "não fala em presença"
    return "nao", SIM["nao"], "tudo remoto"
