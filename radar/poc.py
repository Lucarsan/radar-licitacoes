"""O edital exige prova de conceito? Quando, onde, quanto precisa funcionar e se elimina.

Cada edital dá um nome: prova de conceito, POC, amostra, demonstração do sistema, teste de conformidade. Tudo é a mesma
coisa: o primeiro colocado mostra o sistema funcionando antes de o órgão aceitar a proposta. A demonstração DEPOIS do
contrato (para o aceite) não entra aqui.

Resposta: sim, nao (está escrito que não haverá) ou nao_achei. "Caso o termo exija amostra..." é texto padrão e não conta.
"""
import re

from .normaliza import norm

_SISTEMA = r"(SISTEMAS?|SOFTWARES?|SOLUCAO|FUNCIONALIDADES?|APLICATIVOS?|FERRAMENTA|PLATAFORMA|MODULOS?|REQUISITOS)"
NOME = re.compile(r"PROVAS? ?DE CONCEITO|\bPOC\b|(TESTE|AVALIACAO|EXAME) DE CONFORMIDADE|DEMONSTRACAO (TECNICA|PRATICA)|SESSAO DE DEMONSTRACAO"
                  r"|DEMONSTRACAO( PREVIA)? (D[EOA]S? )" + _SISTEMA + r"|DEMONSTRACAO ITEM A ITEM|(APRESENTACAO|ENTREGA|EXIGID[AO]) D?E? ?AMOSTRAS?|\bAMOSTRAS?\b[^.;]{0,20}" + _SISTEMA + r"|APRESENTACAO D[OE] PROTOTIPO")
_ALVO = r"(PROVA ?DE CONCEITO|\bPOC\b|\bAMOSTRAS?\b|TESTE DE CONFORMIDADE|DEMONSTRACAO (PREVIA|TECNICA|PRATICA|(D[EOA]S? )" + _SISTEMA + r"))"
# "não será exigida, durante a prova de conceito, a implantação completa" não é negar a prova
NAO = re.compile(r"(NAO (SERA|SERAO|HAVERA|HA|SE EXIGIRA|SE FARA)|SEM (A )?(EXIGENCIA|NECESSIDADE|DEMONSTRACAO)|DISPENSAD[AO]S?|DISPENSA-SE)(?:(?!DURANTE|\bNA\b|\bNO\b|PRORROGA|\bDAS? (POC|PROVA|AMOSTRA)|ACEIT|ADMITI|PERMITI)[^.;]){0,80}" + _ALVO
                 + r"|" + _ALVO + r"[^.;]{0,20}(NAO (SERA|SERAO) (EXIGID|NECESSARI)|NAO SE APLICA)|SEM DEMONSTRACAO PREVIA")
_TALVEZ = re.compile(r"EVENTUA(L|IS)|EXIGID[AO] SOMENTE SE|DESDE QUE PREVIST|\bCASO (O|A|HAJA|SEJA|ESTE|PREVIST)|SE HOUVER|QUANDO (EXIGID|HOUVER|PREVIST|FOR O CASO|CASO)|CASO PREVIST|SE EXIGID|PODERA (SER )?(EXIGI|SOLICITA|REQUER)|JUSTIFICATIVA|DEVERA SER AVALIADA")
_OUTRO = re.compile(r"IMPUGNA|INCLUSAO DE|JURISPRUDENCIA|ACORDAO|PROVIMENTO|MULTA|INFRAC|FALSIFICAD|DETERIORAD|DEIXAR DE APRESENTAR|EM DESACORDO COM|\bACEITE\b[^.;]{0,30}DEPENDERA|PATRIMONIAL|CONTABE")
_MANDA = re.compile(r"\bSERA\b|\bSERAO\b|DEVERA|CONVOCAD|CONVOCAR|ELIMINAT|OBRIGATORI|AVALIARA|DESTINA|\bTERA\b|CONSTITUI|LIMITAR-SE-A|CONSISTI")
_LOCAL = re.compile(r"PRESENCIA(L|LMENTE)\b|\bIN LOCO\b|NA SEDE D|NAS (DEPENDENCIAS|INSTALACOES) D")
_LONGE = re.compile(r"\bREMOTA(MENTE)?\b|FORMATO REMOTO|VIDEOCONFERENCIA|\bON-?LINE\b|A DISTANCIA|SESSAO VIRTUAL|FORMA VIRTUAL")
_ONDE = re.compile(r"REALIZAD|REALIZACAO|OCORRE|SESSAO|\bFORMA\b|FORMATO|AMBIENTE PRESENCIAL|LOCAL")
_PRAZO = re.compile(r"(MINIM[OA] DE |ATE |MAXIMO DE |PRAZO DE )(\d{1,2}) ?(?:\([^)]{0,30}\) ?)?(DIAS UTEIS|DIAS?|HORAS)")
_CHAMA = re.compile(r"CONVOCA|AGENDA|NOTIFICA|INICI|PARA (A )?REALIZA|DEVERA REALIZAR|SERA REALIZADA|DISPORA|DEMONSTRACAO D")
_ANTES = re.compile(r"ANTES D[AEO]S? (ACEITACAO|HABILITACAO|ADJUDICACAO|HOMOLOGACAO)|ANTERIORMENTE (A|AO) (SUA )?(ACEITACAO|HABILITACAO)|FASE DE JULGAMENTO")
_DEPOIS = re.compile(r"(APOS|SOMENTE APOS|DEPOIS D)[^.;]{0,90}(HABILITACAO|HABILITAD[AO])")
_PCT = re.compile(r"(\d{2,3})(?:,\d+)? ?%(?: ?\([^)]{0,40}\))?")
_REQ = re.compile(r"REQUISIT|FUNCIONALIDADE|ROTINAS|ITENS|DESCRITIVO|CRITERIOS|TESTES")
_TUDO = re.compile(r"(TOTALIDADE|INTEGRALIDADE) D[OA]S? (REQUISITOS|FUNCIONALIDADES|ITENS|TESTES)|(REQUISITOS|FUNCIONALIDADES)[^.;]{0,60}INTEGRALMENTE (ATENDID|DEMONSTRAD)")
_ESSENCIAL = re.compile(r"(TODOS OS|TOTALIDADE D[OA]S|INTEGRAL D[OA]S) (REQUISITOS|FUNCIONALIDADES|TESTES|ITENS)[^.;]{0,50}(ESSENCIA|CRITIC)")
_ELIMINA = re.compile(r"INABILITAD|ELIMINAT|DESCLASSIFIC|RECUSA(DA)? D?A? ?PROPOSTA|PROPOSTA[^.;]{0,30}RECUSAD|NAO ACEITACAO DA PROPOSTA")
# papel que comenta, compara preço ou lista risco: o que ele cita não é exigência deste edital
NAO_EXIGE = re.compile(r"IMPUGNA|ESCLARECIMENTO|PARECER|(PESQUISA|MAPA|COTACAO)[\W_]*(DE[\W_]*)?(PRECO|RISCO)|MATRIZ[\W_]*(DE[\W_]*)?RISCO")
SEGUE = 8   # a regra costuma continuar nas frases seguintes sem repetir o nome


def _de_que(depois):
    """Do que é o percentual, pelo que vem logo depois dele."""
    if re.search(r"^.{0,45}\bDEMAIS\b|^.{0,45}NAO (ESSENCIA|CRITIC)", depois):
        return "dos demais"
    m = re.search(r"^.{0,110}?(?:(ESSENCIA|CRITIC|OBRIGATORI|ELIMINATORI)|(?:CADA|POR) (?:UM |DOS )*(?:MODULO|LOTE))", depois)
    return "do que o edital lista" if not m else "dos essenciais" if m.group(1) else "de cada módulo"


def _quanto(zona):
    achou, pag, todos = {}, None, {}
    for c in zona:
        n = c["n"]
        if not _REQ.search(n) or re.search(r"DISPONIBILIDADE|UPTIME|\bLANCE|VALOR|PRECO", n):
            continue
        for m in _PCT.finditer(n):
            pct = int(m.group(1))
            if 50 <= pct <= 100 and _REQ.search(n[max(0, m.start() - 60):m.end() + 90]) and not re.search(r"^ ?\(?(WEB|SAAS|ONLINE)", n[m.end():]):
                achou.setdefault(_de_que(n[m.end():]), pct)
                g = re.search(r"^[^%,;]{0,40}?REQUISITOS (\w+ OBRIGATORIOS|OBRIGATORIOS|ESSENCIAIS)", n[m.end():])
                if g:
                    todos.setdefault(g.group(1).lower(), {}).setdefault(pct, c["p"])
                pag = pag or c["p"]
    c = next((c for c in zona if _ESSENCIAL.search(c["n"])), None)
    if c and achou:
        achou["dos essenciais"] = 100
    if not achou:
        c = next((c for c in zona if _TUDO.search(c["n"])), None)
        if not c:
            return None, None, None
        return ("tudo o que é essencial" if re.search(r"ESSENCIA|OBRIGATORI", c["n"]) else "tudo o que o edital lista"), c["p"], None
    ordem = [k for k in ("dos essenciais", "dos demais", "de cada módulo", "do que o edital lista") if k in achou]
    if len(ordem) > 1 and achou.get("do que o edital lista") in (100, *(achou[k] for k in ordem[:-1])):
        ordem.remove("do que o edital lista")
    # o mesmo grupo com dois mínimos
    briga = None
    for nome, dois in todos.items():
        if len(dois) > 1:
            (a, pa), (b, pb) = sorted(dois.items(), reverse=True)[:2]
            nome = nome.replace("obrigatorios", "obrigatórios").replace("tecnicos", "técnicos")
            briga = f"Prova de conceito: a pág. {pa} pede {a}% dos requisitos {nome} e {'a mesma página' if pa == pb else f'a pág. {pb}'} pede {b}%"
    return " e ".join(f"{achou[k]}% {k}" for k in ordem), pag, briga


def ler(cls):
    """cls = cláusulas de exigencias.analisar ({t, n, p, d, ti})."""
    zona, forte, nega, resta, doc = [], [], None, 0, None
    for c in cls:
        n = c["n"]
        if c["d"] != doc:
            doc, resta = c["d"], 0
        if NAO_EXIGE.search(norm(c["d"])) or re.search(r"NAO (SE )?CONSTITU\w+ (UMA )?(PROVA DE CONCEITO|POC\b)", n):
            continue
        if NAO.search(n) and not _TALVEZ.search(n):
            nega = nega or c
            continue
        nome = NOME.search(n)
        if nome and not _TALVEZ.search(n) and not _OUTRO.search(n):
            resta = SEGUE
            zona.append(c)
            if _MANDA.search(n) and len(n) > 40:
                forte.append(c)
        elif not nome and (resta or NOME.search(norm(c["ti"]))) and not _OUTRO.search(n) and not _TALVEZ.search(n):
            resta = max(0, resta - 1)
            zona.append(c)
    if not forte:
        if nega:
            return dict(exige="nao", frase=f"Não exige: está escrito na pág. {nega['p']}", pagina=nega["p"], doc=nega["d"], trecho=nega["t"][:330])
        return dict(exige="nao_achei", frase="Não achei no edital")
    principal = next((c for r in (r"(SERA|SERAO) (\w+ ){0,2}(CONVOCAD|EXIGID)|PRIMEIRO LUGAR", r"OBRIGATORI|ELIMINAT") for c in forte if re.search(r, c["n"])), forte[0])
    r = dict(exige="sim", frase="Exige", pagina=principal["p"], doc=principal["d"], trecho=principal["t"][:330], detalhes=[])

    def por(rotulo, texto, pagina):
        r["detalhes"].append(dict(rotulo=rotulo, texto=texto, pagina=pagina))

    # onde e quando: só nas frases que falam da própria demonstração
    dela = [c for c in zona if (NOME.search(c["n"]) or re.search(r"DEMONSTRA|PROTOTIPO|" + NOME.pattern, norm(c["ti"]) + " " + c["n"])) and not re.match(r"\W*(REQUISITO PROVA|PERMITI)", c["n"])]
    aqui = [c for c in dela if _LOCAL.search(c["n"]) and _ONDE.search(c["n"])]
    longe = [c for c in dela if _LONGE.search(c["n"]) and _ONDE.search(c["n"]) and not re.search(r"ACESSO REMOTO|AREA DE TRABALHO|AGENDAR VIDEO|VIDEOCONFERENCIA INTEGRADA|VEDAD[AO]|NAO SERA (ACEIT|ADMIT)", c["n"])]
    if aqui and longe:
        so_excecao = any(re.search(r"EXCEPCIONA|DESDE QUE|SALVO|COMPROVAD|FORCA MAIOR", c["n"]) for c in longe)
        r["onde"] = "excecao" if so_excecao else "escolha"
        por("Onde", "No local. Pela internet só se o órgão aceitar" if so_excecao else "No local ou pela internet", aqui[0]["p"])
        r["onde_trecho"] = aqui[0]["t"][:330]
    elif aqui:
        r["onde"] = "local"
        por("Onde", "No local", aqui[0]["p"])
        r["onde_trecho"] = aqui[0]["t"][:330]
    elif longe:
        r["onde"] = "internet"
        por("Onde", "Pela internet", longe[0]["p"])
    elif any(re.search(r"(DATA|HORARIO)[^.;]{0,30}\bLOCAL\b|\bLOCAL\b[^.;]{0,30}(DATA|HORARIO|DESIGNAD|DIVULGAD)", c["n"]) and "PLATAFORMA D" not in c["n"] for c in dela):
        c = next(c for c in dela if re.search(r"(DATA|HORARIO)[^.;]{0,30}\bLOCAL\b|\bLOCAL\b[^.;]{0,30}(DATA|HORARIO|DESIGNAD|DIVULGAD)", c["n"]))
        r["onde"] = "a_marcar"
        por("Onde", "Em local que o órgão vai marcar. Não diz se aceita pela internet", c["p"])
    else:
        r["onde"] = "nao_diz"
        por("Onde", "O edital não diz: perguntar ao órgão", None)
    # quando
    antes, depois = next((c for c in dela if _ANTES.search(c["n"])), None), next((c for c in dela if _DEPOIS.search(c["n"])), None)
    prazo = next(((c, m) for c in zona if NOME.search(c["n"]) and _CHAMA.search(c["n"]) for m in [_PRAZO.search(c["n"])] if m and "ANTECEDENCIA" not in c["n"]), None)
    quando, pag = ["Só o primeiro colocado, " + ("antes da habilitação" if antes and "HABILIT" in _ANTES.search(antes["n"]).group(0) else
                   "depois da habilitação" if depois and not antes else "antes de aceitarem a proposta")], (antes or depois or principal)["p"]
    if prazo:
        c, m = prazo
        d = int(m.group(2))
        un = {"DIAS UTEIS": "dias úteis" if d > 1 else "dia útil", "HORAS": "horas"}.get(m.group(3), "dias" if d > 1 else "dia")
        quando.append(f"prazo de {'pelo menos' if m.group(1).startswith('MINIM') else 'até'} {d} {un}")
        pag = c["p"]
    por("Quando", ", ".join(quando), pag)
    quanto, pag, r["contradiz"] = _quanto(zona)
    por("Precisa funcionar", quanto or "O edital não dá um percentual", pag)
    elim = [c for c in zona if _ELIMINA.search(c["n"])]
    elim = next((c for c in elim if c["d"] == principal["d"] and c["p"] >= principal["p"]), elim[0] if elim else None)
    r["elimina"] = bool(elim)
    r["frase"] = "Exige, e elimina quem não passar" if elim else "Exige"
    por("Se não passar", "Elimina" if elim else "O edital não diz", elim and elim["p"])
    return r
