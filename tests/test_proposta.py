"""Proposta: leitura do edital, preços, conferência e modelos, com trechos reais (CREA-RN 21/2027 e Câmara de Ubaitaba 13/2026)."""
from datetime import datetime

from radar import documentos, exigencias, proposta as P

RESTO = "\n".join(f"15.{i}. As normas disciplinadoras deste aviso serão interpretadas em favor da ampliação da disputa entre os interessados." for i in range(1, 16))
CREA = ("3.2. O fornecedor interessado encaminhará, exclusivamente por meio do Sistema de Dispensa Eletrônica, a proposta com a descrição do objeto ofertado.\n"
        "3.8. Uma vez enviada a proposta no sistema, os fornecedores NÃO poderão retirá-la, substituí-la ou modificá-la;\n"
        "3.9. No cadastramento da proposta inicial, o fornecedor deverá, também, assinalar “sim” ou “não” em campo próprio do sistema eletrônico, às seguintes declarações:\n"
        "3.9.1. que inexistem fatos impeditivos para sua habilitação no certame, ciente da obrigatoriedade de declarar ocorrências posteriores;\n"
        "3.9.5. que cumpre as exigências de reserva de cargos para pessoa com deficiência e para reabilitado da Previdência Social.",
        "5.4. O prazo de validade da proposta não será inferior a 60 (sessenta) dias, a contar da data de sua apresentação.\n"
        "8.1.8. apresentar declaração ou documentação falsa exigida para o certame;\n"
        "9.1. Pedidos de esclarecimento sobre a proposta devem ser enviados para o e-mail gss@crea-rn.org.br.")
UBA = ("Além da sessão presencial, os licitantes interessados deverão encaminhar suas propostas para o e-mail:\ncamara@gmail.com, ou entregá-los, via protocolo, no setor de protocolo.",
       "ANEXO VII\n(MODELO)\nDISPENSA ELETRÔNICA Nº. 013/2026\nPROCESSO ADMINISTRATIVO Nº. 015/2026\nDECLARAÇÃO DE MICRO EMPRESA OU EMPRESA DE PEQUENO PORTE\n"
       "______________ (nome da empresa), estabelecida na _________________ (rua; nº. e cidade), neste ato\nrepresentada por seu representante legal ___________ (nome do representante), "
       "____________________\n(nacionalidade), RG nº. _______________ e CPF nº. ____________, declara que é Microempresa.\n"
       "_____________- ____, ____ de ______ de _____\n_________________________________\n(Assinatura do representante legal)",
       "ANEXO VIII – Minuta do Contrato\nCONTRATO Nº ____\nA CÂMARA e a empresa _______ resolvem\ncelebrar\no presente\ncontrato\nde serviço")
EMP = dict(razao_social="EMPRESA TESTE LTDA", cnpj="00.000.000/0001-00", endereco="Rua A, 1", cidade_uf="Fortaleza/CE", representante="Fulano de Tal")
C = dict(id="x", orgao="CREA-RN", unidade=None, objeto="Hospedagem", modalidade="Dispensa", numero="21", ano=2027, processo="1/2026")
ITEM = [(1, "Hospedagem", 1, "UN", 21333.33, 21333.33)]


def ler(*pags):
    return exigencias.analisar([("Edital", list(pags) + [RESTO])], "RN", None)["proposta"]


def test_le_portal_validade_e_declaracoes():
    d = ler(*CREA)
    assert P.canal(d) == "portal" and "email" not in d
    assert d["validade"] == dict(dias=60, pagina=2) and d["sem_volta"]["pagina"] == 1
    assert [x["chave"] for x in d["declaracoes"]] == ["fatos", "pcd"]


def test_le_email_e_modelo_mas_nao_a_minuta():
    d = ler(*UBA)
    assert d["email"]["endereco"] == "camara@gmail.com" and P.canal(d) == "email"
    assert [(m["anexo"], m["tipo"]) for m in d["modelos"]] == [("Anexo VII", "declaracao")]


def test_preenche_o_que_sabe_e_marca_o_resto():
    m = ler(*UBA)["modelos"][0]
    partes = P.preencher(m["texto"], EMP)
    texto = "".join(t for t, _ in partes)
    assert "EMPRESA TESTE LTDA, estabelecida na Rua A, 1, Fortaleza/CE, neste ato" in texto
    assert "representante legal Fulano de Tal," in texto and "nome da empresa" not in texto
    assert [t for t, k in partes if k == "falta"] == ["[preencher nacionalidade]", "[preencher RG]", "[preencher CPF]"]
    assert "Fortaleza, " in texto and "_________________________________" in texto   # data posta, linha da assinatura fica
    docx = documentos.modelo(C, m["titulo"], partes)
    assert documentos.faltas(docx) == ["nacionalidade", "RG", "CPF"]
    assert P.pdf(docx).startswith(b"%PDF")


def test_precos():
    p = P.sugerir(ITEM, 18000, 12308)
    assert p == [dict(n=1, ini=18000, min=12308)] and P.totais(ITEM, p) == (18000, 12308)
    tres = [(1, "a", 12, "MES", 100, 1200), (2, "b", 7, "UN", 10, 70)]
    total, _ = P.totais(tres, P.sugerir(tres, 1000, 500))
    assert 999 < total <= 1000   # o arredondamento nunca passa do teto
    assert "desclassificada" in P.erros_preco(p, 18000, 12308, 17999)[0]
    assert P.erros_preco([dict(n=1, ini=10, min=11)], 10, 11, None)
    assert P.erros_preco(p, 18000, 12308, 18000) == []


def _p(**k):
    d = ler(*CREA)
    conf = P.conferencias(d, k.pop("juntar", []), False, dict(lida=True, exigencias=[]))
    return dict(dict(erros=[], g=dict(enviada_em=None), aberta=True, lido=True, conf=conf, marcados={x["k"] for x in conf}, canal="portal", para="", d=d, docs=[]), **k)


def test_so_aprova_com_tudo_conferido():
    assert P.impede(_p()) == []
    assert P.impede(_p(marcados=set()))[-1] == "Falta conferir 5 pontos"
    assert P.impede(_p(juntar=["atestado"])) == ["Falta atestado"]   # marcado e mesmo assim travado
    assert P.impede(_p(aberta=False)) == ["O prazo de envio acabou"]
    assert P.impede(_p(canal="email")) == ["Falta o e-mail do órgão"]


def test_a_marca_muda_com_preco_prazo_e_edital():
    d = ler(*CREA)
    conf = P.conferencias(d, [], False)
    base = ([dict(n=1, ini=18000, min=1)], conf, d, datetime(2027, 1, 7, 8), "a", "", "portal")
    m = P.marca(*base)
    assert m == P.marca(*base)
    for i, novo in ((0, [dict(n=1, ini=17999, min=1)]), (3, datetime(2027, 1, 8, 8)), (4, "b"), (5, "x@y.br")):
        assert m != P.marca(*[novo if k == i else x for k, x in enumerate(base)])


def test_arquivos_e_email():
    d, precos = ler(*UBA), [dict(n=1, ini=18000, min=None)]
    arqs = P.arquivos(C, ITEM, precos, d, dict(empresa=EMP), "email")
    assert [a["chave"] for a in arqs] == ["proposta", "declaracoes", "modelo0"]
    assert arqs[0]["faltas"] == ["telefone e e-mail"]
    msg = P.mensagem(C, dict(para="camara@gmail.com", total=18000), EMP, [("Proposta.pdf", P.pdf(arqs[0]["docx"]))], "eu@x.br")
    assert msg["To"] == "camara@gmail.com" and "R$ 18.000,00" in msg.get_body().get_content()
    assert [a.get_filename() for a in msg.iter_attachments()] == ["Proposta.pdf"]


def test_endereco_da_empresa_nao_vira_casa_do_socio():
    emp = dict(razao_social="LCC", endereco="Rua Exemplo, 1", cidade_uf="Fortaleza/CE", representante="Fulano")
    t = "".join(x for x, _ in proposta.preencher("A empresa ________, com sede à Rua________, representada por ________, residente e domiciliado na ________, declara.", emp))
    assert "sede à Rua Exemplo, 1, Fortaleza/CE" in t
    assert "domiciliado na [preencher endereço do representante]" in t
