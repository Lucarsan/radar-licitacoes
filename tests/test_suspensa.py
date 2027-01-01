"""Suspensa no PNCP (STJ, 30/12/2026): o prazo antigo continua publicado lá, mas não vale mais e não pode aparecer como prazo."""
from datetime import timedelta

from radar import coletor, db, etapas, pncp, vencer
from test_calendario import ver
from test_etapas import AGORA, lic, onde


def test_parada():
    assert [db.parada(s) for s in ("Suspensa", "Revogada", "Anulada", "Divulgada no PNCP", None)] == ["suspensa", "revogada", "anulada", "", ""]


def test_etapa_fica_onde_estava_e_nao_cobra():
    assert onde(situacao="Suspensa") == ("apontar", False)
    assert onde(situacao="Suspensa", fase="interesse") == ("participar", False)
    assert "ainda não deu data nova" in etapas.avaliar(lic(situacao="Suspensa"), AGORA)[2]
    # o prazo antigo passou: a selecionada não cai fora por isso
    assert onde(situacao="Suspensa", encerramento=AGORA - timedelta(days=5)) == ("apontar", False)
    assert onde(situacao="Suspensa", descartada=True) == ("fora", False)
    assert onde(situacao="Suspensa", fase="homologada")[0] == "entregar"


def test_calendario_sem_data_falsa():
    com, _ = ver(encerramento=None)
    assert not {"proposta", "lances", "enviar", "perguntar"} & set(com)


def test_como_vencer_sem_data():
    for c in (dict(modalidade_id=6, disputa="Aberto-Fechado"), dict(modalidade_id=8, disputa="Dispensa Com Disputa")):
        assert "ainda vai marcar a data" in vencer._lances(dict(c, encerramento=None), {})[1]


def test_releitura_guarda_so_a_mesma_compra(monkeypatch):
    class Conn:
        def execute(self, sql, args):
            return self

        def fetchall(self):
            return [("1-1-000001/2026", "1", 2026, 1), ("2-1-000002/2026", "2", 2026, 2), ("3-1-000003/2026", "3", 2026, 3)]

        def commit(self):
            pass

    def compra(cnpj, ano, seq, tentativas):
        if cnpj == "2":
            raise RuntimeError("limite")
        return dict(numeroControlePNCP="1-1-000001/2026", situacaoCompraNome="Revogada") if cnpj == "1" else None
    gravadas = []
    monkeypatch.setattr(pncp, "compra", compra)
    monkeypatch.setattr(coletor, "gravar_compras", lambda conn, lista: gravadas.extend(lista))
    assert coletor.reler_paradas(Conn()) == (1, 3) and [c["situacaoCompraNome"] for c in gravadas] == ["Revogada"]
