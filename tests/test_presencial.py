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


def test_edital_calado_nao_e_tudo_remoto():
    """Manutenção de avião (Polícia Civil do RS) saiu como "Não, tudo remoto" porque o edital não usa a palavra presencial."""
    calado = _p("nao", frase="Não: a disputa é pela internet (pág. 1) e nada no edital pede presença")
    def ve(obj, p=calado):
        return presencial(p, True, "Dispensa", obj)[:3]
    assert ve("Manutenção preventiva e corretiva, com peças, das aeronaves Baron 58") == ("sim", "Sim", "o serviço é no local")
    assert ve("Locação de relógios de ponto com software") == ("depende", "Talvez", "tem equipamento")
    assert ve("Administração de benefícios de vale-refeição") == ("sem", "Sem resposta", "o edital não diz")
    assert ve("Licença de uso de sistema de gestão em nuvem") == ("nao", "Não", "tudo remoto")
    assert ve("Recadastramento imobiliário do município", _p("nao", frase="Não: o edital aceita o serviço à distância"))[0] == "sim"


def test_visita_e_base_na_regiao():
    from radar.exigencias import analisar
    d = analisar([("TR", ["a) Declaração do licitante de que visitou o local designado, com pleno conhecimento da área.\n"
                          "3.9 Serão admitidas propostas de empresas que possuam base operacional para atendimento do objeto localizadas em um raio de até 500 km da base da CONTRATANTE."])], "RS")
    assert {m["momento"] for m in d["presenca"]["momentos"] if m["nivel"] == "obriga"} == {"visita", "escritorio"}
