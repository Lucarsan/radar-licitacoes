"""Garimpo (radar/garimpo.py): quando a rodada deixou de acontecer."""
from datetime import datetime

from radar import garimpo


def test_rodada_esperada_no_fim_de_semana_so_a_da_noite():
    assert garimpo.esperada(datetime(2027, 1, 4, 9)) == datetime(2027, 1, 3, 20)    # segunda 9h: a das 8h ainda tem prazo
    assert garimpo.esperada(datetime(2027, 1, 4, 10)) == datetime(2027, 1, 4, 8)
    assert garimpo.esperada(datetime(2027, 1, 3, 15)) == datetime(2027, 1, 2, 20)   # domingo
    assert garimpo.esperada(datetime(2027, 1, 5, 1)) == datetime(2027, 1, 4, 20)


def test_atrasado():
    agora = datetime(2027, 1, 4, 17)
    assert garimpo.atrasado(datetime(2027, 1, 4, 8, 20), agora) and not garimpo.atrasado(datetime(2027, 1, 4, 14, 5), agora)
    assert not garimpo.atrasado(None, agora)
