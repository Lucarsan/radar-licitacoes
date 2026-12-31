"""Resposta do órgão ao e-mail de dúvidas: o que o radar mostra e quando cobra."""
from datetime import datetime

from radar import respostas as R

FIM = datetime(2027, 1, 7, 8)


def email(**k):
    return dict(dict(estado="esperando", enviado_em=datetime(2026, 12, 31, 16, 38), respondido_em=None, visto_em=None, resumo=None), **k)


def test_espera_e_cobra_dois_dias_uteis_antes():
    assert R.avaliar(email(), FIM, datetime(2027, 1, 4, 9))[0] == "esperando"
    tom, frase, voce = R.avaliar(email(), FIM, datetime(2027, 1, 5, 9))
    assert tom == "atrasado" and voce and "07/01" in frase
    assert R.avaliar(email(), FIM, datetime(2027, 1, 8, 9))[0] == "esperando"   # depois da disputa não adianta cobrar


def test_resposta_pede_acao_ate_ser_vista():
    r = email(estado="respondido", respondido_em=datetime(2027, 1, 4, 10), resumo="O teto é R$ 18.000.")
    assert R.avaliar(r, FIM, datetime(2027, 1, 5, 9)) == ("respondido", "O órgão respondeu em 04/01.", True)
    assert R.avaliar(dict(r, visto_em=datetime(2027, 1, 4, 11)), FIM, datetime(2027, 1, 5, 9))[2] is False
    assert R.avaliar(email(estado="voltou"), FIM, datetime(2027, 1, 4, 9))[0] == "voltou"


def test_recado_entra_na_frente_do_passo():
    e = dict(tom="respondido", frase="O órgão respondeu em 04/01.", resumo="O teto é R$ 18.000.", voce=True)
    assert R.no_passo([e], "Mandar a proposta.", False) == ("O órgão respondeu em 04/01. O teto é R$ 18.000. Mandar a proposta.", True)
    assert R.no_passo([dict(e, voce=False)], "Mandar a proposta.", False) == ("Mandar a proposta.", False)
    assert R.no_passo([], "x", True) == ("x", True)
