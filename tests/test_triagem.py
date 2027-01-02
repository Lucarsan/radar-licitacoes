"""Seções de Selecionadas (radar/triagem.py)."""
from datetime import date, datetime, timezone

from radar import triagem as T

FIM = datetime(2027, 1, 18, 8, 30)
LIDA = datetime(2027, 1, 2, 12, tzinfo=timezone.utc)
FALENCIA = ("Certidão negativa de falência e recuperação judicial", "Econômico-financeira")


def ver(pend=(), docs=(), descartar=False, atualizado=None):
    return T.montar((descartar, "", list(pend), LIDA), list(docs), FIM, atualizado)


def test_so_e_pronta_sem_nenhuma_pendencia():
    assert ver()["secao"] == "prontas"
    p = dict(texto="Cadastro no BNC", tipo="cadastro")
    assert ver([p])["secao"] == "pendencias" and ver([p])["linha"] == "Falta 1: Cadastro no BNC"
    assert ver([dict(p, feita=True)])["secao"] == "prontas"


def test_papel_fecha_quando_entra_no_cofre_valido_ate_a_disputa():
    p = [dict(texto="Certidão de falência", tipo="papel", doc="falência")]
    assert ver(p, [(*FALENCIA, None, False)])["secao"] == "pendencias"
    assert ver(p, [(*FALENCIA, date(2027, 1, 17), True)])["secao"] == "pendencias"
    assert ver(p, [(*FALENCIA, date(2027, 2, 17), True)])["secao"] == "prontas"
    assert ver([dict(p[0], ate="2027-02-28")], [(*FALENCIA, date(2027, 2, 17), True)])["secao"] == "pendencias"


def test_certidao_que_vence_antes_vira_pendencia_sozinha():
    fgts = lambda v: ("Certificado de regularidade do FGTS (CRF)", "Regularidade fiscal e trabalhista", v, True)  # noqa: E731
    assert ver(docs=[fgts(date(2027, 1, 19))])["secao"] == "prontas"
    assert ver(docs=[fgts(date(2027, 1, 17))])["abertas"][0]["texto"].endswith("(vence em 17/01)")


def test_edital_mexido_depois_da_analise_deixa_de_ser_pronta():
    assert ver(atualizado=datetime(2027, 1, 2, 8))["secao"] == "prontas"   # 12h UTC = 9h em Fortaleza
    assert ver(atualizado=datetime(2027, 1, 2, 10))["secao"] == "pendencias"


def test_descartar_e_sem_analise():
    assert ver([dict(texto="x", tipo="papel")], descartar=True)["secao"] == "descartar"
    assert T.montar(None, [], FIM, None)["secao"] == "analisar"


def test_papel_com_dia_marcado_nao_conta_mas_nao_deixa_100_por_cento():
    papeis = [dict(texto="Certidão de falência", tipo="papel", doc="falência", dia="2027-01-04"), dict(texto="Balanço registrado: com índices", tipo="papel", doc="balanço", dia="2027-01-04")]
    em = lambda dia, pend=papeis, docs=(): T.montar((False, "", pend, LIDA), list(docs), FIM, None, date(2027, 1, dia))  # noqa: E731
    t = em(4)
    assert (t["secao"], t["linha"], t["chega"]) == ("pendencias", "Quase pronta", "Chega segunda, 04/01: certidão de falência e balanço registrado")
    assert em(4, papeis + [dict(texto="Cadastro no BNC", tipo="cadastro")])["linha"] == "Falta 1: Cadastro no BNC"
    assert em(5)["linha"] == "Faltam 2: Certidão de falência; Balanço registrado" and not em(5)["esperando"]   # o dia passou e não chegou
    assert em(4, papeis[:1], [(*FALENCIA, date(2027, 2, 1), True)])["secao"] == "prontas"
    assert em(4, [dict(papeis[0], dia="2027-01-19")])["linha"].startswith("Falta 1")   # chegaria depois da disputa


def test_situacao_da_construcao():
    agora = datetime(2027, 1, 2, 15, tzinfo=timezone.utc)
    reg = lambda e, h=14, nota="": (e, nota, datetime(2027, 1, 2, h, tzinfo=timezone.utc))  # noqa: E731
    sis = dict(texto="Tela de saldo", tipo="sistema")
    em = lambda t, r=None: T.obra(t, r, agora)[0]  # noqa: E731
    vazia = T.montar(None, [], FIM, None)
    assert (em(vazia), em(vazia, reg("lendo")), em(vazia, reg("lendo", 11))) == ("fila", "lendo", "fila")   # leitura que caiu volta para a fila
    assert em(ver([sis])) == "falta" and T.obra(ver([sis]), reg("construindo", nota="1 de 3"), agora)[1] == "Construindo: 1 de 3"
    assert em(ver([dict(sis, feita=True)]), reg("construindo")) == "pronta"   # sai das pendências, ninguém precisa gravar
    assert em(ver()) == "nada" and em(ver([dict(texto="Pedir a lista", tipo="edital")])) == "edital"
    assert em(ver(atualizado=datetime(2027, 1, 2, 10))) == "fila" and em(ver([sis], descartar=True)) == "nada"
