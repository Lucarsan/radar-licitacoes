"""Calendário (radar/calendario.py): prazos com data, dependentes, avisos e certidões."""
from datetime import date, datetime, timedelta

from radar import calendario as cal

AGORA = datetime(2026, 12, 31, 17, 0)
FIM = datetime(2027, 1, 7, 8, 0)
EDITAL = dict(lances=dict(inicio="8h", fim="14h", pagina=1), sem_prorrogar=dict(pagina=5), assinar=dict(dias=2, uteis=True, pagina=9),
              ate_dia=dict(dia="2027-01-12", pagina=23), ajustada=dict(horas=2, pagina=7))


def lic(**k):
    return dict(dict(id="1", fase="interesse", encerramento=FIM, modalidade_id=8, disputa="Dispensa Com Disputa", d=EDITAL,
                     pagamento=[dict(prazo="10 dias úteis", pagina=28)], contrato=None, cob=None, notas=[], manuais=[], marcos={},
                     perguntado=None, esperando=False), **k)


def ver(agora=AGORA, **k):
    com, sem = cal.eventos(lic(**k), agora)
    return {v["chave"]: v for v in com}, {v["chave"]: v for v in sem}


def test_dispensa_com_lances():
    com, sem = ver()
    assert com["proposta"]["quando"] == FIM and com["lances"]["ate"] == datetime(2027, 1, 7, 14, 0)
    assert com["entrega"]["se_ganhar"] and com["entrega"]["dia_todo"]
    assert "perguntar" not in com                      # dispensa: sem prazo no edital, não inventa
    assert set(sem) == {"assinar", "ajustada", "pagamento"}
    assert "2 dias úteis depois da convocação" in sem["assinar"]["texto"]
    assert sem["assinar"]["pergunta"] is None          # antes da disputa não há o que informar


def test_lances_sem_dia_certo_ficam_sem_data():
    com, sem = ver(encerramento=datetime(2027, 1, 7, 18, 0))
    assert "lances" not in com and "Confira o dia" in sem["lances"]["texto"]


def test_pregao_tem_prazo_de_pergunta_da_lei():
    com, _ = ver(modalidade_id=6, disputa="Aberto", d={})
    assert com["perguntar"]["quando"].date() == date(2027, 1, 4) and com["lances"]["quando"] == FIM
    assert ver(modalidade_id=6, d={}, perguntado=date(2026, 12, 30))[0]["perguntar"]["feito"]


def test_convocacao_vira_data():
    agora = datetime(2027, 1, 8, 9, 0)
    assert ver(agora, fase="proposta")[1]["assinar"]["pergunta"]
    com, sem = ver(agora, fase="homologada", marcos=dict(assinar=(datetime(2027, 1, 8), False)))
    assert com["assinar"]["quando"].date() == date(2027, 1, 12) and "assinar" not in sem   # sexta + 2 dias úteis
    assert not com["assinar"]["cobra"] and "proposta" not in com and not com["entrega"]["se_ganhar"]
    assert ver(datetime(2027, 1, 13, 9, 0), fase="homologada", marcos=dict(assinar=(datetime(2027, 1, 8), False)))[0]["assinar"]["cobra"]


def test_contrato_nota_e_pagamento():
    c = dict(entregue_em=date(2027, 1, 15), inicio=date(2027, 1, 12))
    nota = dict(id=3, numero="7", valor=1500, vence_em=date(2027, 3, 1), recebida_em=None)
    com, sem = ver(datetime(2027, 3, 2, 9, 0), fase="entregue", contrato=c, cob=dict(emitir=[], proxima=date(2027, 3, 15)), notas=[nota])
    assert com["receber:3"]["cobra"] and com["nota:2027-03-15"]["quando"].date() == date(2027, 3, 15)
    assert not sem and "entrega" not in com


def _pend(agora, **k):
    com, _ = cal.eventos(lic(**k), agora)
    return [m for _, m, _ in cal.pendentes([dict(v, decidida=True) for v in com], agora)]


def test_avisos():
    assert _pend(AGORA) == []
    assert [m[-3:] for m in _pend(FIM - timedelta(hours=23))] == ["24h", "24h"]
    # proposta mandada: o envio não avisa mais, os lances sim
    assert [m.split("|")[0] for m in _pend(FIM - timedelta(hours=1), fase="proposta")] == ["lances"]
    assert _pend(datetime(2027, 1, 7, 12, 30), fase="proposta") == ["lances|fim:2027-01-07T14:00|2h"]


def test_semanas_do_mes():
    v = dict(quando=FIM)
    dias = [d for s in cal.mes(2027, 1, [v], AGORA.date()) for d in s]
    assert dias[0]["dia"] == date(2026, 12, 28) and dias[3]["hoje"] and [d["dia"].day for d in dias if d["evs"]] == [7]


def test_dia_recomendado_para_mandar():
    com, _ = ver()
    assert com["enviar"]["quando"].date() == date(2027, 1, 6) and com["enviar"]["dia_todo"] and com["proposta"]["quando"] == FIM
    assert ver(encerramento=datetime(2027, 1, 11, 8, 0))[0]["enviar"]["quando"].date() == date(2027, 1, 8)   # segunda: sexta antes
    assert "enviar" not in ver(fase="proposta")[0] and "enviar" not in ver(fase=None)[0]
    assert not ver(datetime(2027, 1, 7, 7, 0))[0]["enviar"]["cobra"]   # passou do recomendado, o prazo do edital segue valendo


def test_check_em_cada_item():
    com, _ = cal.eventos(lic(modalidade_id=6, disputa="Aberto", d={}, perguntado=None, notas=[dict(id=3, numero="7", valor=1, vence_em=date(2026, 12, 1), recebida_em=None)],
                             manuais=[(9, "Ligar", datetime(2026, 12, 30, 9), False)]), AGORA)
    evs = {v["chave"]: v for v in cal.aplicar(com, {("1", "perguntar", date(2027, 1, 4)), ("1", "lances", date(2027, 1, 6))}, {"1": "interesse"})}
    assert all(v["marca"] for v in evs.values())                       # todo item aberto tem check
    assert evs["perguntar"]["feito"] and not evs["lances"]["feito"]     # marcado no dia antigo: a data mudou, volta aberto
    assert (evs["proposta"]["marca"], evs["receber:3"]["marca"], evs["manual:9"]["marca"]) == ("proposta", "receber", "manual")


def test_o_que_ja_foi_resolvido_por_outro_caminho_nao_se_desmarca():
    for fase, marca in (("proposta", "proposta"), ("sessao", None)):
        com, _ = cal.eventos(lic(fase=fase), AGORA)
        v = next(v for v in cal.aplicar(com, set(), {"1": fase}) if v["chave"] == "proposta")
        assert v["feito"] and v["marca"] == marca
