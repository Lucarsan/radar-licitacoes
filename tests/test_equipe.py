"""Equipe (radar/equipe.py): com qual agente está cada ficha e o que o Fiscal aponta."""
from datetime import date, datetime

from radar import equipe, etapas

HOJE = date(2027, 1, 2)


def ficha(etapa, **k):
    return dict(dict(etapa=etapa, fase="interesse", docs_faltam=[], cob=None, voce=True, dias=0, titulo="Ponto", quem="Câmara",
                     link_etapa="/etapas?id=1#sel"), **k)


def test_toda_etapa_do_caminho_tem_dono():
    for e in etapas.ORDEM[2:]:
        assert equipe.com_quem(ficha(e)) in equipe.NOMES
    assert equipe.com_quem(ficha("fora")) is None and equipe.com_quem(ficha("concluida")) is None


def test_participar_passa_de_documentos_para_proposta_e_disputa():
    assert equipe.com_quem(ficha("participar", docs_faltam=["falência"])) == "documentos"
    assert equipe.com_quem(ficha("participar")) == "proposta"
    assert equipe.com_quem(ficha("participar", fase="proposta", docs_faltam=["falência"])) == "disputa"


def test_receber_so_fica_com_a_cobranca_se_ha_nota_aberta():
    assert equipe.com_quem(ficha("receber", cob=dict(abertas=[1]))) == "cobranca"
    assert equipe.com_quem(ficha("receber", cob=dict(abertas=[]))) == "contrato"


def test_fiscal():
    doc = lambda d: dict(titulo="Vence: certidão federal", quando=datetime(2027, 1, d))  # noqa: E731
    assert equipe.fiscal([ficha("apontar", dias=6), ficha("apontar", dias=30, voce=False)], [doc(18)], "aviso", HOJE) == []
    achou = [t for t, _ in equipe.fiscal([ficha("apontar", dias=7)], [doc(1), doc(2), doc(17)], "erro", HOJE)]
    assert achou == ["A busca de licitações novas está com problema.", "Certidão federal: venceu em 01/01/2027.",
                     "Certidão federal: vence em 02/01/2027.", "Certidão federal: vence em 17/01/2027.",
                     "Ponto, Câmara: parada há 7 dias esperando você."]


def test_agente_a_criar_nao_diz_que_ja_faz():
    for _, lista in equipe.AREAS:
        for _, nome, estado, faz, falta, _ in lista:
            assert estado in equipe.ESTADOS and bool(faz) == (estado != "criar") and bool(falta) == (estado != "funciona"), nome
