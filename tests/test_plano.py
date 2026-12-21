"""Plano de ação (radar/plano.py): itens que se marcam sozinhos, nível de faturamento e próximo passo."""
from datetime import date

from radar import plano

HOJE = date(2026, 12, 21)


def _i(id, auto=None, espera=None):
    return dict(id=id, texto=id, quem="voce", auto=auto, espera=espera, link=None)


# plano de exemplo: o de verdade fica no banco
PLANO = dict(
    niveis=[dict(meta=1000, mistura=[1, 0], equipe=""), dict(meta=4000, mistura=[2, 0], equipe="")],
    fases=[dict(id="base", titulo="Base", sobre="", itens=[_i("fgts", ["doc", "FGTS"]), _i("contador"),
                                                             _i("balanco", ["doc", "^BALANCO"], "contador")]),
           dict(id="depois", titulo="Depois", sobre="", itens=[_i("cliente")]),
           dict(id="nivel-4000", nivel=4000, titulo="Nível 2", sobre="", itens=[_i("pregao", ["pregoes", 1])])])


def fatos(**k):
    return dict(dict(hoje=HOJE, docs=[], portais=[], fases=[], contratos=[]), **k)


def doc(nome, validade=None, obs=None, arquivo=False):
    return dict(nome=nome, validade=validade, obs=obs, arquivo=arquivo)


def contrato(valor, tipo="dispensa", inicio=date(2026, 1, 1), fim=None):
    return dict(valor_mensal=valor, tipo=tipo, inicio=inicio, fim=fim)


def test_documento_marca_sozinho_e_reabre_quando_vence():
    regra = ["doc", "FGTS"]
    nome = "Certificado de regularidade do FGTS (CRF)"
    assert plano.avaliar(regra, fatos(docs=[doc(nome, date(2027, 1, 19))]))[0]
    ok, obs = plano.avaliar(regra, fatos(docs=[doc(nome, date(2026, 12, 20))]))
    assert not ok and "venceu" in obs


def test_documento_que_falta_ou_esta_vazio_nao_conta():
    regra = ["doc", "^BALANCO"]
    nome = "Balanço patrimonial do último exercício"
    assert not plano.avaliar(regra, fatos(docs=[doc(nome, obs="Falta: balanço de abertura")]))[0]
    assert not plano.avaliar(regra, fatos(docs=[doc(nome)]))[0]
    assert plano.avaliar(regra, fatos(docs=[doc(nome, arquivo=True)]))[0]


def test_so_portal_pronto_conta():
    regra = ["portal", "Estado do Cear"]
    assert not plano.avaliar(regra, fatos(portais=[("Estado do Ceará (CRC / S2GPR)", "andamento")]))[0]
    assert plano.avaliar(regra, fatos(portais=[("Estado do Ceará (CRC / S2GPR)", "pronto")]))[0]


def test_desistir_nao_e_proposta_enviada():
    regra = ["fase", "proposta"]
    assert not plano.avaliar(regra, fatos(fases=["interesse", "desistiu"]))[0]
    assert plano.avaliar(regra, fatos(fases=["perdida"]))[0]
    assert not plano.avaliar(["fase", "homologada"], fatos(fases=["perdida"]))[0]


def test_nivel_e_o_que_falta():
    r = plano.montar(PLANO, fatos(), {})
    assert r["prox"]["meta"] == 1000 and r["falta"]["dispensas"] == 1
    assert [x["fase"]["id"] for x in r["trava"]] == ["base", "depois"]   # o nível 2 ainda não trava o 1
    r = plano.montar(PLANO, fatos(contratos=[contrato(2000, "pregao")]), {})
    assert r["prox"]["meta"] == 4000 and r["falta"]["valor"] == 2000 and r["niveis"][1]["pct"] == 33
    assert plano.montar(PLANO, fatos(contratos=[contrato(9000)]), {})["prox"] is None


def test_contrato_so_conta_dentro_da_vigencia():
    cs = [contrato(1, fim=date(2026, 12, 20)), contrato(2, inicio=date(2027, 1, 1)), contrato(3, fim=HOJE)]
    assert [c["valor_mensal"] for c in plano.ativos(cs, HOJE)] == [3]


def test_proximo_passo_pula_o_que_espera_terceiro():
    r = plano.montar(PLANO, fatos(docs=[doc("FGTS", arquivo=True)]), {"contador": HOJE})
    assert r["passo"]["id"] == "cliente" and r["atual"] == "depois"
    assert [i["id"] for i in r["esperando"]] == ["balanco"]


def test_sem_plano_no_banco_nao_quebra():
    r = plano.montar({"fases": [], "niveis": []}, fatos(), {})
    assert r["passo"] is None and r["prox"] is None
