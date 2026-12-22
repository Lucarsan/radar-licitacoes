"""Estados que o radar olha: o que é coletado, o que vai para o Telegram e o que entra no banco."""
from radar import estados, m2a, rotulos


def test_padrao_so_ceara():
    assert estados.marcados({}) == ["CE"] and estados.telegram({}) == ["CE"] and estados.de_fora({}) == []


def test_limpar():
    assert estados.limpar(["pi", "XX", "CE", "PI", "<b>"]) == ["CE", "PI"]
    assert estados.marcados({"ufs": []}) == ["CE"]          # tela nunca fica sem estado
    assert estados.telegram({"ufs_telegram": []}) == []     # mas dá para calar o Telegram


def test_coleta_junta_tela_e_telegram():
    assert estados.de_fora({"ufs": ["PI"], "ufs_telegram": ["CE", "BA"]}) == ["BA", "PI"]


def test_regioes_cobrem_o_brasil():
    todos = [u for _, lst in estados.REGIOES for u in lst]
    assert sorted(todos) == sorted(estados.NOMES) and len(todos) == 27


def test_nome_do_botao():
    assert estados.resumo(["CE"]) == "Ceará"
    assert estados.resumo(["CE", "PI"]) == "Ceará e Piauí"
    assert estados.resumo(estados.VIZINHOS_CE) == "Ceará +4"


def test_orgao_de_fora_leva_a_sigla():
    assert rotulos.orgao("MUNICIPIO DE PICOS", "", "Picos", "PI") == "Prefeitura de Picos, PI"
    assert rotulos.orgao("ESTADO DO PIAUI", "", "Teresina", "PI") == "Governo do Estado, PI"
    assert rotulos.orgao("CAMARA DOS DEPUTADOS", "", "Brasília", "DF") == "Câmara dos Deputados, DF"


def _compra(n, objeto):
    return dict(numeroControlePNCP=f"x-{n}", orgaoEntidade=dict(cnpj="1"), anoCompra=2026, sequencialCompra=n, objetoCompra=objeto,
                dataAtualizacaoGlobal="2026-12-20T10:00:00", dataEncerramentoProposta="2027-01-10T10:00:00")


def test_so_sistemas_vao_para_o_banco(monkeypatch):
    itens = {2: [dict(descricao="LICENCIAMENTO DE SOFTWARE DE GESTAO ESCOLAR")], 3: [dict(descricao="CADEIRA")]}
    pedidos = []

    def falso(cnpj, ano, seq, tentativas=5):
        pedidos.append(seq)
        if seq == 4:
            raise RuntimeError("PNCP fora")
        return itens[seq]
    monkeypatch.setattr(estados.pncp, "itens", falso)
    sim, nao = estados._de_sistemas([_compra(1, "Contratação de sistema de gestão tributária, software em nuvem"),
                                     _compra(2, "Prestação de serviços para a Secretaria de Educação"),
                                     _compra(3, "Aquisição de móveis"), _compra(4, "Serviços diversos")], 30)
    assert [c["sequencialCompra"] for c in sim] == [1, 2] and [c["sequencialCompra"] for c in nao] == [3]
    assert 1 not in pedidos    # o objeto já dizia: não gasta pedido ao PNCP


def test_m2a_le_os_outros_estados_do_nordeste(monkeypatch):
    cartoes = [dict(uuid="a", uf="CE", objeto="x", link="l"), dict(uuid="b", uf="MA", objeto="x", link="l"),
               dict(uuid="c", uf="PI", objeto="x", link="l")]
    monkeypatch.setattr(m2a, "_get", lambda *a, **k: {"html_table": "h"} if k.get("json") else "h")
    monkeypatch.setattr(m2a, "ler_lista", lambda h: cartoes)
    monkeypatch.setattr(m2a, "_paginas", lambda h: 1)
    monkeypatch.setattr(m2a, "ler_detalhe", lambda h: {})
    assert [c["uf"] for c in m2a.coletar(("CE", "PI"), pausa=0, log=lambda *a: None)] == ["CE", "PI"]
