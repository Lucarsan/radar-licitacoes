"""Quando uma licitação pede o módulo Auxílio escolar, e o catálogo com o módulo novo."""
from radar import modulos

MOD = "Auxílio escolar (material e uniforme)"


def test_pede_auxilio_escolar():
    assert modulos.modulos_pedidos("Solução tecnológica integrada, mediante plataforma web e aplicativo, destinada à gestão do Programa de Auxílio "
                                   "Uniforme e Materiais Escolares do Município de Mondaí/SC") == [MOD]
    assert modulos.modulos_pedidos("Licença de uso (SaaS) de sistema destinado à prestação de contas da concessão de auxílio para aquisição de materiais "
                                   "escolares e uniformes escolares aos alunos da Rede Municipal de Ensino de Medianeira/PR") == [MOD]
    assert MOD in modulos.modulos_pedidos("Sistema de cartão material escolar para os alunos da rede")


def test_o_que_nao_e_auxilio():
    assert MOD not in modulos.modulos_pedidos("Software de gestão escolar com controle de uniformes e material escolar")
    assert MOD not in modulos.modulos_pedidos("Sistema de concessão de benefícios eventuais da assistência social")
    assert MOD not in modulos.modulos_pedidos("Software de controle de estoque de material de expediente")


def test_catalogo_tem_o_modulo():
    dados, _ = modulos._arquivo()
    assert MOD in [m["modulo"] for m in dados["modulos"]]
    assert len([r for r in dados["requisitos"] if r[0] == MOD]) == 28
