"""Quando uma licitação pede o módulo Apuração de custos, e o catálogo com o módulo novo."""
from radar import modulos

MOD = "Apuração de custos"


def test_pede_apuracao_de_custos():
    assert MOD in modulos.modulos_pedidos("Solução tecnológica no modelo SaaS que automatize modelo conceitual de custos")  # Água Branca-AL
    assert MOD in modulos.modulos_pedidos("Software de gestão de custos do setor público")


def test_custo_que_e_da_propria_compra_nao_conta():
    assert MOD not in modulos.modulos_pedidos("Sistema de almoxarifado com controle por centro de custo")
    assert MOD not in modulos.modulos_pedidos("Software para elaboração de planilha de custos e formação de preços")


def test_catalogo_tem_o_modulo_com_regra():
    dados, _ = modulos._arquivo()
    nomes = [m["modulo"] for m in dados["modulos"]]
    assert set(modulos.REGRAS) == set(nomes) - {modulos.GERAL}
    assert len([r for r in dados["requisitos"] if r[0] == MOD]) == 16
