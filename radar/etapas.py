"""As nove etapas de cada licitação, do rastrear ao receber, e quem precisa agir em cada uma.

A etapa é calculada dos fatos que o radar já tem (edital lido, módulos prontos, prazo, resultado no PNCP, contrato, notas);
ninguém arrasta cartão. O que o radar não tem como saber sozinho vira um botão só na tela: mandei a proposta, assinei,
entreguei, emiti a nota, recebi.

- `avaliar` é a regra (não usa o banco): devolve etapa, se depende de você e o próximo passo.
- `avancar` lê o resultado oficial e marca ganhou ou perdeu sozinho (o coletor chama).
- `registrar` anota em etapas_log quando cada licitação mudou de etapa, para mostrar há quanto tempo está parada.
- Valores, contratos e notas ficam só no banco: este repositório é público.
"""
import calendar
import re
from datetime import date, timedelta

from . import db, habilitacao, modulos, papelada, respostas, rotulos, valor_edital
from .fmt import brl, dt

try:   # leitura do edital exigência por exigência
    from . import exigencias
except ImportError:
    exigencias = None

MIGRACOES = [
    "ALTER TABLE contratos ADD COLUMN IF NOT EXISTS compra_id text REFERENCES compras(id) ON DELETE SET NULL",
    # mensal = uma nota por mês; unica = uma nota só, na entrega
    "ALTER TABLE contratos ADD COLUMN IF NOT EXISTS cobranca text NOT NULL DEFAULT 'mensal'",
    "ALTER TABLE contratos ADD COLUMN IF NOT EXISTS valor_nota numeric",
    "ALTER TABLE contratos ADD COLUMN IF NOT EXISTS dias_pagamento int NOT NULL DEFAULT 30",
    "ALTER TABLE contratos ADD COLUMN IF NOT EXISTS entregue_em date",
    "CREATE UNIQUE INDEX IF NOT EXISTS contratos_compra ON contratos(compra_id) WHERE compra_id IS NOT NULL",
    """CREATE TABLE IF NOT EXISTS notas_fiscais (
         id serial PRIMARY KEY, contrato_id int NOT NULL REFERENCES contratos(id) ON DELETE RESTRICT,
         periodo date NOT NULL, numero text, valor numeric NOT NULL, emitida_em date NOT NULL, vence_em date NOT NULL,
         recebida_em date, criado timestamptz NOT NULL DEFAULT now(), UNIQUE (contrato_id, periodo))""",
    """CREATE TABLE IF NOT EXISTS etapas_log (
         id serial PRIMARY KEY, compra_id text NOT NULL REFERENCES compras(id) ON DELETE CASCADE,
         etapa text NOT NULL, motivo text, quando timestamp NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS etapas_log_compra ON etapas_log(compra_id, id)",
]

ETAPAS = [("rastrear", "Rastrear"), ("filtrar", "Filtrar"), ("identificar", "Identificar"), ("apontar", "Ver o que falta"),
          ("construir", "Construir"), ("participar", "Participar"), ("entregar", "Entregar"), ("nota", "Emitir nota"),
          ("receber", "Receber")]
ORDEM = [k for k, _ in ETAPAS]
FIM = [("concluida", "Recebidas"), ("fora", "Fora")]
NOME = dict(ETAPAS + FIM)
_NA_DISPUTA = ("proposta", "sessao", "habilitacao")
_GANHOU = ("homologada", "empenho", "entregue", "pago")
ESPERA_RESULTADO = 30   # dias sem resultado no PNCP até pedir para conferir no portal da disputa
ESPERA_CONTRATO = 15    # dias depois de ganhar até pedir para cobrar o contrato


def soma_meses(d, n):
    m = d.month - 1 + n
    ano, mes = d.year + m // 12, m % 12 + 1
    return date(ano, mes, min(d.day, calendar.monthrange(ano, mes)[1]))


def periodos(contrato, hoje):
    """[(início do período, dia em que a nota já pode sair)] do contrato entregue, até o próximo ainda não vencido."""
    ini = contrato["entregue_em"]
    if not ini:
        return []
    if contrato["cobranca"] == "unica":
        return [(ini, ini)]
    out = []
    for k in range(600):
        p = soma_meses(ini, k)
        # o último pedaço do contrato, com menos de meio mês, não vira nota sozinho
        if contrato["fim"] and k and p + timedelta(days=15) > contrato["fim"]:
            break
        sai = soma_meses(ini, k + 1)
        out.append((p, sai))
        if sai > hoje:
            break
    return out


def cobranca(contrato, notas, hoje):
    """dict(emitir=[(período, desde quando)], abertas=[notas não recebidas], atrasadas=[...], proxima=dia, acabou)."""
    com_nota = {n["periodo"] for n in notas}
    faltam = [(p, sai) for p, sai in periodos(contrato, hoje) if p not in com_nota]
    abertas = sorted((n for n in notas if not n["recebida_em"]), key=lambda n: n["vence_em"])
    proxima = next((sai for _, sai in faltam if sai > hoje), None)
    emitir = [x for x in faltam if x[1] <= hoje]
    return dict(emitir=emitir, abertas=abertas, atrasadas=[n for n in abertas if n["vence_em"] < hoje], proxima=proxima,
                acabou=bool(contrato["entregue_em"]) and not emitir and not abertas and not proxima)


def faltas(ex):
    """(o que falta construir no sistema, o que se resolve fora dele) da leitura do edital.

    Pessoa no local, equipamento ou diploma não se constrói: pesa na decisão e no preço, mas não segura em "construir"."""
    itens = [i for i in (ex or {}).get("exigencias", []) if i["situacao"] == "falta"]
    sistema = [i for i in itens if i.get("modulo") or i.get("tipo") == "Arquivos do Tribunal de Contas"]
    return sistema, [i for i in itens if i not in sistema]


def _lista(nomes):
    nomes = list(nomes)
    return nomes[0] if len(nomes) == 1 else ", ".join(nomes[:-1]) + " e " + nomes[-1] if nomes else ""


def avaliar(x, agora):
    """(etapa, depende de você?, próximo passo) de uma licitação selecionada ou acompanhada.

    x: fase (None = só selecionada), encerramento, situacao, descartada, lcc (habilitacao.situacao), modulos, faltam,
    ex (exigencias.resumo da licitação, ou None), contrato (ou None), cob (cobranca() do contrato, ou None), dias (nesta etapa)."""
    fase, fim, hoje = x["fase"], x["encerramento"], agora.date()
    passou = bool(fim and fim <= agora)
    if fase == "perdida":
        return "fora", False, "Perdida. " + (x.get("motivo") or "Veja no Raio-X quem ganhou e por quanto.")
    if fase == "desistiu":
        return "fora", False, x.get("motivo") or "Você desistiu desta."
    if fase == "pago" and not x["contrato"]:
        return "concluida", False, "Entregue e recebida."
    if x["contrato"]:
        c, cob = x["contrato"], x["cob"]
        if not c["entregue_em"]:
            return "entregar", True, f"Implantar o sistema e treinar o órgão. O contrato começa em {c['inicio']:%d/%m/%Y}."
        if cob["emitir"]:
            n = len(cob["emitir"])
            return "nota", True, "Emitir a nota do serviço entregue." if n == 1 else f"Emitir {n} notas de meses já prestados."
        if cob["atrasadas"]:
            a = cob["atrasadas"][0]
            return "receber", True, f"Cobrar o órgão: {brl(a['valor'])} venceu em {a['vence_em']:%d/%m/%Y}."
        if cob["abertas"]:
            a = cob["abertas"][0]
            return "receber", False, f"Esperar o pagamento de {brl(a['valor'])} até {a['vence_em']:%d/%m/%Y}."
        if cob["acabou"]:
            return "concluida", False, "Contrato entregue e todo recebido."
        return "receber", False, f"Em dia. A próxima nota sai em {cob['proxima']:%d/%m/%Y}."
    if fase in _GANHOU:
        cobrar = x.get("dias", 0) > ESPERA_CONTRATO
        return "entregar", cobrar, ("Cobrar do órgão o contrato ou o empenho, que ainda não chegou." if cobrar
                                    else "Você ganhou. Quando o contrato ou o empenho chegar, registre aqui.")
    if (x["situacao"] or "") in ("Revogada", "Anulada"):
        return "fora", False, f"O órgão marcou como {x['situacao'].lower()}."
    if x["situacao"] == db.SUSPENSA:   # fica na etapa em que estava, sem prazo e sem nada para você fazer
        etapa, _, passo = avaliar(dict(x, situacao=None, encerramento=None), agora)
        return (etapa, False, passo) if etapa == "fora" else (etapa, False, "O órgão suspendeu a licitação e ainda não deu data nova. Espere.")
    if fase in _NA_DISPUTA:
        if not passou:
            return "participar", False, f"Proposta enviada. O envio fecha em {dt(fim)}." if fim else "Proposta enviada."
        if (agora - fim).days >= ESPERA_RESULTADO:
            return "participar", True, "O resultado não saiu no PNCP. Confira no portal da disputa e marque aqui."
        return "participar", True, "Acompanhar os lances e o chat. O resultado o radar busca sozinho no PNCP."
    if x.get("descartada"):
        return "fora", False, "Você descartou."
    if passou:
        if fase is None:
            return "fora", False, "O prazo acabou sem você decidir disputar."
        return "participar", True, "O prazo acabou. Você mandou a proposta?"
    ate = f" até {dt(fim)}" if fim else ""
    grupo = x["lcc"]["grupo"]
    if grupo == "lendo":
        return "identificar", False, "O robô vai ler o edital na próxima rodada."
    if fase is None:
        ex = x.get("ex")
        if ex is None and grupo != "sem_leitura":
            if x.get("antes") == "identificar" and x.get("dias", 0) >= 1:
                return "identificar", True, "O robô não conseguiu ler o edital em um dia. Abra e confira o que ele pede."
            return "identificar", False, "O robô está lendo o edital. Quando terminar, você decide aqui com tudo na tela."
        if ex and not ex["lida"] or grupo == "sem_leitura" and not ex:
            return "identificar", True, "O robô não conseguiu ler o edital. Abra e confira o que ele pede."
        if not x["modulos"]:
            return "apontar", True, "O radar não reconheceu nenhum sistema nosso no texto. Confira o edital e decida."
        return "apontar", True, f"Decidir se vai disputar{ate}."
    n_falta = len(faltas(x.get("ex"))[0])
    if n_falta and not x["faltam"]:
        return "construir", True, ("Falta construir 1 exigência do edital" if n_falta == 1
                                   else f"Falta construir {n_falta} exigências do edital") + f". A proposta vai{ate}." * bool(ate)
    if x["faltam"]:
        return "construir", True, f"Falta construir: {_lista(x['faltam'])}." + f" A proposta vai{ate}." * bool(ate)
    juntar = x["lcc"]["juntar"]
    if juntar:
        return "participar", True, f"Juntar {_lista(juntar)} e mandar a proposta{ate}."
    if juntar is None:
        return "participar", True, f"Conferir no edital os documentos pedidos e mandar a proposta{ate}."
    return "participar", True, f"Mandar a proposta{ate}."


# ------------------------------------------------------------------ banco
_CONTRATO = ["id", "compra_id", "cliente", "tipo", "valor_mensal", "inicio", "fim", "cobranca", "valor_nota", "dias_pagamento",
             "entregue_em"]
_NOTA = ["id", "contrato_id", "periodo", "numero", "valor", "emitida_em", "vence_em", "recebida_em"]


def contrato_de(conn, cid):
    r = conn.execute(f"SELECT {', '.join(_CONTRATO)} FROM contratos WHERE compra_id=%s", (cid,)).fetchone()
    return dict(zip(_CONTRATO, r)) if r else None


def _contratos(conn):
    return {r[1]: dict(zip(_CONTRATO, r)) for r in conn.execute(
        f"SELECT {', '.join(_CONTRATO)} FROM contratos WHERE compra_id IS NOT NULL").fetchall()}


def _notas(conn):
    out = {}
    for r in conn.execute(f"SELECT {', '.join(_NOTA)} FROM notas_fiscais ORDER BY periodo").fetchall():
        out.setdefault(r[1], []).append(dict(zip(_NOTA, r)))
    return out


def ler(conn, agora=None):
    """Todas as licitações que você selecionou ou acompanha, cada uma com etapa, passo, voce (depende de você) e dias."""
    agora = agora or db.agora()
    cols = ["id", "fase", "encerramento", "situacao", "descartada", "objeto", "orgao", "unidade", "municipio", "uf",
            "modalidade", "valor", "itens", "modulos_manual"]
    rows = conn.execute("""
        SELECT c.id, a.fase, c.encerramento, c.situacao, c.descartada, c.objeto, c.orgao, c.unidade, c.municipio, c.uf,
               c.modalidade, coalesce(nullif(c.valor_estimado, 0), (SELECT nullif(sum(coalesce(nullif(x.valor_total, 0),
                 x.quantidade * x.valor_unit_est)), 0) FROM compra_itens x WHERE x.compra_id = c.id)),
               (SELECT left(string_agg(ci.descricao, ' | ' ORDER BY ci.numero), 4000) FROM compra_itens ci
                WHERE ci.compra_id = c.id), m.modulos, c.valor_edital, c.valor_edital_tipo
        FROM compras c LEFT JOIN acompanhamento a ON a.compra_id = c.id LEFT JOIN sis_compra_modulos m ON m.compra_id = c.id
        WHERE (a.compra_id IS NOT NULL AND c.eh_sistema IS NOT FALSE)
           OR (c.selecionada AND NOT c.descartada AND c.duplicata_de IS NULL)""").fetchall()
    lista = []
    for r in rows:
        x = dict(zip(cols, r))
        x["suspensa"] = x["situacao"] == db.SUSPENSA
        if x["suspensa"]:   # o prazo do PNCP é o antigo: nem calendário, nem aviso, nem cobrança podem usar
            x["encerramento"] = None
        x["valor"] = valor_edital.melhor(x["valor"], r[-2], r[-1])
        lista.append(x)
    habilitacao.marcar(conn, lista)
    ex = exigencias.resumo(conn, [x["id"] for x in lista]) if exigencias and lista else {}
    emails = respostas.ler(conn, [x["id"] for x in lista], {x["id"]: x["encerramento"] for x in lista}, agora) if lista else {}
    papeis = papelada.dados(conn) if lista else {}
    est, cts, notas = modulos.estados(conn), _contratos(conn), _notas(conn)
    ult = {r[0]: r[1:] for r in conn.execute(
        "SELECT DISTINCT ON (compra_id) compra_id, etapa, quando, motivo FROM etapas_log ORDER BY compra_id, id DESC").fetchall()}
    for x in lista:
        pedidos = x.pop("modulos_manual") or modulos.modulos_pedidos(x["objeto"], x.pop("itens", ""))
        _, faltam = modulos.situacao(pedidos, est)
        x["faltam"] = [m for m in faltam if m not in modulos.SERVICO]
        x["montar"] = [m for m in faltam if m in modulos.SERVICO]
        x["modulos"] = [m for m in pedidos if m != modulos.FORA]
        x["titulo"] = rotulos.compra(x["objeto"], x["modulos"])
        x["quem"] = rotulos.orgao(x["orgao"], x["unidade"], x["municipio"], x["uf"])
        x["ex"] = ex.get(x["id"])
        x["papeis"] = papelada.montar(x["ex"]["papelada"], x["exige"], papeis, x["encerramento"], agora) if x["ex"] and x["ex"].get("papelada") else []
        x["sancoes"] = papelada.frase_consultas(x["papeis"])
        # certidão vencida, alvará...: o que habilitacao.situacao não olha
        x["docs_faltam"] = (x["lcc"]["juntar"] or []) + [p["nome"] for p in x["papeis"] if p["situacao"] == "falta" and p.get("chave")]
        x["a_construir"], x["por_fora"] = faltas(x["ex"])
        x["contrato"] = cts.get(x["id"])
        x["notas"] = notas.get(x["contrato"]["id"], []) if x["contrato"] else []
        x["cob"] = cobranca(x["contrato"], x["notas"], agora.date()) if x["contrato"] else None
        antes, desde, x["motivo"] = ult.get(x["id"], (None, agora, None))
        x["dias"] = (agora - desde).days
        x["antes"] = antes
        x["etapa"], x["voce"], x["passo"] = avaliar(x, agora)
        x["emails"] = emails.get(x["id"], [])
        if x["etapa"] in ("identificar", "apontar", "construir", "participar"):
            x["passo"], x["voce"] = respostas.no_passo(x["emails"], x["passo"], x["voce"])
        if x["etapa"] != antes:
            x["dias"] = 0
    # primeiro o que depende de você; dentro disso, o prazo de proposta mais perto e o que está parado há mais tempo
    lista.sort(key=lambda x: (not x["voce"], x["encerramento"] if x["encerramento"] and x["encerramento"] > agora else agora
                              + timedelta(days=3650), -x["dias"]))
    return lista


def registrar(conn, lista, agora=None):
    """Anota as que mudaram de etapa desde a última olhada. Devolve quantas."""
    novas = [x for x in lista if x["etapa"] != x["antes"]]
    for x in novas:
        conn.execute("INSERT INTO etapas_log(compra_id, etapa, motivo, quando) VALUES (%s,%s,%s,%s)",
                     (x["id"], x["etapa"], x["motivo"] if x["etapa"] == "fora" else None, agora or db.agora()))
        x["antes"] = x["etapa"]
    return len(novas)


def anotar(conn, cid, etapa, motivo=None):
    conn.execute("INSERT INTO etapas_log(compra_id, etapa, motivo, quando) VALUES (%s,%s,%s,%s)", (cid, etapa, motivo, db.agora()))


def decidir(cnpj, itens, resultados):
    """'ganhou', 'perdeu' ou None (ainda não dá para saber).

    itens: {número: situação no PNCP}. resultados: [(item, cnpj, situação)]; item 0 = contrato do processo inteiro."""
    so = lambda s: re.sub(r"\D", "", s or "")  # noqa: E731
    vale = [(n, so(c)) for n, c, s in resultados if not (s or "").lower().startswith("cancel")]
    if so(cnpj) and any(c == so(cnpj) for _, c in vale):
        return "ganhou"
    if not vale:
        return None
    com = {n for n, _ in vale}
    pendente = [n for n, s in itens.items() if n not in com and (s or "Em andamento") == "Em andamento"]
    return "perdeu" if 0 in com or not pendente else None


def avancar(conn, cfg):
    """Marca sozinho quem ganhou e quem perdeu, pelo resultado oficial. Devolve [(id, 'ganhou'|'perdeu', texto)]."""
    cnpj = (cfg.get("empresa") or {}).get("cnpj")
    if not re.sub(r"\D", "", cnpj or ""):
        return []
    out = []
    for cid, fase in conn.execute("""
            SELECT a.compra_id, a.fase FROM acompanhamento a JOIN compras c ON c.id = a.compra_id
            WHERE a.fase IN ('interesse', 'proposta', 'sessao', 'habilitacao') AND c.encerramento <= %s
              AND c.eh_sistema IS NOT FALSE""", (db.agora(),)).fetchall():
        itens = dict(conn.execute("SELECT numero, situacao FROM compra_itens WHERE compra_id=%s", (cid,)).fetchall())
        res = conn.execute("""SELECT item_numero, cnpj, situacao, fornecedor FROM resultados_item WHERE compra_id=%(c)s
                              UNION ALL SELECT item, cnpj_forn, situacao, fornecedor FROM compra_resultados
                              WHERE compra_id=%(c)s AND coalesce(ordem, 1) = 1""", dict(c=cid)).fetchall()
        deu = decidir(cnpj, itens, [r[:3] for r in res])
        if not deu:
            continue
        nomes = sorted({r[3] for r in res if r[3] and not (r[2] or "").lower().startswith("cancel")})
        texto = "Resultado no PNCP: você ganhou." if deu == "ganhou" else f"Quem ganhou: {_lista(nomes[:3]) or 'outra empresa'}."
        if deu == "perdeu" and fase == "interesse":   # não havia proposta marcada: não conta como disputa perdida
            nova, texto = "desistiu", f"Encerrada sem proposta sua. {texto}"
        else:
            nova = "homologada" if deu == "ganhou" else "perdida"
        conn.execute("UPDATE acompanhamento SET fase=%s, atualizado=now() WHERE compra_id=%s", (nova, cid))
        anotar(conn, cid, "entregar" if deu == "ganhou" else "fora", texto)
        out.append((cid, deu if nova != "desistiu" else "encerrou", texto))
    conn.commit()
    return out


def fechar_pagas(conn, lista):
    """Contrato entregue e todo recebido: a fase antiga (usada no plano de ação) acompanha."""
    ids = [x["id"] for x in lista if x["etapa"] == "concluida" and x["fase"] != "pago"]
    if ids:
        conn.execute("UPDATE acompanhamento SET fase='pago', atualizado=now() WHERE compra_id = ANY(%s)", (ids,))


# ------------------------------------------------------------------ o que o coletor faz a cada rodada
def rodada(conn, cfg, enviar=None):
    """Lê os resultados, avança as etapas e avisa no Telegram quando você ganhou ou perdeu. Devolve quantas mudaram."""
    from html import escape
    deu = avancar(conn, cfg)
    lista = ler(conn)
    n = registrar(conn, lista)
    fechar_pagas(conn, lista)
    conn.commit()
    por_id = {x["id"]: x for x in lista}
    if enviar and cfg.get("alertas_ativos", True):
        respostas.avisar(conn, enviar)
    for cid, como, texto in deu:
        x = por_id.get(cid)
        if x and enviar and como != "encerrou" and cfg.get("alertas_ativos", True):
            enviar(conn, f"<b>{'Você ganhou' if como == 'ganhou' else 'Não foi dessa vez'}: {escape(x['titulo'])}</b>\n"
                         f"{escape(x['quem'])}\n{escape(texto if como == 'perdeu' else x['passo'])}")
    conn.commit()
    return n


def linhas_resumo(conn, maximo=5):
    """Linhas do resumo da manhã: o que depende de você, da mais urgente para a menos."""
    from html import escape
    minhas = [x for x in ler(conn) if x["etapa"] in ORDEM and x["voce"]]
    if not minhas:
        return []
    out = ["", f"<b>Esperando você: {len(minhas)}</b>"]
    out += [f"{NOME[x['etapa']]}: {escape(x['titulo'])}, {escape(x['quem'])}. {escape(x['passo'])}" for x in minhas[:maximo]]
    if len(minhas) > maximo:
        out.append(f"E mais {len(minhas) - maximo} na página Etapas.")
    return out
