"""Quando uma licitação pede o módulo Dispensa eletrônica (radar/modulos.py, REGRAS)."""
import re

from radar import modulos
from radar.normaliza import norm

RX = re.compile(modulos.REGRAS["Dispensa eletrônica (plataforma de disputa)"])


def pede(texto):
    return bool(RX.search(norm(texto)))


def test_compras_reais_do_modulo():
    assert pede("Plataforma web para realização de dispensa eletrônica com e sem disputa")  # Acaraú
    assert pede("SISTEMA DE DISPENSA ELETONICA COM E SEM DISPUTA")  # Quixeré, erro de digitação do aviso
    assert pede("Subscrição uso software contratação direta")  # Itaiçaba
    assert pede("Licença de uso de sistemas informatizados (software) de contratação direta")  # Ubajara


def test_modalidade_da_propria_compra_nao_conta():
    assert not pede("Pregão eletrônico para contratação de empresa para implantação de plataforma de georreferenciamento")
    assert not pede("Aviso de dispensa eletrônica nº 12/2026 para locação de sistema de folha")
