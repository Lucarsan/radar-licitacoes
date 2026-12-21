"""Painel de portais (radar/portais.py): situação de cada documento pedido por um portal."""
from datetime import date

from radar import portais

HOJE = date(2026, 12, 21)


def doc(**k):
    base = dict(falta=False, enviado_em=None, validade=None, validade_enviada=None)
    return base | k


def test_falta_tirar_vem_antes_de_tudo():
    assert portais.estado_doc(doc(falta=True), HOJE) == "tirar"


def test_tem_no_cofre_mas_nao_enviou():
    assert portais.estado_doc(doc(validade=date(2027, 6, 19)), HOJE) == "enviar"


def test_enviado_valido_e_vencendo():
    env = date(2026, 12, 21)
    assert portais.estado_doc(doc(enviado_em=env, validade=date(2027, 6, 19), validade_enviada=date(2027, 6, 19)), HOJE) == "ok"
    assert portais.estado_doc(doc(enviado_em=env, validade=date(2027, 1, 2), validade_enviada=date(2027, 1, 2)), HOJE) == "vence"


def test_renovou_no_cofre_pede_reenvio():
    # FGTS: no portal vence 19/01, no cofre já tem o novo até 18/02
    d = doc(enviado_em=date(2026, 12, 21), validade_enviada=date(2027, 1, 19), validade=date(2027, 2, 18))
    assert portais.estado_doc(d, HOJE) == "renovado"


def test_vencido_no_portal():
    d = doc(enviado_em=date(2026, 6, 1), validade_enviada=date(2026, 12, 1), validade=date(2026, 12, 1))
    assert portais.estado_doc(d, HOJE) == "vencido"


def test_resumo_e_falta_tirar():
    r = portais.resumo([doc(falta=True), doc(), doc(enviado_em=HOJE)], HOJE)
    assert (r["pede"], r["enviados"], r["tirar"], r["enviar"]) == (3, 1, 1, 1)
    assert portais.falta_tirar("Falta: SEFAZ-CE", False, None)
    assert not portais.falta_tirar("LCC: certidão 2026/688659", False, None)
    assert not portais.falta_tirar("Falta: reemitir", True, None)


def test_padrao_so_usa_documentos_do_cofre_e_nunca_senha():
    from radar import db
    nomes = {n for _, n in db.DOCS_PADRAO} | {"Certidão simplificada da JUCEC (prova de ME)"}
    for p in portais.PADRAO:
        assert set(p["pede"]) <= nomes, p["nome"]
        assert set(p["enviados"]) <= set(p["pede"]), p["nome"]
        assert "senha" not in (p.get("login") or "").lower()
