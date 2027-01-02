"""Equipe: a operação da empresa dividida em agentes, com qual ficha está na mão de quem.

Ficha é a licitação selecionada ou acompanhada (a mesma de Etapas): aqui não há cadastro próprio.
- `AGENTES` diz o que cada um faz HOJE e o que falta nele. `estado` é o real: 'funciona', 'parte' ou 'criar'. Só mude quando
  a parte estiver no ar: a página existe para mostrar o que ainda é feito à mão.
- `com_quem` é a regra (não usa o banco): de quem é a vez em cada ficha, a partir da etapa já calculada.
- `fiscal` confere o trabalho dos outros e só aponta; não muda nada.
- Nada com nome de cliente, valor ou documento aqui: este repositório é público.
"""
from datetime import timedelta

from . import calendario, etapas, garimpo

ESTADOS = {"funciona": "Funciona", "parte": "Em parte", "criar": "A criar"}

# (área, [(chave, nome, estado, o que faz hoje, o que falta, página)])
AREAS = [
    ("Ganhar", [
        ("garimpo", "Garimpo", "funciona", "Lê as licitações novas de manhã e à tarde nos dias úteis e toda noite. À noite, passa as que valem para Selecionadas.", "", "#garimpo"),
        ("edital", "Edital", "funciona", "Lê o edital das selecionadas e diz o que temos e o que falta.", "", "/etapas?e=apontar"),
        ("documentos", "Documentos", "parte", "Guarda as certidões e avisa quando vencem.",
         "Tirar sozinho as certidões que não pedem captcha nem senha.", "/documentos"),
        ("proposta", "Preço e proposta", "parte", "Calcula o preço mínimo e monta a proposta para você aprovar.",
         "Preencher o portal, com você logado.", "/etapas?e=participar"),
        ("disputa", "Disputa", "parte", "Busca o resultado no PNCP e avisa se ganhou ou perdeu.",
         "Acompanhar os lances e o chat da sessão.", "/etapas?e=participar")]),
    ("Construir", [
        ("construcao", "Construção", "parte", "Mostra o que falta no sistema. O Claude constrói quando você pede.",
         "Começar sozinho quando você decide disputar.", "/etapas?e=construir"),
        ("qualidade", "Qualidade", "parte", "Roda os testes do sistema e marca os requisitos cumpridos.",
         "Ensaiar a prova de conceito de cada edital.", "/modulos")]),
    ("Entregar", [
        ("implantacao", "Implantação", "criar", "", "Cronograma, migração, treinamento e termo de aceite.", "/etapas?e=entregar"),
        ("contrato", "Contrato e suporte", "criar", "", "Chamados, renovação, reajuste e pedido de atestado.", "/ganhas")]),
    ("Dinheiro", [
        ("notas", "Notas", "parte", "Avisa quando a nota do mês já pode sair.", "Emitir a nota depois do seu ok.", "/etapas?e=nota"),
        ("cobranca", "Cobrança", "parte", "Mostra o que o órgão deve e desde quando.", "Escrever a cobrança e conferir o que caiu no banco.",
         "/etapas?e=receber"),
        ("impostos", "Impostos", "criar", "", "Simular a guia do mês e lembrar do vencimento. O contador confirma.", None),
        ("financeiro", "Financeiro", "parte", "Soma o previsto e o recebido de cada contrato.", "Lançar os custos e mostrar o lucro.", "/ganhas")]),
]
NOMES = {a[0]: a[1] for _, lista in AREAS for a in lista}
# quem recebe a ficha quando ela entra em cada etapa (para contar as passagens)
DA_ETAPA = dict(identificar="edital", apontar="edital", construir="construcao", participar="proposta", entregar="implantacao",
                nota="notas", receber="cobranca")
PARADA = 7          # dias com a vez em você até o Fiscal apontar
VENCE_LOGO = 15     # dias antes do vencimento de um documento


def com_quem(x):
    """Agente que está com a ficha, ou None se ela saiu do caminho."""
    e = x["etapa"]
    if e == "participar":
        if x["fase"] in etapas._NA_DISPUTA:
            return "disputa"
        return "documentos" if x.get("docs_faltam") else "proposta"
    if e == "receber" and not (x["cob"] and x["cob"]["abertas"]):
        return "contrato"   # serviço rodando e nenhuma nota em aberto
    return DA_ETAPA.get(e)


def fiscal(lista, docs, coleta, hoje, garimpo_parado=False):
    """[(texto, link)] do que o Fiscal achou. docs: calendario.certidoes. coleta: nível da saúde da busca, ou None.
    garimpo_parado: a última rodada do Garimpo não aconteceu."""
    out = []
    if coleta in ("erro", "atraso"):
        out.append(("A busca de licitações novas está com problema.", "/coleta"))
    if garimpo_parado:
        out.append(("O Garimpo não fez a última rodada.", "#garimpo"))
    for d in docs:
        dia = d["quando"].date()
        if dia <= hoje + timedelta(days=VENCE_LOGO):
            nome = d["titulo"].removeprefix("Vence: ")
            nome = nome[:1].upper() + nome[1:]
            out.append((f"{nome}: {'venceu' if dia < hoje else 'vence'} em {dia:%d/%m/%Y}.", "/documentos"))
    for x in lista:
        if x["voce"] and x["dias"] >= PARADA:
            out.append((f"{x['titulo']}, {x['quem']}: parada há {x['dias']} dias esperando você.", x["link_etapa"]))
    return out


# ------------------------------------------------------------------ banco
def ler(conn, agora, coleta=None):
    """Tudo que a página mostra."""
    from urllib.parse import quote
    todas = etapas.ler(conn, agora)
    etapas.registrar(conn, todas, agora)
    conn.commit()
    vivas = []
    for x in todas:
        x["link_etapa"] = f"/etapas?id={quote(x['id'], safe='')}#sel"
        x["agente"] = com_quem(x)
        if x["agente"]:
            vivas.append(x)
    por_id = {x["id"]: x for x in todas}
    passagens = []
    for cid, de, para, quando in conn.execute("""
            SELECT * FROM (SELECT compra_id, lag(etapa) OVER (PARTITION BY compra_id ORDER BY id) AS de, etapa, quando FROM etapas_log) l
            WHERE de IS NOT NULL AND quando > %s ORDER BY quando DESC""", (agora - timedelta(days=14),)).fetchall():
        x = por_id.get(cid)
        if not x or de not in DA_ETAPA or para not in DA_ETAPA:
            continue
        a, b = DA_ETAPA[de], x["agente"] if para == x["etapa"] else DA_ETAPA[para]   # na etapa atual, quem está com ela agora
        if a != b:
            passagens.append(dict(x=x, de=NOMES[a], para=NOMES[b], quando=quando))
    areas = [(area, [dict(chave=k, nome=n, estado=e, faz=faz, falta=falta, link=link, fichas=[x for x in vivas if x["agente"] == k])
                     for k, n, e, faz, falta, link in lista]) for area, lista in AREAS]
    g = garimpo.ler(conn, agora)
    conta = {e: sum(a["estado"] == e for _, ags in areas for a in ags) for e in ESTADOS}
    return dict(areas=areas, conta=conta, fila=[x for x in vivas if x["voce"]], vivas=vivas, passagens=passagens[:6], garimpo=g,
                fiscal=fiscal(vivas, calendario.certidoes(conn, agora.date()), coleta, agora.date(),
                              garimpo.atrasado(g["ultima"], agora)))
