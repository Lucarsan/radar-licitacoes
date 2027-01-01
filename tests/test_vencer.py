"""Quadro "Como vencer": leitura das regras da disputa, a conta e o e-mail, com trechos reais do aviso 21/2027 do CREA-RN."""
from datetime import date, datetime

from radar import exigencias, vencer as V

CREA = ("Fone (84) 4006-7219 E-mail: gss@crea-rn.org.br\n"
        "3.10. Fica facultado ao fornecedor, ao cadastrar sua proposta inicial, a parametrização de valor final mínimo.\n"
        "4.7.1. O encerramento da fase de lances ocorrerá de forma automática pontualmente no horário indicado, sem qualquer possibilidade de prorrogação.",
        "6.1. Após a homologação, o adjudicatário terá o prazo de 2 (dois) dias úteis para assinar o Termo de Contrato.",
        "12.2. O valor total estimado da contratação é de R$ 18.000,00 (dezoito mil reais).")
C = dict(id="x", objeto="Hospedagem de sites do CREA-RN", modalidade_id=8, modalidade="Dispensa", numero="21", ano=2027, processo="4905488/2026",
         disputa="Dispensa Com Disputa", plataforma="Compras.gov.br", encerramento=datetime(2027, 1, 7, 8))
CFG = dict(imposto_pct=7, taxas_pct=0, margem_min_pct=15)


# com menos de 1.500 letras o leitor considera que não leu o edital
RESTO = "\n".join(f"15.{i}. As normas disciplinadoras deste aviso serão interpretadas em favor da ampliação da disputa entre os interessados." for i in range(1, 16))


def ler(*paginas):
    return exigencias.analisar([("Edital", list(paginas) + [RESTO])], "RN", None)["disputa"]


def test_le_regras_da_disputa():
    d = ler(*CREA)
    assert d["sem_prorrogar"]["pagina"] == 1 and d["robo"]["pagina"] == 1
    assert (d["assinar"]["dias"], d["assinar"]["uteis"], d["assinar"]["pagina"]) == (2, True, 2)
    assert [(t["valor"], t["pagina"]) for t in d["totais"]] == [(18000, 3)]
    assert d["email"]["endereco"] == "gss@crea-rn.org.br"


def test_prazo_do_cronograma_nao_e_o_da_implantacao():
    d = ler("9.7.2. Apresentação do diagnóstico inicial e do cronograma executivo de implantação em até 15 dias.\n"
            "9.7.3. A implantação completa do sistema deverá ocorrer em até 120 (cento e vinte) dias.")
    assert d["implantar"]["dias"] == 120


def test_conta_do_minimo():
    k = V.conta(V.premissas(CFG), 12)
    assert k["custo"] == 12 * (300 + 4 * 60) + 16 * 60 == 7440
    assert (k["empata"], k["minimo"]) == (8000, 9539)
    assert V.conta(V.premissas(CFG, suas={"imposto": 90, "margem": 15}), 12) is None
    assert V.premissas(CFG, 3, {"valor_hora": 100})["horas_mes"] == 8


def test_veredito():
    k = dict(empata=8000, minimo=9539)
    assert V.veredito(5000, k, None)[0] == "ruim"
    assert V.veredito(9000, k, None)[0] == "ruim"
    assert V.veredito(18000, k, 9000)[0] == "talvez"
    assert V.veredito(18000, k, 15000)[0] == "bom"
    assert V.veredito(18000, k, 15000, dict(empata=40000))[0] == "talvez"
    assert V.veredito(0, k, None)[0] == "neutro"


def test_duvidas_e_email():
    ds = V.duvidas(ler(*CREA), 21333.33, C["encerramento"], None, C["objeto"])
    assert ds[0][0] == "Dois valores máximos: R$ 21.333,33 e R$ 18.000,00"
    assunto, texto = V.email(C, [x[1:] for x in ds], dict(razao_social="LCC", cnpj="1"))
    assert assunto == "Pedido de esclarecimento: Dispensa nº 21/2027, processo 4905488/2026"
    assert "página 3 do edital informa R$ 18.000,00" in texto and "LCC\nCNPJ 1" in texto
    assert "participar da Dispensa nº 21/2027" in texto
    assert "participar do Pregão nº 21/2027" in V.email(dict(C, modalidade_id=6, modalidade="Pregão - Eletrônico"), [("Prazo", "?")], {})[1]
    assert V.duvidas({}, 21333.33, C["encerramento"], None, "Sistema de folha") == []


def test_valor_de_um_mes_nao_e_segundo_teto():
    assert V.outros_totais(dict(totais=[dict(valor=1777.77, pagina=1), dict(valor=21333.33, pagina=2)]), 21333.33) == []


def test_passos():
    ps = V.passos(C, ler(*CREA), dict(teto=18000, minimo=9539, inicial=18000), dict(juntar=["atestado"]), None, ["?"])
    assert [p["titulo"] for p in ps] == ["Tirar as dúvidas com o órgão", "Juntar o que falta", "Mandar a proposta", "Dar lances", "Enviar os documentos", "Assinar e entregar"]
    lances = ps[3]["texto"]
    assert "sem prorrogar" in lances and "Não desça de R$ 9.539" in lances


def test_dias_uteis_pulam_fim_de_semana_e_feriado():
    assert V.soma_uteis(date(2027, 1, 7), -3) == date(2027, 1, 4)
    assert V.soma_uteis(date(2026, 12, 31), 1) == date(2027, 1, 4)


def test_assunto_ignora_palavras_de_todo_edital():
    assert V._assunto("Contratação de empresa especializada em sistema de folha de pagamento") == {"FOLHA", "PAGAME"}
    assert V._assunto("Sítio eletrônico (TIC)") == V._assunto("sites") == {"SITE"}


def test_pede_tecnologia_equivalente():
    """Cocos/BA, pregão 15/2026: SQL Server e Java exigidos em dois itens da mesma página."""
    ex = dict(exigencias=[dict(tipo="Tecnologia diferente da nossa", detalhe="SQL Server, Java", pagina=90, doc="Edital.pdf", como="",
                               texto="1.1.2. Os sistemas devem utilizar o SGBD Microsoft SQL Server. / 1.1.4. Os sistemas devem rodar sobre a plataforma JEE.")])
    curta, _, p = V.duvidas({}, 1000, None, ex)[0]
    assert "SQL Server, Java" in curta
    assert 'Na página 90 (Edital.pdf), o item 1.1.2 diz "Os sistemas devem utilizar o SGBD Microsoft SQL Server" e o item 1.1.4 diz' in p
    assert "Python com banco de dados PostgreSQL" in p
    assert V.pedir_equivalente(dict(exigencias=[])) is None


def test_email_sem_repeticao_nem_comentario_nosso():
    """Colinas/RS, pregão 14/2026: o texto antigo repetia "Encontramos esta diferença no edital" em cada item."""
    ex = dict(contradicoes=["Data: a pág. 1 do edital marca a sessão para 12/01/2027 e o PNCP diz 04/01/2027. Pode ter sido adiada",
                            "Implantação: a pág. 13 exige presença e a pág. 6 aceita à distância ou só quando necessário",
                            "Pagamento: a pág. 14 diz 10 dias e a pág. 65 diz 10 dias úteis"])
    c = dict(C, modalidade_id=6, modalidade="Pregão - Eletrônico", encerramento=datetime(2027, 1, 4, 9))
    _, texto = V.email(c, [x[1:] for x in V.duvidas({}, 1000, c["encerramento"], ex)], {})
    assert "1. Data da disputa\nA página 1 do edital marca a sessão para 12/01/2027 e o PNCP informa 04/01/2027. Qual é a data correta?" in texto
    assert "2. Implantação\nA página 13 exige presença e a página 6 admite" in texto and "A implantação poderá ser feita à distância?" in texto
    assert "3. Prazo de pagamento\nA página 14 prevê 10 dias e a página 65 prevê 10 dias úteis. Qual é o prazo correto?" in texto
    assert not any(x in texto for x in ("Encontramos", "regra vale", "adiada", "pág.", "marcada para"))


def test_perguntas_das_outras_diferencas():
    assert V.perguntar_diferenca("Pagamento: a pág. 19 diz até o 10º dia úteis e a pág. 19 diz 30 dias útil")[1] \
        == "A página 19 prevê até o 10º dia útil e a mesma página prevê 30 dias úteis. Qual é o prazo correto?"
    assert V.perguntar_diferenca("Prova de conceito: a pág. 5 pede 90% dos requisitos obrigatórios e a pág. 7 pede 80%")[1] \
        == "A página 5 pede 90% dos requisitos obrigatórios e a página 7 pede 80%. Qual é o percentual mínimo correto?"
    assert V.perguntar_diferenca("Número: a capa do edital diz 14/2026 e a pág. 3 e o PNCP dizem 15/2026")[0] == "Número da licitação"
    assert V.perguntar_diferenca("Algo novo sem regra")[0] == "Divergência no edital"
