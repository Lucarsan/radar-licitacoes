"""Coluna Presencial da lista de oportunidades: só diz "Não" quando dá mesmo para fazer tudo remoto."""
from radar.exigencias import acertar_presenca, presencial


def _p(resposta, *momentos, frase="x"):
    return dict(resposta=resposta, frase=frase, momentos=[dict(momento=m, nivel=n, trecho=t) for m, n, t in momentos])


def test_sem_leitura_nunca_parece_remoto():
    assert presencial(None, False, "Dispensa")[0] == "ler"
    assert presencial(_p("nao_achei"), False, "Dispensa")[0] == "sem"
    assert presencial(_p("depende", ("treinamento", "depende", "")), False, "Dispensa")[0] == "sem"
    assert presencial(_p("nao_achei"), True, "Dispensa")[:2] == ("sem", "Sem resposta")


def test_remoto_talvez_e_sim():
    assert presencial(_p("nao"), True, "Dispensa")[:3] == ("nao", "Não", "tudo remoto")
    assert presencial(_p("nao", ("visita", "facultativa", "")), True)[0] == "nao"
    assert presencial(_p("depende", ("suporte", "depende", ""), ("preposto", "depende", "preposto no local da obra")), True)[:3] == ("depende", "Talvez", "suporte")
    sim = _p("sim", ("sessao", "obriga", ""), ("geral", "obriga", ""), ("suporte", "obriga", ""), ("treinamento", "depende", ""))
    assert presencial(sim, True)[:3] == ("sim", "Sim", "todo o serviço, disputa e mais 1")


def test_pregao_presencial_e_sempre_sim():
    assert presencial(None, False, "Pregão - Presencial")[:3] == ("sim", "Sim", "disputa")
    p = acertar_presenca(_p("depende", ("suporte", "depende", "")), "Pregão - Presencial")
    assert p["resposta"] == "sim" and "disputa" in p["frase"]
    assert presencial(_p("nao"), True, "Pregão - Eletrônico")[0] == "nao"


def test_representante_no_local():
    pede = ("preposto", "depende", "Manter preposto aceito pela Administração no local da obra ou do serviço")
    dispensa = ("preposto", "depende", "O Contratado não necessitará manter preposto da empresa no local da execução do objeto")
    assert presencial(_p("nao", pede), True)[:3] == ("depende", "Talvez", "representante no local")
    assert presencial(_p("nao", dispensa), True)[0] == "nao"
