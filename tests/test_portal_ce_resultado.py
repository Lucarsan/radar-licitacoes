from radar import portal_ce


def _pagina(status, cab, linha):
    cel = lambda xs: "".join(f"<td>{x}</td>" for x in xs)
    return (f"<table><tr><td>Status da Cotação</td><td>{status}</td></tr></table>"
            f"<h3>Itens</h3><table><tr>{cel(cab)}</tr><tr>{cel(linha)}</tr></table><a>Visualizar Propostas</a>")


def test_finalizada_com_vencedor():
    # cotação CEART NFC-e/TEF (CoEP 2025/33981): o PNCP mostra "Em andamento", o Licitaweb mostra o vencedor
    h = _pagina("Finalizada",
                ["Item", "Descrição do Item", "Fornecedor", "Qtde.", "Valor unit. estimado", "Valor Total Estimado",
                 "Melhor Lance", "Total Melhor Lance"],
                ["1", "LICENCA DE USO DE SOFTWARE", "LICENCA DE USO DE SOFTWARE", "Und. Forn.:", "Serviço:", "SIM",
                 "Vencedor: EMPRESA EXEMPLO", "1,0000", "35.460,0000", "35.460,00", "24.000,0000", "24.000,0000"])
    status, venc = portal_ce.ler_resultado(h)
    assert status == "Finalizada"
    assert venc == [(1, "EMPRESA EXEMPLO", 1.0, 24000.0, 24000.0)]


def test_deserta():
    h = _pagina("Deserta", ["Item", "Descrição do Item", "Fornecedor", "Qtde.", "Melhor Lance", "Total Melhor Lance"],
                ["1", "RENOVACAO DE LICENCAS", "RENOVACAO DE LICENCAS", "Und. Forn.:", "Serviço:", "SIM",
                 "1,0000", "0,0000", "0,0000"])
    status, venc = portal_ce.ler_resultado(h)
    assert status == "Deserta" and venc == []
    assert status.lower().startswith(portal_ce.FINAL_SEM_VENCEDOR)


def test_manutencao_nao_e_bloqueio():
    """01/01/2027: o portal do Estado respondia 403 com a página "SISTEMA EM MANUTENÇÃO!"."""
    from types import SimpleNamespace

    import pytest

    def erro():
        raise RuntimeError("403")
    with pytest.raises(portal_ce.Manutencao):
        portal_ce._conferir(SimpleNamespace(text="S2GPR SISTEMA EM MANUTEN&#199;&#195;O!", raise_for_status=erro))
    with pytest.raises(RuntimeError, match="403"):
        portal_ce._conferir(SimpleNamespace(text="Forbidden", raise_for_status=erro))
