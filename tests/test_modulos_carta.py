"""Quando uma licitação pede o módulo Carta de serviços (radar/modulos.py, REGRAS)."""
import re

from radar import modulos
from radar.normaliza import norm

RX = re.compile(modulos.REGRAS["Carta de serviços"])


def pede(texto):
    return bool(RX.search(norm(texto)))


def test_compras_reais_do_modulo():
    assert pede("Site oficial, e-mails institucionais e carta de serviços")  # Morada Nova
    assert pede("Software de gerenciamento do site oficial, carta de serviço e diário oficial")  # Tauá, no singular
    assert pede("Plataforma digital Balcão da Cidadania (web + app)")  # Limoeiro do Norte
    assert pede("Licença de uso de sistema de pesquisa de satisfação com tablet e totem")  # Iracema
    assert pede("Indicadores relacionados à qualidade do atendimento prestado ao cidadão")  # Jucás


def test_avaliacao_que_nao_e_do_cidadao_nao_conta():
    assert not pede("Sistema de avaliação com correção de gabaritos em larga escala")  # Ubajara, escolar
    assert not pede("Software para monitoramento, análise e avaliações de metas e indicadores de saúde")  # Acopiara
    assert not pede("Contratação de serviços de folha de pagamento")
