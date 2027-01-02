"""Calendário: os prazos das licitações que você acompanha ou já disputa, num lugar só, com aviso antes de cada um.

- `eventos` é a regra (não usa o banco): dos fatos de uma licitação saem os prazos COM data e os DEPENDENTES, que só
  ganham data depois de outro acontecimento (ex.: 2 dias úteis depois da convocação). Data nenhuma é inventada: o
  dependente mostra a condição e vira prazo quando você informa o dia em que foi chamado.
- As datas são calculadas na hora: se o órgão adia a disputa ou o edital é relido, o calendário acompanha.
- `alertar` avisa no Telegram 24 h e 2 h antes do que tem hora marcada, e quando o órgão muda a data da disputa.
  O que vale o dia todo, e as certidões, saem no resumo da manhã (`linhas_resumo`): cada coisa num canal só.
- Tudo fica só no banco: este repositório é público.
"""
import calendar
import re
from datetime import date, datetime, time, timedelta

from . import db, vencer
from .fmt import brl, dt, falta

MIGRACOES = [
    # o dia em que o órgão chamou (quando) e o que você já fez (feito) de cada prazo calculado
    """CREATE TABLE IF NOT EXISTS calendario_marcos (
         compra_id text NOT NULL REFERENCES compras(id) ON DELETE CASCADE, chave text NOT NULL,
         quando timestamp, feito boolean NOT NULL DEFAULT false, PRIMARY KEY (compra_id, chave))""",
    """CREATE TABLE IF NOT EXISTS calendario_avisos (
         compra_id text NOT NULL REFERENCES compras(id) ON DELETE CASCADE, chave text NOT NULL, valor text,
         enviado timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (compra_id, chave))""",
    # o check de cada item. Vale para o dia marcado: se o órgão muda a data ou a certidão é renovada, o item volta aberto.
    # compra_id vazio = documento da empresa
    """CREATE TABLE IF NOT EXISTS calendario_feitos (
         compra_id text NOT NULL DEFAULT '', chave text NOT NULL, dia date NOT NULL,
         feito_em timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (compra_id, chave, dia))""",
]
FIM_ENVIO = "Fim do envio de propostas"   # linha que o radar cria em prazos ao acompanhar; aqui a data vem da licitação
CHAMADOS = {"ajustada": "Quando o órgão chamou?", "assinar": "Quando o órgão convocou?"}
MARCAS_DOC = (15, 7, 3, 1, 0)   # dias antes de vencer em que a certidão entra no resumo da manhã
MESES = "janeiro fevereiro março abril maio junho julho agosto setembro outubro novembro dezembro".split()
SEMANA = "seg ter qua qui sex sáb dom".split()


def _hora(s):
    m = re.fullmatch(r"(\d{1,2})h(\d{2})?", s or "")
    return time(int(m.group(1)), int(m.group(2) or 0)) if m and int(m.group(1)) < 24 and int(m.group(2) or 0) < 60 else None


def _somar(dia, p):
    return vencer.soma_uteis(dia, p["dias"]) if p.get("uteis") else dia + timedelta(days=p["dias"])


def _pag(p):
    return f" (pág. {p['pagina']} do edital)" if p.get("pagina") else ""


def eventos(x, agora):
    """(com data, dependentes) de uma licitação.

    x: id, fase, encerramento, modalidade_id, disputa, d (regras do edital, vencer.ler), pagamento (prazos lidos no edital),
       contrato, cob, notas (etapas), manuais [(id, título, quando, feito)], marcos {chave: (quando, feito)}, perguntado, esperando.
    Com data: dict(chave, titulo, texto, quando, dia_todo, ate, feito, se_ganhar, cobra). cobra = passou e continua pendente."""
    from .etapas import _GANHOU, _NA_DISPUTA
    com, sem = [], []
    d, fim, fase, marcos = x["d"] or {}, x["encerramento"], x["fase"], x["marcos"]
    contrato, ganhou = x["contrato"], x["fase"] in _GANHOU or bool(x["contrato"])
    enviada = fase in _NA_DISPUTA or ganhou

    def por(chave, titulo, quando, texto="", feito=False, ate=None, se_ganhar=False, cobra=False, **k):
        dia_todo = not isinstance(quando, datetime)
        q = datetime.combine(quando, time(0)) if dia_todo else quando
        limite = datetime.combine(quando, time(23, 59)) if dia_todo else (ate or quando)
        passou = limite < agora
        com.append(dict(chave=chave, titulo=titulo, texto=texto, quando=q, dia_todo=dia_todo, ate=ate, feito=feito, passou=passou,
                        se_ganhar=se_ganhar, cobra=cobra and passou and not feito, compra_id=x["id"], **k))

    def depende(chave, titulo, texto):
        sem.append(dict(chave=chave, titulo=titulo, texto=texto, compra_id=x["id"],
                        pergunta=CHAMADOS.get(chave) if fim and fim <= agora else None, com_hora=chave == "ajustada"))

    if fim and not ganhou:
        if not enviada:
            ate, fonte = vencer.limite_perguntar(d, fim, x["modalidade_id"])
            if ate:
                por("perguntar", "Último dia para perguntar ou impugnar", ate, feito=bool(x["perguntado"]),
                    texto="Está no edital." if fonte == "edital" else "Regra da lei: 3 dias úteis antes da disputa. Confira no edital.")
        if x["esperando"]:
            por("cobrar", "Cobrar a resposta do órgão", vencer.soma_uteis(fim.date(), -2), "O e-mail com as dúvidas ainda não foi respondido.")
        if fase and not enviada:   # some quando você marca "Mandei a proposta"
            por("enviar", "Mandar a proposta (recomendado)", vencer.soma_uteis(fim.date(), -1),
                "Recomendação nossa, não é prazo do edital: um dia útil antes do fim, para sobrar tempo se o portal falhar.")
        por("proposta", "Fim do envio da proposta", fim, "Proposta já enviada." if enviada else "Prazo do edital. Marque quando a proposta tiver ido.", feito=enviada)
        disputa, h = vencer.norm(x["disputa"] or "").replace(" ", ""), d.get("lances")
        if x["modalidade_id"] == 8:
            ini, final = (_hora(h["inicio"]), _hora(h["fim"])) if h else (None, None)
            if ini and final and ini >= fim.time():
                por("lances", f"Lances, das {h['inicio']} às {h['fim']}", datetime.combine(fim.date(), ini),
                    "Acaba na hora, sem prorrogar." if d.get("sem_prorrogar") else "", ate=datetime.combine(fim.date(), final))
            elif h:
                depende("lances", "Lances", f"Das {h['inicio']} às {h['fim']}, depois do fim do envio. Confira o dia no edital{_pag(h)}.")
            elif "COMDISPUTA" in disputa:
                depende("lances", "Lances", "Depois do fim do envio. O horário não apareceu na leitura do edital.")
        else:
            por("lances", "Abertura das propostas" if disputa == "FECHADO" else "Sessão e lances", fim, "Começa neste horário. Fique de olho no chat.")
    if not contrato:
        aj, ass = d.get("ajustada"), d.get("assinar")
        chamado, feito = marcos.get("ajustada", (None, False))
        if chamado and aj:
            por("ajustada", "Mandar documentos e proposta final", chamado + timedelta(hours=aj["horas"]), feito=feito, cobra=True, marco=True,
                texto=f"{aj['horas']} h depois da chamada de {dt(chamado)}{_pag(aj)}.")
        elif aj and not ganhou:
            depende("ajustada", "Mandar documentos e proposta final",
                    f"Até {aj['horas']} {'hora' if aj['horas'] == 1 else 'horas'} depois de o órgão chamar{_pag(aj)}.")
        chamado, feito = marcos.get("assinar", (None, False))
        if chamado and ass:
            por("assinar", "Assinar o contrato", _somar(chamado.date(), ass), feito=feito, cobra=True, marco=True,
                texto=f"{vencer._uteis(ass)} depois da convocação de {chamado:%d/%m}{_pag(ass)}.")
        elif ass:
            depende("assinar", "Assinar o contrato", f"Até {vencer._uteis(ass)} depois da convocação{_pag(ass)}.")
    if not (contrato and contrato["entregue_em"]):
        ate_dia, imp = d.get("ate_dia"), d.get("implantar") or d.get("comecar")
        verbo = "Entregar o sistema" if d.get("implantar") else "Começar o serviço"
        if ate_dia:
            por("entrega", "Terminar a migração", date.fromisoformat(ate_dia["dia"]), f"Data escrita no edital{_pag(ate_dia)}.",
                se_ganhar=not ganhou, cobra=ganhou)
        elif imp and contrato:
            por("entrega", verbo, _somar(contrato["inicio"], imp), f"{vencer._uteis(imp)} depois do início do contrato{_pag(imp)}.", cobra=True)
        elif imp:
            depende("entrega", verbo, f"Até {vencer._uteis(imp)} depois do contrato{_pag(imp)}.")
    if contrato and x["cob"]:
        for p, sai in x["cob"]["emitir"]:
            por(f"nota:{p}", "Emitir a nota", sai, f"Serviço a partir de {p:%d/%m/%Y}.", cobra=True)
        if x["cob"]["proxima"]:
            por(f"nota:{x['cob']['proxima']}", "Emitir a nota", x["cob"]["proxima"], "O mês do serviço fecha neste dia.")
    for n in x["notas"]:
        por(f"receber:{n['id']}", "Pagamento do órgão", n["vence_em"], f"Nota {n['numero']}, {brl(n['valor'])}.", feito=bool(n["recebida_em"]), cobra=True)
    pag = x["pagamento"]
    if pag and not contrato:
        depende("pagamento", "Receber do órgão", f"{' ou '.join(p['prazo'] for p in pag[:2])} depois da entrega aceita e da nota{_pag(pag[0])}.")
    for pid, titulo, quando, feito in x["manuais"]:
        if titulo != FIM_ENVIO:
            por(f"manual:{pid}", titulo, quando, feito=feito, cobra=True, prazo_id=pid)
    return com, sem


# ------------------------------------------------------------------ check de cada item
def onde_marca(v, fase=None):
    """Onde fica guardado o check deste item: cada coisa num lugar só, para o Calendário e as Etapas nunca discordarem.

    'proposta' = o mesmo botão "Mandei a proposta" das Etapas; 'receber', 'manual' e 'marco' = registros que já existiam;
    'feitos' = calendario_feitos; None = já resolvido por outro caminho (e-mail mandado, disputa em andamento), não se desmarca aqui."""
    tipo = v["chave"].split(":")[0]
    if tipo in ("enviar", "proposta"):
        return "proposta" if not v["feito"] or fase == "proposta" else None
    if tipo in ("receber", "manual"):
        return tipo
    if v.get("marco"):
        return "marco"
    return None if v["feito"] else "feitos"


def aplicar(evs, feitos, fases=None):
    """Põe em cada item o check guardado e diz onde ele se marca. feitos = {(compra_id ou '', chave, dia)}."""
    for v in evs:
        v["marca"] = onde_marca(v, (fases or {}).get(v["compra_id"]))
        if v["marca"] == "feitos" and (v["compra_id"] or "", v["chave"], v["quando"].date()) in feitos:
            v["feito"], v["cobra"] = True, False
    return evs


def _feitos(conn):
    return set(conn.execute("SELECT compra_id, chave, dia FROM calendario_feitos").fetchall())


def marcar(conn, v, feito):
    """Grava o check dos itens que não têm outro lugar."""
    k = (v["compra_id"] or "", v["chave"], v["quando"].date())
    conn.execute("INSERT INTO calendario_feitos(compra_id, chave, dia) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING" if feito
                 else "DELETE FROM calendario_feitos WHERE compra_id=%s AND chave=%s AND dia=%s", k)


# ------------------------------------------------------------------ banco
def ler(conn, agora=None):
    """(com data, dependentes, licitações). Entram as acompanhadas e as Selecionadas ainda não decididas."""
    from . import etapas
    agora = agora or db.agora()
    lista = [x for x in etapas.ler(conn, agora) if x["etapa"] not in ("fora", "concluida")]
    ids = [x["id"] for x in lista]
    if not ids:
        return [], [], []
    mais = {r[0]: r[1:] for r in conn.execute("""
        SELECT c.id, c.modalidade_id, c.disputa, e.dados->'disputa', e.dados->'pagamento'->'prazos', v.perguntado_em
        FROM compras c LEFT JOIN exigencias_lidas e ON e.compra_id = c.id LEFT JOIN vencer_dados v ON v.compra_id = c.id
        WHERE c.id = ANY(%s)""", (ids,)).fetchall()}
    manuais, marcos = {}, {}
    for cid, *r in conn.execute("SELECT compra_id, id, titulo, quando, feito FROM prazos WHERE compra_id = ANY(%s)", (ids,)).fetchall():
        manuais.setdefault(cid, []).append(r)
    for cid, chave, quando, feito in conn.execute(
            "SELECT compra_id, chave, quando, feito FROM calendario_marcos WHERE compra_id = ANY(%s)", (ids,)).fetchall():
        marcos.setdefault(cid, {})[chave] = (quando, feito)
    com, sem = [], []
    for x in lista:
        mod, disputa, d, pag, perguntado = mais[x["id"]]
        emails = x.get("emails") or []
        a, b = eventos(dict(x, modalidade_id=mod, disputa=disputa, d=d, pagamento=pag, manuais=manuais.get(x["id"], []),
                            marcos=marcos.get(x["id"], {}), perguntado=perguntado or emails,
                            esperando=any(m["estado"] == "esperando" for m in emails)), agora)
        for ev in a + b:
            ev.update(lic=x["titulo"], quem=x["quem"], decidida=bool(x["fase"]))
        com += a
        sem += b
    aplicar(com, _feitos(conn), {x["id"]: x["fase"] for x in lista})
    com.sort(key=lambda v: (v["quando"], v["compra_id"]))
    return com, sem, lista


def certidoes(conn, hoje):
    """Validade dos documentos da empresa, no mesmo formato dos prazos."""
    docs = [dict(chave=f"doc:{i}", titulo=f"Vence: {curto(nome)}", texto="", quando=datetime.combine(v, time(0)), dia_todo=True, ate=None, feito=False,
                 passou=v < hoje, se_ganhar=False, cobra=v < hoje, compra_id=None, lic=None, quem="Documento da empresa", decidida=True)
            for i, nome, v in conn.execute("SELECT id, nome, validade FROM documentos WHERE validade IS NOT NULL ORDER BY validade").fetchall()]
    return aplicar(docs, _feitos(conn))


_CURTOS = [("FGTS", "FGTS"), ("trabalhista", "certidão trabalhista"), ("federa", "certidão federal"), ("estadua", "certidão estadual"),
           ("municipa", "certidão municipal"), ("falência", "certidão de falência"), ("SICAF", "SICAF"), ("simplificada", "certidão da JUCEC"),
           ("identidade", "documento do sócio")]


def curto(nome):
    return next((c for k, c in _CURTOS if k.lower() in nome.lower()), re.sub(r"\s*\(.*?\)", "", nome))


def mes(ano, m, evs, hoje):
    """Semanas do mês, de segunda a domingo: [[dict(dia, fora, hoje, evs)]]."""
    por_dia = {}
    for v in evs:
        por_dia.setdefault(v["quando"].date(), []).append(v)
    return [[dict(dia=dia, fora=dia.month != m, hoje=dia == hoje, evs=por_dia.get(dia, [])) for dia in s]
            for s in calendar.Calendar().monthdatescalendar(ano, m)]


def quando_txt(v, agora):
    """'hoje', 'amanhã', 'em 5 dias', 'atrasado'; com hora marcada e menos de 24 h, 'em 3 h'."""
    n = (v["quando"].date() - agora.date()).days
    if v["cobra"]:
        return "vencido" if v["chave"].startswith("doc:") else "atrasado"
    if not v["dia_todo"] and v["quando"] <= agora:
        return "agora"
    if not v["dia_todo"] and n <= 1 and (v["quando"] - agora) < timedelta(hours=24):
        return falta(v["quando"], agora)
    return {0: "hoje", 1: "amanhã"}.get(n, f"em {n} dias")


# ------------------------------------------------------------------ avisos
def pendentes(evs, agora):
    """[(evento, marca, texto)] do que tem hora marcada e entrou na janela de 24 h ou de 2 h. Só das que você decidiu disputar."""
    out = []
    for v in evs:
        if v["dia_todo"] or v["feito"] or v["se_ganhar"] or not v["decidida"]:
            continue
        pontos = [("", v["quando"], v["titulo"])]
        if v["ate"]:
            pontos.append(("fim:", v["ate"], "Acabam os lances"))
        for pre, q, titulo in pontos:
            s = (q - agora).total_seconds()
            if not 0 < s <= 86400 or pre and s > 7200:   # do fim dos lances basta o aviso de 2 h
                continue
            out.append((v, f"{v['chave']}|{pre}{q:%Y-%m-%dT%H:%M}|{'2h' if s <= 7200 else '24h'}", f"{dt(q)} {titulo} ({falta(q, agora)})"))
    return out


def alertar(conn, enviar, painel=None, agora=None):
    """Uma mensagem por licitação com tudo que está chegando. Devolve quantas mandou."""
    from html import escape
    from urllib.parse import quote
    agora = agora or db.agora()
    # a lista de prazos da licitação guarda uma cópia da data: acompanha quando o órgão muda
    conn.execute("""UPDATE prazos p SET quando = c.encerramento FROM compras c WHERE c.id = p.compra_id AND p.titulo = %s
                    AND c.encerramento IS NOT NULL AND coalesce(c.situacao, '') <> 'Suspensa' AND p.quando <> c.encerramento""", (FIM_ENVIO,))
    com, _, lista = ler(conn, agora)
    ja = {(c, k): v for c, k, v in conn.execute("SELECT compra_id, chave, valor FROM calendario_avisos").fetchall()}
    n = 0

    def gravar(cid, chave, valor=None):
        conn.execute("""INSERT INTO calendario_avisos(compra_id, chave, valor) VALUES (%s,%s,%s)
                        ON CONFLICT (compra_id, chave) DO UPDATE SET valor = excluded.valor, enviado = now()""", (cid, chave, valor))

    for x in lista:
        cid, linhas, chaves = x["id"], [], []
        if x["encerramento"] and x["fase"]:
            nova, velha = x["encerramento"].isoformat(), ja.get((cid, "data"))
            if velha and velha != nova:
                linhas.append(f"O órgão mudou a data: era {dt(velha)}, agora é {dt(nova)}.")
            if velha != nova:
                chaves.append(("data", nova))
        for v, chave, texto in pendentes([v for v in com if v["compra_id"] == cid], agora):
            if (cid, chave) not in ja:
                linhas.append(texto)
                chaves.append((chave, None))
        if linhas:
            txt = f"<b>Prazo: {escape(x['titulo'])}</b>\n{escape(x['quem'])}\n" + "\n".join(escape(t) for t in linhas)
            if painel:
                txt += f'\n<a href="{painel}/etapas?id={quote(cid, safe="")}">Abrir no painel</a>'
            if not enviar(conn, txt):
                continue   # tenta de novo na próxima rodada
            n += 1
        for chave, valor in chaves:
            gravar(cid, chave, valor)
        conn.commit()
    conn.commit()
    return n


def linhas_resumo(conn, agora=None):
    """Resumo da manhã: o que é hoje, o que vale o dia todo amanhã e as certidões perto de vencer."""
    from html import escape
    agora = agora or db.agora()
    hoje = agora.date()
    com = [v for v in ler(conn, agora)[0] if not v["feito"] and not v["se_ganhar"] and v["decidida"]]
    out = []
    for nome, evs in (("Prazos de hoje", [v for v in com if v["quando"].date() == hoje and not v["passou"]]),
                      ("Amanhã", [v for v in com if v["dia_todo"] and v["quando"].date() == hoje + timedelta(days=1)])):
        if evs:
            out += ["", f"<b>{nome}</b>"] + [escape(f"{'' if v['dia_todo'] else v['quando'].strftime('%H:%M') + ' '}{v['titulo']}, {v['quem']}") for v in evs]
    docs = [(v, (v["quando"].date() - hoje).days) for v in certidoes(conn, hoje) if not v["feito"]]
    docs = [escape(f"{v['quando']:%d/%m} {v['titulo'].removeprefix('Vence: ')}") for v, n in docs if n in MARCAS_DOC]
    if docs:
        out += ["", "<b>Documentos vencendo</b>"] + docs
    return out
