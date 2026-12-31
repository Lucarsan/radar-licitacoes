"""O que o edital pede para habilitar e se a LCC entrava (radar/habilitacao.py). Trechos reais de avisos do PNCP."""
import urllib.error

import pytest

from radar import habilitacao as H
from radar import provas_atestado as P

NADA = dict(atestado=False, atestado_publico=False, balanco=False, conselho=False, crc_ce=False)

PADRAO = """HABILITAÇÃO JURÍDICA. REGULARIDADE FISCAL: prova de regularidade com o FGTS.
5.1.3. QUALIFICAÇÃO ECONÔMICO-FINANCEIRA a) Certidão negativa de falência expedida pelo distribuidor da sede do fornecedor;
b) Balanço patrimonial, demonstração de resultado de exercício dos 2 (dois) últimos exercícios sociais;
c) patrimônio líquido mínimo de 5% (cinco por cento) do valor total estimado da contratação.
5.1.4. QUALIFICAÇÃO TÉCNICA a) Comprovação de aptidão compatível com o objeto, por meio da apresentação de atestados
fornecidos por pessoas jurídicas de direito público ou privado."""

# Itapiúna: só fala de atestado na regra de matriz e filial, e de balanço no termo de rescisão
SEM_ATESTADO = """Os documentos de HABILITAÇÃO JURÍDICA e REGULARIDADE FISCAL: prova de regularidade com o FGTS.
Se o fornecedor for a filial, todos os documentos deverão estar em nome da filial, exceto para atestados de capacidade
técnica, e no caso daqueles documentos que, pela própria natureza, forem emitidos somente em nome da matriz.
O fornecedor enquadrado como microempreendedor individual que pretenda auferir os benefícios do tratamento diferenciado
estará dispensado da apresentação do balanço patrimonial. Nota fiscal devidamente atestada pelo setor competente.
O termo de rescisão será precedido de balanço dos eventos contratuais já cumpridos."""


def grupo(texto, valor=50000, **tem):
    lida, exige = H.analisar(texto)
    return H.situacao(lida, exige, valor, NADA | tem)


def test_modelo_padrao_pede_atestado_e_balanco():
    s = grupo(PADRAO)
    assert s["grupo"] == "atestado_balanco" and "certidão de falência" in s["avisos"]


def test_muda_quando_o_documento_chega():
    assert grupo(PADRAO, balanco=True)["grupo"] == "so_atestado"
    assert grupo(PADRAO, atestado=True)["grupo"] == "so_balanco"
    assert grupo(PADRAO, atestado=True, balanco=True)["grupo"] == "entrava"


def test_mencao_que_nao_e_exigencia():
    lida, exige = H.analisar(SEM_ATESTADO)
    assert lida and "atestado" not in exige and "balanco" not in exige
    assert grupo(SEM_ATESTADO)["grupo"] == "entrava"


def test_atestado_so_de_orgao_publico():
    s = grupo("QUALIFICAÇÃO TÉCNICA: atestado de capacidade técnica, emitido por pessoa jurídica de direito público, "
              "comprovando que o licitante executou serviços.", atestado=True)
    assert s["faltam"] == ["atestado de órgão público"]


def test_cotacao_do_estado_pede_crc():
    t = "O fornecedor deverá estar em situação regular no Cadastro de Fornecedores do Estado."
    assert grupo(t)["grupo"] == "so_crc" and grupo(t, crc_ce=True)["grupo"] == "entrava"


def test_aviso_que_dispensa_balanco_e_prova_de_conceito():
    t = PADRAO.split("b) Balan")[0] + "Não será exigida a apresentação de balanço patrimonial. Não será exigida prova de conceito."
    _, exige = H.analisar(t)
    assert "balanco" not in exige and "poc" not in exige


def test_patrimonio_acima_do_capital():
    assert "patrimônio mínimo" in grupo(PADRAO, valor=2_000_000, atestado=True, balanco=True)["faltam"]


def test_texto_sem_habilitacao_nao_vira_entrava():
    assert grupo("Termo de referência. Locação de sistema de contatos.")["grupo"] == "sem_leitura"


def test_ainda_nao_lida_e_diferente_de_ilegivel():
    assert H.situacao(None, {}, 1000, {})["grupo"] == "lendo"
    assert H.situacao(False, {}, 1000, {})["grupo"] == "sem_leitura"


def test_arquivo_recusado_nao_vira_leitura(monkeypatch):
    def recusa(url):
        raise urllib.error.HTTPError(url, 429, "Too Many Requests", {}, None)
    monkeypatch.setattr(H.J, "baixar", recusa)
    monkeypatch.setattr(H.time, "sleep", lambda s: None)
    with pytest.raises(H.Incompleta):
        H.examinar([("Edital", "Edital", "http://x")])


def test_arquivo_que_nao_existe_e_pulado(monkeypatch):
    def sumiu(url):
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
    monkeypatch.setattr(H.J, "baixar", sumiu)
    assert H.examinar([("Edital", "Edital", "http://x")]) == (False, {}, "sem arquivo legível")


def test_conselho_de_texto_padrao_nao_conta():
    padrao = ("Regularidade fiscal: FGTS. Empresas estrangeiras deverão apresentar, conforme o caso, o registro perante a "
              "entidade profissional competente no Brasil.")
    assert "conselho" not in H.analisar(padrao)[1]
    assert "conselho" in H.analisar(padrao + " " + "x " * 150 + "Prova de registro da licitante no CRA.")[1]


# ---- contrato e nota fiscal junto do atestado (trechos reais)
ITAITINGA = """QUALIFICAÇÃO TÉCNICA: atestado de capacidade técnica emitido por pessoa jurídica de direito público ou privado, que
comprove que a licitante esteja exercendo ou tenha exercido serviços condizentes com o objeto desta licitação, acompanhado da
via do contrato de prestação de serviços e das notas fiscais referente ao período da capacidade técnica. 8.2. Conforme a Lei"""
ITAREMA = """comprovado através de atestado fornecido por pessoas jurídicas de direito público acompanhado de: a) Nota fiscal
compatível com o serviço prestado declarado no atestado. 8.32. Registro"""
CEDRO = """atestado fornecido por pessoa jurídica de direito público ou privado, comprovando que a licitante prestou serviços
compatíveis com o objeto da licitação, acompanhado de cópia de contrato que gerou tal atesto, com a firma reconhecida."""
SOBRAL = """Caso o(s) atestado(s) não explicite(m) com clareza os serviços prestados, este(s) deverá(ão) ser acompanhado do
respectivo contrato ou instrumento congênere que comprove o objeto da contratação."""
TAMBORIL = """Poderá, facultativamente, vir acompanhado junto ao atestado de capacidade técnica instrumento de nota
fiscal/contrato de prestação de serviço respectivos ao qual o atestado faz vinculação."""
AQUIRAZ = """O licitante disponibilizará todas as informações necessárias à comprovação da legitimidade dos atestados,
apresentando, quando solicitado pela Administração, cópia do contrato que deu suporte à contratação, endereço atual."""
ARACAJU = """atestado de capacidade técnica fornecido por pessoa jurídica de direito público ou privado ou, alternativamente,
nota fiscal acompanhada de contrato/ordem de serviço que comprove a execução anterior de objeto compatível."""
JOAO_PESSOA = """A licitante deverá disponibilizar as informações necessárias à comprovação da legitimidade dos atestados, e a
Administração poderá realizar diligências, exigindo cópia do contrato, notas fiscais, relatórios descaracterizados e o contato."""


@pytest.mark.parametrize("texto, contrato, nota", [
    (ITAITINGA, "junto", "junto"), (ITAREMA, None, "junto"), (CEDRO, "junto", None), (SOBRAL, "duvida", None),
    (TAMBORIL, "opcional", "opcional"), (AQUIRAZ, "pedido", None), (JOAO_PESSOA, "pedido", "pedido"), (ARACAJU, "opcional", None), (AQUIRAZ + " " + CEDRO, "junto", None)])
def test_contrato_e_nota_junto_do_atestado(texto, contrato, nota):
    p = H.analisar(texto)[1]["provas"]
    assert (p.get("contrato", [None])[0], p.get("nota", [None])[0]) == (contrato, nota)


@pytest.mark.parametrize("texto", [
    "O recebimento provisório ocorrerá mediante apresentação da nota fiscal ou documento de cobrança equivalente "
    "acompanhada do relatório técnico da contratada.",
    "A avaliação da execução do objeto através de relatório de execução acompanhado da nota fiscal, devidamente atestada.",
    "Atestado de capacidade técnica compatível com o objeto. Contrato social em vigor, acompanhado das alterações.",
    "cópia da carteira de trabalho CTPS, acompanhada da cópia do livro de registro ou contrato de prestação de serviços."])
def test_contrato_e_nota_que_nao_sao_do_atestado(texto):
    assert H.analisar(texto)[1]["provas"] == {}


def test_frases_do_atestado_nas_telas():
    tela = lambda t: H.situacao(*H.analisar(PADRAO + " " + t), 1000, NADA)   # noqa: E731
    assert tela(ITAITINGA)["act"]["texto"] == "Pede atestado. Contrato e nota fiscal: obrigatório junto"
    assert tela(TAMBORIL)["act"]["texto"] == "Pede atestado. Contrato ou nota fiscal: opcional"
    assert H.texto_juntar(tela(CEDRO)).endswith("O atestado vai com contrato")
    assert "Não achei" in tela("")["act"]["texto"]
    antiga = H.situacao(True, {"atestado": "x"}, 1000, NADA)   # lida antes desta regra
    assert antiga["act"]["texto"].endswith("ainda lendo")


def test_dois_arquivos_vale_o_mais_forte():
    a, b = H.analisar(AQUIRAZ)[1]["provas"], H.analisar(ITAITINGA)[1]["provas"]
    assert P.obrigatorios(P.juntar(a, b)) == P.obrigatorios(P.juntar(b, a)) == "contrato e nota fiscal"


def test_registro_dns_do_crea_nao_e_registro_em_conselho():
    t = ("O domínio institucional crea-rn.org.br, bem como a administração de seus servidores e registros DNS, permanecerá sob "
         "titularidade, controle e gestão do CREA-RN.")
    assert "conselho" not in H.analisar(t)[1]
