"""Leitura das exigências, com trechos de editais reais (dez/2026)."""
from radar import exigencias as X

CAT = X.Catalogo([("Contabilidade", "Permitir que os empenhos ordinario, global e estimativo sejam passiveis de anulacao parcial ou total"),
                  ("Contratos", "Emitir relatorio de contratos"), ("Protocolo", "Permitir a consulta de processos pelo cidadao"),
                  ("Frota", "Controlar o abastecimento dos veiculos por periodo")])


def ler(*paginas, uf="BA", cat=None):
    return X.analisar([("Edital", list(paginas))], uf, cat)


def nivel(d, momento):
    return next((m["nivel"] for m in d["presenca"]["momentos"] if m["momento"] == momento), None)


UBAITABA = ("6.1. A Dispensa será realizada em sessão pública presencial, na sala de licitações da Câmara de Ubaitaba, BA.",
            "14.2. O pagamento será efetuado em até 30 (trinta) dias após a apresentação da nota fiscal.",
            "7.15. O pagamento será efetuado no prazo de até 30 (trinta) dias úteis, contados da liquidação da despesa.",
            "4.1. A Contratada deverá prestar suporte técnico remoto ou presencial, quando necessário.\n4.2. Não será admitida a subcontratação do objeto.",
            "8.1. Prestar todos os serviços descritos neste Termo de Referência de forma exclusivamente presencial (IN LOCO), nas dependências da Câmara Municipal, sendo vedada a execução remota ou à distância.\n"
            "8.2. Indicar formalmente ao menos 01 (um) funcionário qualificado, que deverá estar à disposição da Câmara Municipal, presencialmente, no mínimo 04 (quatro) vezes por semana.")


def test_ubaitaba_regra_no_fim_e_contradicoes():
    d = ler(*UBAITABA)
    assert d["presenca"]["resposta"] == "sim"
    assert [nivel(d, m) for m in ("sessao", "fixo", "geral")] == ["obriga"] * 3
    assert "4 vezes por semana" in d["presenca"]["frase"]
    assert next(m for m in d["presenca"]["momentos"] if m["momento"] == "geral")["pagina"] == 5
    assert [p["prazo"] for p in d["pagamento"]["prazos"]] == ["30 dias", "30 dias úteis"]
    assert len(d["contradicoes"]) == 2
    pessoa = next(s for s in d["servicos"] if s["tipo"] == "Pessoa nossa no local")
    assert pessoa["situacao"] == "falta" and "subcontratar" in pessoa["como"]


def test_demonstracao():
    assert nivel(ler("A Prova de Conceito será realizada obrigatoriamente de forma PRESENCIAL (in loco), em local a ser informado."), "poc") == "obriga"
    assert nivel(ler("A Prova de Conceito poderá ser realizada de forma presencial ou remota;"), "poc") == "depende"
    assert nivel(ler("A licitante classificada em primeiro lugar será convocada para realização da prova de conceito."), "poc") == "nao_diz"


def test_visita():
    assert nivel(ler("Não haverá exigência de vistoria técnica neste certame."), "visita") is None
    assert nivel(ler("A visita técnica será facultativa, podendo ser realizada pelas licitantes interessadas."), "visita") == "facultativa"


def test_o_que_nao_e_presenca_nossa():
    for t in ("O sistema deverá permitir o agendamento de atendimentos presenciais do cidadão.",
              "Permitir a condução de pregões presenciais e eletrônicos.",
              "Declaração assinada pelo presidente da empresa, residente e domiciliado em Fortaleza.",
              "A solução reduz deslocamentos presenciais e o consumo de papel."):
        assert ler(t)["presenca"]["resposta"] in ("nao_achei", "nao"), t


def test_pagamento():
    assert ler("O pagamento será efetuado no prazo máximo de até dez dias úteis, contados da liquidação.")["pagamento"]["frase"] == "Paga em 10 dias úteis"
    assert not ler("A multa deverá ser recolhida no prazo de 30 (trinta) dias úteis, contado da intimação para pagamento.")["pagamento"]["prazos"]


def test_funcoes_contra_o_catalogo():
    d = ler("1. Permitir que os empenhos globais, ordinários e estimativos possam ser anulados;\n"
            "2. Permitir que os empenhos ordinário, global e estimativo sejam passíveis de anulação parcial ou total;\n"
            "3. Emitir relatório de saldo de contratos por fornecedor;\n4. Possuir integração com drones de vigilância;", uf="CE", cat=CAT)
    por = {f["texto"][:30]: f for f in d["funcoes"]}
    assert por["Permitir que os empenhos ordin"]["igual"]
    assert not por["Emitir relatório de saldo de c"].get("igual")
    assert "requisito" not in por["Possuir integração com drones "]


def test_tribunal_de_outro_estado_falta():
    t = "A contratada deverá gerar os arquivos no leiaute exigido pelo Tribunal de Contas dos Municípios para a prestação de contas."
    sit = lambda uf: next(s["situacao"] for s in ler(t, uf=uf)["servicos"] if s["tipo"] == "Arquivos do Tribunal de Contas")  # noqa: E731
    assert (sit("BA"), sit("CE")) == ("falta", "pronto")


def test_dever_do_orgao_nao_e_exigencia():
    d = ler("OBRIGAÇÕES DA CONTRATANTE\n5.1. Fornecer treinamento aos fiscais do contrato e garantir a implantação.\n"
            "OBRIGAÇÕES DA CONTRATADA\n6.1. Realizar cópias de segurança (backup) diárias.")
    assert [s["tipo"] for s in d["servicos"]] == ["Cópia de segurança"]


def test_situacao_vem_do_catalogo_na_hora():
    d = ler("Permitir que os empenhos ordinário, global e estimativo sejam passíveis de anulação parcial ou total;", cat=CAT)
    chave = (CAT.reqs[0][0], CAT.reqs[0][1])
    assert X._juntar(d, {chave: True})["contagem"] == {"pronto": 1}
    assert X._juntar(d, {chave: False})["contagem"] == {"falta": 1}
    assert X._juntar(d, {})["contagem"] == {"conferir": 1}


def test_edital_corrigido_tira_o_antigo():
    arqs = [("EDITAL PE 10", "Edital", "u1"), ("EDITAL PE 10 RETIFICADO", "Edital", "u2"), ("TR", "Termo", "u3")]
    assert [a[2] for a in X.escolher(arqs)] == ["u2", "u3"]


def test_cabecalho_repetido_sai():
    pags = [f"CÂMARA DE UBAITABA - Avenida {i}\nCláusula número {i} trata de assunto {'abcdefgh'[i]} do contrato." for i in range(6)]
    assert not any("Avenida" in t for _, t, _ in X.clausulas(pags))


def test_crea_rn_disputa_na_internet_e_plantao():
    d = ler("4.2. Os fornecedores deverão encaminhar lances exclusivamente por meio de sistema eletrônico, sendo informados do valor.",
            "4. MODELO DE EXECUÇÃO DO OBJETO\n4.2. O atendimento técnico para incidentes classificados como Crítico / Emergencial será prestado em "
            "regime ininterrupto 24x7 (24 horas por dia, 7 dias por semana, inclusive sábados, domingos e feriados).\n" + "Texto do termo de referência. " * 60,
            "Os fornecedores deverão atender aos procedimentos previstos no Manual do Sistema de Dispensa Eletrônica.")
    assert d["presenca"]["resposta"] == "nao" and "pela internet (pág. 1)" in d["presenca"]["frase"]
    assert [s["tipo"] for s in d["servicos"]] == ["Plantão 24 horas"]


def test_so_o_aviso_nao_garante_que_nao_precisa_ir():
    assert ler("Aviso de dispensa eletrônica. " * 80)["presenca"]["resposta"] == "nao_achei"


def test_trechos_reais_que_nao_sao_exigencia():
    d = ler("Efetividade: suporte técnico: para solucionar problemas operacionais e garantir o funcionamento ininterrupto.",
            "3. A contratada fará a realização do leilão, recebendo e estimulando lances em tempo real, via Internet, com interatividade entre os lances verbais e os lances efetuados eletronicamente;",
            "Garantia total de 1 (um) ano on-site, com suporte e atendimento, disponibilizada pelo fabricante.")
    assert not d["presenca"]["momentos"]
    assert not any(s["tipo"] == "Plantão 24 horas" for s in d["servicos"])
