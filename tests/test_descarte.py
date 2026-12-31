"""Motivo de descarte: o mesmo motivo escrito de outro jeito não vira um botão novo."""
from radar.web import _motivo_igual

USADOS = [("Exige presença física", 3), ("Valor baixo", 1)]


def test_mesmo_motivo_mantem_a_escrita():
    assert _motivo_igual("  exige  PRESENCA fisica ", USADOS) == "Exige presença física"
    assert _motivo_igual("prazo curto", USADOS) == "Prazo curto"
    assert _motivo_igual("   ", USADOS) is None
