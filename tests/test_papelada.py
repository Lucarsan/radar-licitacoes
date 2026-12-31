from datetime import date, datetime, timedelta

from radar import exigencias as X
from radar import papelada as P

AGORA = datetime(2026, 12, 31, 17)
CREA = """6. HABILITAÇÃO
6.2. Como condição prévia ao exame da documentação de habilitação, será verificada a existência de sanção, mediante a consulta aos seguintes cadastros:
a) SICAF;
b) Cadastro Nacional de Empresas Inidôneas e Suspensas - CEIS, mantido pela Controladoria-Geral da União;
c) Cadastro Nacional de Condenações Cíveis por Atos de Improbidade Administrativa, mantido pelo Conselho Nacional de Justiça;
d) Lista de Inidôneos mantida pelo Tribunal de Contas da União - TCU;
6.2.1. Poderá haver a substituição das consultas das alíneas “b”, “c” e “d” pela Consulta Consolidada de Pessoa Jurídica do TCU.
6.2.2. A consulta aos cadastros será realizada em nome da empresa fornecedora e também de seu sócio majoritário.
7.2. O adjudicatário terá o prazo de 2 (dois) dias úteis, contados a partir da data de sua convocação, para assinar o Termo de Contrato.
Prova de regularidade perante o Fundo de Garantia do Tempo de Serviço (CRF/FGTS).
"""


def itens(texto=CREA):
    return X.analisar([("Aviso", [texto])])["papelada"]


def cruzar(cons=None, cofre=(), quando=datetime(2027, 1, 7, 11), exige=None):
    return P.montar(itens(), exige or {}, dict(cofre=list(cofre), consultas=cons or {}, tem={}), quando, AGORA)


def test_acha_as_consultas_do_crea_rn():
    assert {i["chave"] for i in itens()} >= {"sicaf", "ceis", "cnj", "tcu", "consolidada", "socio", "fgts", "assinar"}
    assert next(i for i in itens() if i["chave"] == "assinar")["valor"] == "2 dias úteis"


def test_nunca_diz_ok_sem_conferir():
    l = [x for x in cruzar() if x.get("cadastro")]
    assert {(x["cadastro"], x["alvo"]) for x in l} == {(c, a) for c in ("ceis", "cnj", "tcu") for a in ("empresa", "socio")}
    assert {x["situacao"] for x in l} == {"conferir"}
    assert P.frase_consultas(cruzar())[0] == "talvez"


def test_conferido_vale_30_dias_e_punicao_aparece():
    limpo = {(c, a): (False, None, AGORA - timedelta(days=2)) for c in P.CADASTROS for a in ("empresa", "socio")}
    assert P.frase_consultas(cruzar(limpo)) == ("bom", "Nada consta contra a LCC nem contra você")
    velho = {**limpo, ("tcu", "socio"): (False, None, AGORA - timedelta(days=31))}
    assert P.frase_consultas(cruzar(velho)) == ("talvez", "Falta conferir Inidôneos do TCU (sócio)")
    ruim = {**limpo, ("ceis", "empresa"): (True, "suspensa", AGORA)}
    assert P.frase_consultas(cruzar(ruim))[0] == "ruim"


def test_certidao_que_vence_antes_da_disputa_falta():
    fgts = lambda v: next(x for x in cruzar(cofre=[("CERTIFICADO DE REGULARIDADE DO FGTS (CRF)", "", v)]) if x["nome"].startswith("FGTS"))  # noqa: E731
    assert fgts(date(2027, 1, 19))["situacao"] == "ok"
    assert fgts(date(2027, 1, 5))["situacao"] == "falta"


def test_dispensa_do_mei_nao_vira_documento():
    t = "6.6. O fornecedor enquadrado como microempreendedor individual estará dispensado da prova de inscrição nos cadastros de contribuintes estadual e municipal."
    assert not [i for i in itens(t) if i["chave"] == "inscricao"]


def test_prazos_de_servico_em_lista():
    d = X.analisar([("TR", ["3.5. Backup\n• Objetivo de Tempo de Recuperação (RTO): máximo de 4 (quatro) horas para restauração integral do ambiente;\n"
                             "• Validação e Testes: realização, no mínimo trimestral, de teste prático de restauração em ambiente isolado;"])])
    assert {s["tipo"] for s in d["servicos"]} >= {"Prazo para voltar ao ar", "Teste de restauração"}
