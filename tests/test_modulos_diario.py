"""Quando uma licitação pede o módulo Diário oficial eletrônico (radar/modulos.py, REGRAS)."""
from radar import modulos

NOME = "Diário oficial eletrônico"


def pede(objeto, itens=""):
    return NOME in modulos.modulos_pedidos(objeto, itens)


def test_compras_reais_do_modulo():
    assert pede("Implantação, hospedagem e manutenção de sistema integrado de gerenciamento e publicação do Diário Oficial "
                "Eletrônico do Município (DOM)")  # Boa Viagem
    assert pede("Locação de software de gerenciamento e controle do site oficial da prefeitura, ouvidoria e diário")  # Tauá
    assert pede("Locação de sistemas de gerenciamento do site oficial", "Locação de Sistema de emissão e publicação do diário "
                "oficial municipal")  # Tianguá


def test_assessoria_e_anuncio_pago_nao_contam():
    assert not pede("Assessoria especializada para alimentação e publicação dos atos junto ao Diário Oficial do Município")  # Campos Sales
    assert not pede("Serviço de divulgação em jornal de grande circulação, DOE e DOU, com disponibilização de software",
                    "Publicação em Diário Oficial do Estado do Ceará - DOE/CE. | Publicação em Diário Oficial da União - DOU")
    assert not pede("Locação de sistema de folha, conforme aviso publicado. Diário Oficial do Município, edição 123")
