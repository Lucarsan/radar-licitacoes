"""Valor por mês se a gente ganhar: casos reais abertos em 31/12/2026."""
from radar.mensal import calcular


def test_crea_rn_dois_tetos():
    r = calcular(21333.33, [("Outros Serviços de Hospedagem", 1, "UND SERVIÇO TÉCNICO", 21333.33, 21333.33)], 12,
                 "serviços de hospedagem", totais=[{"valor": 18000, "pagina": 34}])
    assert round(r["valor"], 2) == 1777.78
    assert "1.500" in r["nota"] and "página 34" in r["explica"]


def test_item_ja_vem_por_mes():
    r = calcular(12499.44, [("Serviços de Gerenciamento", 12, "UND SERVIÇO TÉCNICO", 1041.62, 12499.44)], 12, totais=[{"valor": 12499.44, "pagina": 1}])
    assert round(r["valor"], 2) == 1041.62 and r["nota"] == "em 12 meses"
    # sem ler o edital, a unidade "mês" basta
    assert round(calcular(128000.04, [("LICENCIAMENTO DE USO", 12, "MÊS", 10666.67, 128000.04)])["valor"]) == 10667


def test_implantacao_fica_a_parte():
    r = calcular(83785.46, [("LICENCIAMENTO, SUPORTE", 12, "Serviço", 6553.2, 78638.4),
                            ("CONFIGURAÇÃO, MIGRAÇÃO, TREINAMENTO", 1, "Serviço", 5147.06, 5147.06)], 12)
    assert round(r["valor"], 2) == 6553.2 and round(r["parte"], 2) == 5147.06 and r["extras"] == ["+ R$ 5.147 uma vez, pela implantação"]


def test_vigencia_maior_que_a_mensalidade():
    r = calcular(507125, [("Implantação, parametrização", 1, "UND", 341825, 341825), ("Cessão do direito de uso", 12, "UND", 12500, 150000),
                          ("Banco de horas", 50, "UNIDADE", 306, 15300)], 15)
    assert r["valor"] == 12500 and r["parte"] == 357125
    assert r["extras"] == ["+ R$ 341.825 uma vez, pela implantação", "+ até R$ 15.300, só se pedirem horas ou serviços"]


def test_postos_por_mes():
    assert round(calcular(10120136, [("ENGENHEIRO", 384, "POSTO", 26354.52, 10120136)], 48)["valor"]) == 210836


def test_valor_do_pncp_e_de_um_mes():
    assert calcular(6406.25, [("Locação", 1, "MÊS", 6406.25, 6406.25)], 12, tipo="meses", meses_edital=12)["valor"] == 6406.25


def test_nao_inventa():
    assert calcular(853301.57, [("Licença", 1, "UND", 215616.42, 215616.42)])["nota"] == "prazo não lido"
    assert calcular(0)["valor"] is None
    assert calcular(3, meses=30)["nota"] == "valor simbólico"
    r = calcular(360941.49, [("Recadastramento imobiliário", 1, "SER", 360941.49, 360941.49)], 12, "SERVIÇOS TÉCNICOS DE RECADASTRAMENTO IMOBILIÁRIO")
    assert r["valor"] is None and r["nota"] == "pago por entrega"


def test_horas_nao_viram_mensalidade():
    r = calcular(62500, [("Hora técnica", 12, "Horas", 125, 62500)], 12)
    assert r["nota"] == "média de 12 meses"


def test_edital_manda_pagar_todo_mes():
    r = calcular(120000, [("Sistema", 1, "UN", 120000, 120000)], 12, todo_mes=True)
    assert r["valor"] == 10000 and r["nota"] == "em 12 meses"
