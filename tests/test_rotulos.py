"""Nomes curtos do mapa, da lista e da página da licitação, com objetos reais de dezembro de 2026."""
import pytest

from radar import modulos, rotulos


@pytest.mark.parametrize("orgao, unidade, municipio, curto", [
    ("MUNICIPIO DE AQUIRAZ - CAMARA MUNICIPAL", "CÂMARA MUNICIPAL DE AQUIRAZ", "Aquiraz", "Câmara de Aquiraz"),
    ("MUNICIPIO DE ICO", "Icó", "Icó", "Prefeitura de Icó"),
    ("CEARA ASSEMBLEIA LEGISLATIVA", "ASSEMBLEIA LEGISLATIVA DO ESTADO DO CEARÁ", "Fortaleza", "Assembleia Legislativa"),
    ("ESTADO DO CEARA", "GOVERNO DO ESTADO DO CEARÁ", "Fortaleza", "Governo do Estado"),
])
def test_orgao(orgao, unidade, municipio, curto):
    assert rotulos.orgao(orgao, unidade, municipio) == curto


@pytest.mark.parametrize("objeto, titulo", [
    ("IMPLANTAÇÃO, LICENCIAMENTO E OPERAÇÃO DE SISTEMA DE DISPAROS DE MENSAGENS PERSONALIZADAS POR WHATSAPP, COM "
     "INFRAESTRUTURA INCLUÍDA", "Sistema de disparos de mensagens personalizadas por WhatsApp"),
    ("Contratação de solução informatizada para a gestão tributária municipal e de sistema de gestão do Cadastro Territorial "
     "Multifinalitário", "Administração tributária e cadastro imobiliário"),
    ("Contratação para o fornecimento de serviços para implantação de sistema de ponto computacional customizável, baseado em "
     "plataforma web de gestão de pessoas para o controle de frequência", "Ponto eletrônico"),
    ("Prestação dos serviços de EMPRESA ESPECIALIZADA PARA O FORNECIMENTO DE SOLUÇÃO INTEGRADA DE GESTÃO CORPORATIVA (ERP), "
     "NO MODELO SAAS, INCLUINDO LICENCIAMENTO DE USO", "Gestão corporativa"),
])
def test_titulo(objeto, titulo):
    assert rotulos.compra(objeto, modulos.modulos_pedidos(objeto)) == titulo


def test_objeto_vazio():
    assert rotulos.compra(None) == "Sem descrição"


def test_muitos_sistemas():
    assert rotulos.compra("x", ["Patrimônio", "Folha de pagamento / RH", "Ponto eletrônico / frequência", "NFS-e"]) == \
        "Patrimônio, Folha de pagamento e mais 2 sistemas"
