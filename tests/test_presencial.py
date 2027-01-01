"""O que impede a LCC de entrar: só o que é exigido antes de ganhar, e equipe grande. Depois do contrato não impede."""
from radar.exigencias import analisar, para_entrar


def _p(resposta, *momentos, frase="x"):
    return dict(resposta=resposta, frase=frase, momentos=[dict(momento=m, nivel=n, trecho=t, pagina=1) for m, n, t in momentos])


def ve(*a, **k):
    r = para_entrar(*a, **k)
    return r["grau"], r["curto"]


def test_sem_leitura_nunca_parece_livre():
    assert ve(None, False, "Dispensa")[0] == "ler"
    assert ve(_p("nao_achei"), False, "Dispensa")[0] == "sem"
    assert ve(_p("depende", ("treinamento", "depende", "")), False, "Dispensa")[0] == "sem"
    assert ve(_p("nao_achei"), True, "Dispensa") == ("sem", "só tem o aviso")


def test_depois_do_contrato_nao_impede():
    assert ve(_p("nao"), True, "Dispensa") == ("nao", "tudo remoto")
    r = para_entrar(_p("sim", ("suporte", "obriga", ""), ("treinamento", "obriga", ""), ("geral", "obriga", "")), True, "Dispensa")
    assert (r["grau"], r["curto"]) == ("nao", "ir lá só se ganhar") and r["frase"].startswith("Só se ganhar: ")
    assert r["presenca"]["resposta"] == "nao"
    assert ve(_p("depende", ("suporte", "depende", "")), True, "Dispensa") == ("nao", "ir lá só se ganhar e chamarem")


def test_antes_de_ganhar_impede():
    r = para_entrar(_p("sim", ("visita", "obriga", ""), ("suporte", "obriga", "")), True, "Dispensa")
    assert (r["grau"], r["curto"]) == ("sim", "visita técnica obrigatória")
    assert r["frase"] == "Sim, antes de ganhar: visita técnica obrigatória. Depois do contrato: suporte"
    assert ve(_p("nao", ("visita", "facultativa", "")), True)[0] == "nao"
    assert ve(_p("sim", ("visita", "obriga", "")), True, km=20)[0] == "depende"   # perto de Fortaleza dá para ir


def test_pregao_presencial_impede_e_eletronico_nao():
    assert ve(None, False, "Pregão - Presencial") == ("sim", "disputa no local")
    assert ve(_p("depende", ("suporte", "depende", "")), True, "Pregão - Presencial")[0] == "sim"
    assert ve(_p("sim", ("sessao", "obriga", "")), True, "Pregão - Eletrônico")[0] == "nao"
    assert ve(_p("sim", ("sessao", "obriga", "")), True, "Dispensa") == ("sim", "disputa no local")


def test_demonstracao_pelo_lugar():
    poc = lambda onde, t="": dict(exige="sim", onde=onde, pagina=3, trecho=t, doc="TR", detalhes=[])  # noqa: E731
    assert ve(_p("nao"), True, "", "", poc("local")) == ("sim", "demonstração no local")
    assert ve(_p("nao"), True, "", "", poc("nao_diz"))[0] == "depende"
    assert ve(_p("nao"), True, "", "", poc("internet"))[0] == "nao"
    assert ve(_p("nao"), True, "", "", poc("local", "ocorrerá preferencialmente de forma presencial"))[0] == "depende"
    assert ve(_p("nao"), True, "", "", poc("local", "na sede da Prefeitura ou em ambiente virtual"))[0] == "depende"
    assert ve(_p("nao"), True, "", "", poc("local", "É facultado aos demais licitantes o acompanhamento presencial da Prova de Conceito"))[0] == "depende"


def test_edital_calado_usa_o_objeto():
    """Manutenção de avião saiu como "tudo remoto" porque o edital não usa a palavra presencial."""
    calado = _p("nao", frase="Não: a disputa é pela internet (pág. 1) e nada no edital pede presença")
    def o(obj):
        return ve(calado, True, "Dispensa", obj)
    assert o("Manutenção preventiva e corretiva, com peças, das aeronaves Baron 58") == ("nao", "ir lá só se ganhar")
    assert o("Locação de relógios de ponto com software") == ("nao", "ir lá só se ganhar e chamarem")
    assert o("Administração de benefícios de vale-refeição") == ("nao", "não fala em presença")
    assert o("Licença de uso de sistema de gestão em nuvem") == ("nao", "tudo remoto")


def _eq(*ts):
    return analisar([("TR", ["\n".join(ts)])], "SP")["equipe"]


def test_equipe():
    e = _eq("Equipe composta por, pelo menos, 10 (dez) técnicos previdenciários aptos a atuarem no processo de auditoria.")
    assert e["n"] == 10
    assert ve(_p("nao"), True, "", "", None, e) == ("sim", "equipe de 10 pessoas")
    assert ve(_p("nao"), True, "", "", None, dict(e, n=2))[0] == "depende"
    assert para_entrar(_p("nao"), True, "", "", None, e)["presenca"]["resposta"] == "nao"   # equipe não é viagem
    assert _eq("Serão contratados 368 Postos de Serviço-mês.", "Desenvolvimento por equipe alocada 16 profissionais simultâneos;")["n"] == 16
    assert _eq("O sistema deve permitir cadastrar equipe composta por no mínimo 5 técnicos.") is None
    assert _eq("A contratada deverá realizar treinamento para no mínimo 20 funcionários da Prefeitura.") is None
    marcado = "3.3 Serviço com dedicação exclusiva de mão de obra? () Sim (X) Não"
    condicao = "13.5. Em se tratando de serviços com dedicação exclusiva de mão de obra, serão aplicados os critérios da minuta."
    assert _eq(marcado) is None and _eq(condicao) is None
    assert ve(_p("nao"), True, "", "", None, dict(n=None, dedicada=True, trecho=marcado))[0] == "nao"
    assert _eq("A parcela dos profissionais será tratada como serviço contínuo com regime de dedicação exclusiva de mão de obra.")["dedicada"]
    assert _eq("Serviço sem dedicação exclusiva de mão de obra.") is None


def test_visita_e_base_na_regiao():
    d = analisar([("TR", ["a) Declaração do licitante de que visitou o local designado, com pleno conhecimento da área.\n"
                          "3.9 Serão admitidas propostas de empresas que possuam base operacional para atendimento do objeto localizadas em um raio de até 500 km da base da CONTRATANTE."])], "RS")
    assert {m["momento"] for m in d["presenca"]["momentos"] if m["nivel"] == "obriga"} == {"visita", "escritorio"}
    r = para_entrar(d["presenca"], True)
    assert {x["tipo"] for x in r["impede"]} == {"visita", "base"}


def test_pesquisa_de_precos_e_mapa_de_riscos_nao_exigem_nada():
    """Câmara de Guaramirim: a prova de conceito citada era a de outra cidade, na pesquisa de preços."""
    d = analisar([("TR", ["O sistema será locado em plataforma web pela contratada, com suporte pela internet."]),
                  ("3__PESQUISA_DE_PRECOS_RET.pdf", ["A homologação registra diligências e a licitante será convocada para prova de conceito presencial na sede da Prefeitura."]),
                  ("3.1__MAPA_DE_RISCOS.pdf", ["Questionamentos sobre exigências presenciais e ausência de prova de conceito serão tratados na sede da Câmara."])], "SC")
    assert d["poc"]["exige"] != "sim" and not [m for m in d["presenca"]["momentos"] if m["momento"] == "poc"]
