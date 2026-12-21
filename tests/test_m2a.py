"""Leitura da M2A Compras (radar/m2a.py) com páginas reais salvas em 21/12/2026. Rodar: python -m pytest tests"""
import gzip
from datetime import datetime
from pathlib import Path

from radar import duplicadas, m2a

DADOS = Path(__file__).parent / "dados"


def _ler(nome):
    return gzip.open(DADOS / nome, "rt").read()


def test_lista():
    lista = m2a.ler_lista(_ler("m2a_lista.html.gz"))
    assert len(lista) == 8
    ce = [c for c in lista if c["uf"] == "CE"]
    assert len(ce) == 7  # uma é do Maranhão
    pind = next(c for c in lista if c["municipio"] == "Pindoretama")
    assert pind["orgao"] == "Câmara Municipal de Pindoretama"
    assert pind["modalidade"] == "Dispensa Eletrônica" and m2a._modalidade(pind["modalidade"]) == 8
    assert pind["situacao"] == "Recebendo propostas"
    assert pind["link"].startswith("https://compras.m2atecnologia.com.br/processos/publicacao/")
    assert len(pind["uuid"]) == 32


def test_processo():
    d = m2a.ler_detalhe(_ler("m2a_processo.html.gz"))
    assert d["prazo"] == datetime(2027, 1, 8, 8, 59)  # "Recebimento de Propostas: 08/01/2027 às 08:59"
    assert d["abertura"] == datetime(2027, 1, 8, 9, 0)
    assert d["disputa"] == "Aberto e fechado"
    assert d["pncp"] == ("07535446000160", 2026, 102)
    assert len(d["itens"]) == 1 and d["itens"][0]["valor_total"] == 114791.88 and d["itens"][0]["quantidade"] == 12
    assert len(d["docs"]) == 24 and d["docs"][1]["titulo"] == "EDITAL DE CONCORRÊNCIA"


def test_mesma_licitacao_no_pncp_e_na_m2a():
    u = "03b9968b40334a19a2f15a40de6ea9b1"
    link_pncp = f"http://compras.m2atecnologia.com.br/processos/publicacao/{u}/contratacao-de-empresa"
    assert m2a.uuid_do_link(link_pncp) == u
    # (id, cnpj, processo, link, enc, valor, acomp, part, gov, n_itens, publicado, valor_lido, numero, ano, mod, seq)
    da_m2a = ("M2A-" + u, "", "PNCP 07535446000160/2026/102", m2a.BASE + f"/processos/publicacao/{u}/x/",
              datetime(2027, 1, 8), 1000, False, False, False, 1, None, False, "1", 2027, 8, 0)
    do_pncp = ("07535446000160-1-000102/2026", "07535446000160", "123", link_pncp,
               datetime(2027, 1, 9), 900, False, False, False, 1, None, False, "1", 2026, 8, 102)
    assert set(duplicadas._chaves(da_m2a)) & set(duplicadas._chaves(do_pncp))


def test_pedidos_vazio():
    from radar import m2a_conta
    assert m2a_conta.ler_pedidos("") == []
    assert m2a_conta.ler_pedidos('<div>Nenhum registro encontrado</div>') == []


def test_pedidos_cabecalho_nao_conta():
    from radar import m2a_conta
    h = ("<table><thead><tr><th>Entidade solicitante</th><th>Descrição</th><th>Data do pedido</th>"
         "<th>Data da solicitação</th><th>Situação</th><th>Ações</th></tr></thead><tbody></tbody></table>")
    assert m2a_conta.ler_pedidos(h) == []
