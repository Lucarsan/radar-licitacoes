"""Contratos ganhos (radar/ganhas.py): em que mês cada valor entra e se está recebido, atrasado ou previsto."""
from datetime import date

from radar import ganhas

HOJE = date(2027, 4, 10)


def contrato(**k):
    return dict(dict(compra_id="1", inicio=date(2027, 1, 1), fim=date(2027, 12, 31), cobranca="mensal", valor_mensal=1000,
                     valor_nota=None, dias_pagamento=30, entregue_em=date(2027, 1, 1)), **k)


def nota(periodo, vence, recebida=None):
    return dict(periodo=periodo, numero="7", valor=1000, vence_em=vence, recebida_em=recebida)


NOTAS = [nota(date(2027, 1, 1), date(2027, 3, 3), date(2027, 3, 5)), nota(date(2027, 2, 1), date(2027, 4, 1))]


def test_cada_mes_de_servico_conta_uma_vez_so():
    v = ganhas.lancamentos(contrato(), NOTAS, HOJE)
    assert len(v) == 12 and sum(x["valor"] for x in v) == 12000
    assert [x["tipo"] for x in v[:3]] == ["recebido", "atrasado", "previsto"]
    # março já podia ter nota e não tem: conta 30 dias a partir de hoje, não no passado
    assert v[2]["quando"] == date(2027, 5, 10)


def test_sem_entrega_o_previsto_nao_comeca_no_passado():
    v = ganhas.lancamentos(contrato(entregue_em=None), [], HOJE)
    assert v[0]["quando"] == date(2027, 6, 10) and all(x["tipo"] == "previsto" for x in v)
    assert ganhas.lancamentos(contrato(entregue_em=None, inicio=date(2027, 5, 1)), [], HOJE)[0]["quando"] == date(2027, 7, 1)


def test_um_pagamento_por_mes_sem_mes_dobrado():
    c = contrato(entregue_em=None, inicio=date(2027, 5, 1), fim=date(2028, 4, 30))
    c["lancs"] = ganhas.lancamentos(c, [], HOJE)
    assert [x["total"] for x in ganhas.meses([c], HOJE, date(2027, 7, 1))[0]] == [1000] * 12


def test_nota_unica():
    v = ganhas.lancamentos(contrato(cobranca="unica", valor_nota=9000, valor_mensal=750), [], HOJE)
    assert [(x["valor"], x["quando"]) for x in v] == [(9000, date(2027, 5, 10))]


def test_anotado_a_mao_nao_inventa_atraso():
    v = ganhas.lancamentos(contrato(compra_id=None, entregue_em=None, fim=None), [], HOJE)
    assert v[0]["quando"] >= HOJE and {x["tipo"] for x in v} == {"previsto"}


def test_meses_e_situacao():
    c = contrato()
    c["lancs"] = ganhas.lancamentos(c, NOTAS, HOJE)
    linhas, _, ultimo = ganhas.meses([c], HOJE)
    assert linhas[0]["mes"] == date(2027, 3, 1) and linhas[0]["recebido"] == 1000 and linhas[1]["atrasado"] == 1000
    assert linhas[1]["este"] and len(linhas) == 12 and ultimo == date(2028, 2, 1)
    n, p = ganhas.situacao(c, NOTAS, c["lancs"], HOJE)
    assert n == ("Emitir a nota", "cobra") and p == (("atrasado", 1000, date(2027, 4, 1)), "cobra")


def _pagina(**k):
    from types import SimpleNamespace

    from radar import web
    d = dict(dict(contratos=[], espera=[], disputa=0, linhas=[], mensal=0, neste_mes=0, atrasado=0, recebido=0), **k)
    return web.tpl.env.get_template("ganhas.html").render(
        d=d, antes=None, depois=None, request=SimpleNamespace(url=SimpleNamespace(path="/ganhas"), query_params={}), saude_coleta=lambda: None)


def test_pagina_vazia_e_com_contrato():
    assert "ainda não ganhou nenhuma" in _pagina() and "Mês a mês" not in _pagina()
    c = dict(contrato(), titulo="Site oficial", quem="Câmara de Teste", quando="vigor", recebido=1000, falta=11000)
    c["lancs"] = ganhas.lancamentos(c, NOTAS, HOJE)
    c["nota"], c["pagamento"] = ganhas.situacao(c, NOTAS, c["lancs"], HOJE)
    html = _pagina(contratos=[c], linhas=ganhas.meses([c], HOJE)[0])
    assert "R$ 1.000,00 em atraso desde 01/04/2027" in html and "ainda não ganhou nenhuma" not in html
