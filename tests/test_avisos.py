"""Avisos que mudam a decisão, com trechos reais de Adustina (pregão 024/2026) e Cocos (dez/2026)."""
from datetime import datetime

from radar import avisos
from radar import exigencias as X
from radar import papelada

ADUSTINA = ("EDITAL DE PREGÃO ELETRÔNICO N° 021/2026\nMODALIDADE: PREGÃO ELETRÔNICO COM INVERSÃO DE FASES\nData da abertura da sessão pública: 21/12/2026 Horário: 10H00",
            "TERMO DE REFERÊNCIA – PE Nº 024/2026",
            "7.1. A Prova de Conceito será realizada pelo primeiro colocado, em data, horário e local previamente definidos.\n7.6.5. 100% (cem por cento) dos requisitos funcionais obrigatórios, de forma nativa.\n"
            "Será desclassificado quem obtiver índice inferior a 90% de atendimento dos requisitos funcionais obrigatórios por módulo;",
            "8.2. O provedor de nuvem deverá oferecer serviço de banco de dados relacional gerenciado compatível com SGBD MS SQL Server, Oracle, ou MySQL, sem custo adicional;\n"
            "8.18. Os sistemas devem rodar sobre a plataforma J2EE ou .NET, plataformas estas suportadas e utilizadas pelos bancos de dados;",
            "IV. No caso de empresa constituída no exercício social vigente, admite-se a apresentação de balanço patrimonial de abertura ao período de existência da sociedade.\nBalanço patrimonial dos 2 últimos exercícios sociais.")


def ler(*p):
    return X.analisar([("Edital", list(p))], "BA")


def test_adustina():
    d = ler(*ADUSTINA)
    s = {x["tipo"]: x for x in d["servicos"]}
    t = s["Tecnologia diferente da nossa"]
    assert t["situacao"] == "falta" and t["detalhe"] == "SQL Server, Oracle, MySQL, Java, .NET" and t["pagina"] == 4
    assert s["Documentos antes dos lances"]["pagina"] == 1
    assert d["poc"]["onde"] == "a_marcar" and "100%" in d["poc"]["contradiz"] and "90%" in d["poc"]["contradiz"]
    f = avisos.diferencas(d["capa"], datetime(2027, 1, 4, 10), "024", 2026)
    assert "21/12/2026" in f[0] and "04/01/2027" in f[0] and "21/2026" in f[1] and "24/2026" in f[1]
    assert not avisos.diferencas(d["capa"], datetime(2026, 12, 21, 9, 55), "021", 2026)


def test_balanco_de_abertura():
    d = dict(cofre=[], consultas={}, tem={})
    itens = papelada.ler([dict(t=t, n=X.norm(t), p=5, d="Edital", ti="") for t in ADUSTINA[4].split("\n")])
    x = next(x for x in papelada.montar(itens, dict(balanco="x"), d, None, datetime(2026, 12, 31)) if x["nome"] == "Balanço patrimonial")
    assert "aceita o balanço de abertura" in x["diz"]


def test_o_que_nao_e_exigencia_de_tecnologia():
    for t in ("A aplicação deverá ser desenvolvida em Java ou PHP, ou outra que possa ser acessada pelos navegadores.",
              "A solução deverá utilizar banco de dados relacional, por exemplo Oracle ou PostgreSQL.",
              "Será consultado o cadastro que deverá constar em https://www.cnj.jus.br/improbidade_adm/consultar_requerido.php;",
              "A solução deve fornecer varredura para aplicativos comerciais, incluindo, mas não limitando-se a: Java, Adobe, Oracle, Apple, Microsoft.",
              "O levantamento do setor de TI indica Microsoft SQL Server e deverá ser confirmado."):
        assert not any(s["tipo"].startswith("Tecnologia") for s in ler(t)["servicos"]), t


def test_inversao_so_quando_e_deste_edital():
    d = ler("Na hipótese de adoção da inversão de fases prevista no § 1º do art. 17 da Lei nº 14.133, o prazo será iniciado na data da ata.")
    assert not any(s["tipo"] == "Documentos antes dos lances" for s in d["servicos"])


def test_linha_de_pontilhado_nao_trava():
    import time
    ini = time.time()
    avisos.tecnologia([dict(t="." * 20000, n="." * 20000, p=1, d="Edital")])
    assert time.time() - ini < 1


def test_arquivo_retirado_do_pncp_nao_impede_a_leitura(monkeypatch):
    import urllib.error
    from radar import habilitacao

    def some(url):
        raise urllib.error.HTTPError(url, 422, "Unprocessable", {}, None)
    monkeypatch.setattr(habilitacao.J, "baixar", some)
    assert habilitacao._baixar("https://pncp.gov.br/x", esperas=()) is None
