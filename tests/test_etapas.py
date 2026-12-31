"""Etapas (radar/etapas.py): onde cada licitação está, quem precisa agir, notas do contrato e resultado automático."""
from datetime import date, datetime, timedelta
from types import SimpleNamespace

from radar import etapas

AGORA = datetime(2027, 1, 10, 9, 0)
HOJE = AGORA.date()


def lic(**k):
    return dict(dict(fase=None, encerramento=AGORA + timedelta(days=3), situacao="Divulgada", descartada=False,
                     lcc=dict(grupo="entrava", juntar=[]), modulos=["Site oficial"], faltam=[], contrato=None, cob=None, dias=0,
                     ex=dict(lida=True, exigencias=[])), **k)


def onde(**k):
    return etapas.avaliar(lic(**k), AGORA)[:2]


def contrato(**k):
    return dict(dict(inicio=date(2027, 1, 1), fim=date(2027, 12, 31), cobranca="mensal", entregue_em=None), **k)


def com_contrato(c, notas=(), hoje=AGORA):
    return etapas.avaliar(lic(fase="empenho", contrato=c, cob=etapas.cobranca(c, list(notas), hoje.date())), hoje)[:2]


def nota(periodo, vence, recebida=None):
    return dict(periodo=periodo, valor=1000, vence_em=vence, recebida_em=recebida)


def test_do_edital_a_proposta():
    assert onde(lcc=dict(grupo="lendo", juntar=None)) == ("identificar", False)
    assert onde() == ("apontar", True)
    assert onde(fase="interesse", faltam=["Frota"]) == ("construir", True)
    assert onde(fase="interesse", ex=dict(exigencias=[dict(situacao="falta", modulo="Frota")])) == ("construir", True)
    assert onde(fase="interesse", ex=dict(exigencias=[dict(situacao="falta", tipo="Pessoa nossa no local")])) == ("participar", True)
    assert onde(fase="interesse") == ("participar", True)
    assert onde(fase="proposta") == ("participar", False)


def test_so_pede_decisao_com_o_edital_lido():
    assert onde(ex=None) == ("identificar", False)
    assert onde(ex=None, antes="identificar", dias=1) == ("identificar", True)      # não fica preso se o robô falhar
    assert onde(ex=None, lcc=dict(grupo="sem_leitura", juntar=None)) == ("identificar", True)
    assert onde(ex=dict(lida=False, exigencias=[])) == ("identificar", True)
    assert onde(lcc=dict(grupo="sem_leitura", juntar=None)) == ("apontar", True)    # leu as exigências, só não achou os documentos


def test_prazo_que_passou():
    ontem = AGORA - timedelta(days=1)
    assert onde(encerramento=ontem) == ("fora", False)
    assert onde(encerramento=ontem, fase="interesse") == ("participar", True)
    assert "mandou a proposta?" in etapas.avaliar(lic(encerramento=ontem, fase="interesse"), AGORA)[2]


def test_revogada_sai_mas_a_ganha_nao():
    assert onde(situacao="Revogada", fase="proposta") == ("fora", False)
    assert onde(situacao="Revogada", fase="homologada")[0] == "entregar"


def test_contrato_nota_e_recebimento():
    assert com_contrato(contrato()) == ("entregar", True)
    c = contrato(entregue_em=date(2027, 1, 5))
    assert com_contrato(c) == ("receber", False)              # o primeiro mês ainda não fechou
    fev = datetime(2027, 2, 5)
    assert com_contrato(c, hoje=fev) == ("nota", True)
    n = nota(date(2027, 1, 5), date(2027, 3, 7))
    assert com_contrato(c, [n], fev) == ("receber", False)
    assert com_contrato(c, [n], datetime(2027, 3, 1)) == ("receber", False)
    assert com_contrato(contrato(entregue_em=date(2027, 1, 5), fim=date(2027, 2, 10)), [n], datetime(2027, 3, 8)) == ("receber", True)


def test_doze_meses_dao_doze_notas_e_acaba():
    c = contrato(inicio=date(2027, 1, 31), fim=date(2028, 1, 30), entregue_em=date(2027, 1, 31))
    ps = etapas.periodos(c, date(2029, 1, 1))
    assert len(ps) == 12 and ps[1][0] == date(2027, 2, 28) and ps[2][0] == date(2027, 3, 31)
    pagas = [nota(p, sai, sai) for p, sai in ps]
    assert com_contrato(c, pagas, datetime(2028, 3, 1)) == ("concluida", False)


def test_nota_unica():
    c = contrato(cobranca="unica", entregue_em=HOJE)
    assert com_contrato(c) == ("nota", True)
    assert com_contrato(c, [nota(HOJE, HOJE, HOJE)]) == ("concluida", False)


def test_resultado_oficial():
    nosso, outro = "70.752.717/0001-75", "11222333000144"
    dois = {1: "Homologado", 2: "Em andamento"}
    assert etapas.decidir(nosso, dois, []) is None
    assert etapas.decidir(nosso, dois, [(1, outro, None)]) is None            # falta o item 2
    assert etapas.decidir(nosso, {1: "Homologado", 2: "Deserto"}, [(1, outro, None)]) == "perdeu"
    assert etapas.decidir(nosso, dois, [(0, outro, None)]) == "perdeu"        # contrato do processo inteiro
    assert etapas.decidir(nosso, dois, [(1, "70752717000175", "Informado")]) == "ganhou"
    assert etapas.decidir(nosso, dois, [(1, nosso, "Cancelado")]) is None


def test_presenca_aparece_na_hora_de_decidir():
    """O quadro em cima dos botões responde se precisa ir lá, quando paga e o que falta."""
    from radar import web
    ex = dict(lida=True, exigencias=[], contagem=dict(conferir=3), contradicoes=["A pág. 1 diz X e a pág. 2 diz Y"],
              presenca=dict(resposta="sim", frase="Sim, antes de receber: treinamento"), pagamento=dict(frase="Paga em 30 dias"))
    x = lic(ex=ex, id="1", titulo="Site", quem="Câmara", etapa="apontar", voce=True, passo="Decidir", notas=[], a_construir=[], por_fora=[],
            montar=[], valor=None, link=None, km=500, checklist=[], prazos=[], anotacoes=None, proposta=None, total=None, meses=12, motivo=None)
    pagina = lambda: web.tpl.env.get_template("etapas.html").render(  # noqa: E731
        etapas=etapas.ETAPAS, fim=etapas.FIM, nomes=etapas.NOME, por={k: [] for k in etapas.NOME}, vivas=[x], lista=[x], sel=x, e="",
        agora=AGORA, hoje=HOJE, rastreadas=1, no_radar=1, coleta=None, n_voce=1, receber=0, recebido=0, na_disputa=etapas._NA_DISPUTA,
        ganhou=etapas._GANHOU, request=SimpleNamespace(url=SimpleNamespace(path="/etapas"), query_params={}), saude_coleta=lambda: None)
    html = pagina()
    assert html.index("Precisa ir lá?") < html.index("Sim, antes de receber: treinamento") < html.index("Paga em 30 dias") < html.index("Vou disputar")
    x.update(ex=None, etapa="identificar", voce=False)
    assert "Vou disputar" not in pagina()
