"""Contratos ganhos: o que a LCC tem a receber, mês a mês, das licitações que venceu.

Não há cadastro próprio: tudo sai de contratos e notas_fiscais (o que se registra em Etapas e no Plano de ação).
- `lancamentos` é a regra (não usa o banco): cada mês de serviço vira um valor recebido, atrasado, com nota emitida ou previsto,
  no dia em que o dinheiro deve cair (fim do mês de serviço + dias que o órgão tem para pagar).
- Valores ficam só no banco: este repositório é público.
"""
from datetime import timedelta

from . import db, etapas

MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"]
_ATE = 130   # meses à frente: o contrato mais longo que o radar aceita tem 120
JANELA = 12


def _cai(sai, dias):
    """Dia estimado do pagamento. 30 dias contam como um mês: somando dias corridos, a nota do dia 1º cairia ora no fim de um
    mês, ora no começo do outro, e a previsão mostraria um mês dobrado e o seguinte vazio."""
    return etapas.soma_meses(sai, dias // 30) + timedelta(days=dias % 30)


def lancamentos(c, notas, hoje):
    """[dict(tipo, quando, valor, periodo, numero)] de um contrato. tipo: recebido, atrasado, nota (emitida, no prazo) ou previsto."""
    out = []
    for n in notas:
        tipo = "recebido" if n["recebida_em"] else ("atrasado" if n["vence_em"] < hoje else "nota")
        out.append(dict(tipo=tipo, quando=n["recebida_em"] or n["vence_em"], valor=float(n["valor"]), periodo=n["periodo"],
                        numero=n["numero"]))
    com_nota = {n["periodo"] for n in notas}
    # ainda não entregue: conta como se fosse entregue no início do contrato ou, se ele já passou, hoje.
    # sem licitação ligada (anotado no Plano de ação) não há botão de entrega nem de nota: vale o início.
    base = c["entregue_em"] or (max(c["inicio"], hoje) if c["compra_id"] else c["inicio"])
    valor = float(c["valor_nota"] or c["valor_mensal"])
    for p, sai in etapas.periodos(dict(c, entregue_em=base), etapas.soma_meses(hoje, _ATE)):
        if p in com_nota:
            continue
        cai = _cai(max(sai, hoje) if c["compra_id"] else sai, c["dias_pagamento"])
        if cai >= hoje:
            out.append(dict(tipo="previsto", quando=cai, valor=valor, periodo=p, numero=None))
    return sorted(out, key=lambda x: x["quando"])


def situacao(c, notas, lancs, hoje):
    """(nota, pagamento): cada um (texto, 'cobra' | 'ok' | '')."""
    if not c["compra_id"]:
        return ("Sem controle de nota", ""), ("Sem controle de pagamento", "")
    if not c["entregue_em"]:
        return ("Sai depois da entrega", ""), ("Nada a cobrar ainda", "")
    cob = etapas.cobranca(c, notas, hoje)
    if cob["emitir"]:
        n = len(cob["emitir"])
        nota = ("Emitir a nota" if n == 1 else f"Emitir {n} notas", "cobra")
    elif cob["proxima"]:
        nota = (f"Próxima em {cob['proxima']:%d/%m/%Y}", "")
    else:
        nota = ("Todas emitidas", "ok")
    soma = lambda t: sum(x["valor"] for x in lancs if x["tipo"] == t)  # noqa: E731
    if cob["atrasadas"]:
        pag = (("atrasado", soma("atrasado"), cob["atrasadas"][0]["vence_em"]), "cobra")
    elif cob["abertas"]:
        pag = (("esperando", soma("nota"), cob["abertas"][0]["vence_em"]), "")
    else:
        pag = ("Tudo recebido" if notas else "Nenhuma nota emitida ainda", "ok" if notas else "")
    return nota, pag


def meses(contratos, hoje, de=None):
    """(12 meses com o que entra em cada um, primeiro mês com valor, último mês com valor).

    Abre no mês de hoje; se há valor nos três meses anteriores, começa neles."""
    todos = [dict(x, contrato=c) for c in contratos for x in c["lancs"]]
    este = hoje.replace(day=1)
    datas = [x["quando"].replace(day=1) for x in todos]
    ini = de or max(min(datas + [este]), etapas.soma_meses(este, -3))
    linhas = []
    for k in range(JANELA):
        m = etapas.soma_meses(ini, k)
        itens = sorted((x for x in todos if x["quando"].replace(day=1) == m), key=lambda x: x["quando"])
        soma = lambda *t: sum(x["valor"] for x in itens if x["tipo"] in t)  # noqa: E731
        linhas.append(dict(mes=m, nome=f"{MESES[m.month - 1]} de {m.year}", este=m == este, itens=itens, recebido=soma("recebido"),
                           atrasado=soma("atrasado"), receber=soma("nota", "previsto"),
                           total=soma("recebido", "atrasado", "nota", "previsto")))
    maior = max((x["total"] for x in linhas), default=0) or 1
    for x in linhas:
        for t in ("recebido", "atrasado", "receber"):
            x["p_" + t] = round(x[t] * 100 / maior, 2)
    return linhas, min(datas, default=este), max(datas, default=este)


_COLS = ["id", "compra_id", "cliente", "tipo", "valor_mensal", "inicio", "fim", "cobranca", "valor_nota", "dias_pagamento", "entregue_em"]


def ler(conn, de=None, hoje=None):
    """Tudo que a página mostra. Só licitação: cliente privado fica no Plano de ação."""
    agora = db.agora()
    hoje = hoje or agora.date()
    lics = {x["id"]: x for x in etapas.ler(conn, agora)}
    notas = etapas._notas(conn)
    contratos = []
    for r in conn.execute(f"SELECT {', '.join(_COLS)} FROM contratos WHERE tipo <> 'privado' ORDER BY inicio, id").fetchall():
        c = dict(zip(_COLS, r))
        x, ns = lics.get(c["compra_id"]), notas.get(c["id"], [])
        c["lancs"] = lancamentos(c, ns, hoje)
        c["nota"], c["pagamento"] = situacao(c, ns, c["lancs"], hoje)
        c["titulo"], c["quem"] = (x["titulo"], x["quem"]) if x else (c["cliente"], None)
        c["recebido"] = sum(v["valor"] for v in c["lancs"] if v["tipo"] == "recebido")
        c["falta"] = sum(v["valor"] for v in c["lancs"] if v["tipo"] != "recebido")
        c["quando"] = "acabou" if c["fim"] and c["fim"] < hoje else ("vigor" if c["inicio"] <= hoje else "comeca")
        contratos.append(c)
    com = {c["compra_id"] for c in contratos}
    espera = [x for x in lics.values() if x["fase"] in etapas._GANHOU and x["id"] not in com]
    linhas, primeiro, ultimo = meses(contratos, hoje, de)
    todos = [x for c in contratos for x in c["lancs"]]
    soma = lambda t: sum(x["valor"] for x in todos if x["tipo"] == t)  # noqa: E731
    este = hoje.replace(day=1)
    return dict(contratos=contratos, espera=espera, linhas=linhas, primeiro=primeiro, ultimo=ultimo, hoje=hoje,
                mensal=sum(float(c["valor_mensal"]) for c in contratos if c["quando"] == "vigor" and c["cobranca"] == "mensal"),
                neste_mes=sum(x["valor"] for x in todos if x["tipo"] in ("nota", "previsto") and x["quando"].replace(day=1) == este),
                atrasado=soma("atrasado"), recebido=soma("recebido"),
                disputa=sum(1 for x in lics.values() if x["fase"] in etapas._NA_DISPUTA))
