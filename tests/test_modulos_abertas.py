"""Licitações abertas em 22/12/2026 que a página /modulos classificava errado, e as que já estavam certas."""
from datetime import datetime

from radar import duplicadas, habilitacao, modulos, servicos

ESCOLAR = "Gestão escolar / educacional"
APP = "Aplicativo móvel"


def sistema(objeto, itens=""):
    return servicos.SISTEMAS in servicos.classificar(objeto, itens)


def test_nao_e_sistema():
    # Reriutaba: equipe de apoio ao SUAS
    assert not sistema("Contratação de empresa especializada na prestação de serviços continuados de apoio técnico, operacional e "
                       "administrativo ao acompanhamento dos sistemas informatizados dos serviços e programas do SUAS")
    # Pires Ferreira: salas com equipamento e mobiliário
    assert not sistema("Contratação de empresa especializada para a implantação de 06 (seis) salas multissensoriais padronizadas, "
                       "compreendendo equipamentos tecnológicos, licenças de software e mobiliário")
    # Banco do Nordeste: alarme
    assert not sistema("Contratação de sistema integrado de segurança eletrônica, contemplando alarme e gerador de neblina, "
                       "incluindo manutenção on-site", "Serviços de integração de sistemas em tecnologia da informação")
    # Cascavel: rádio
    assert not sistema("Contratação de empresa especializada para a prestação de serviços de locação de solução integrada de comunicação "
                       "baseada em tecnologia IP-PTT (push-to-talk), compreendendo licenças de uso de plataformas e sistemas em nuvem")


def test_gestao_escolar_so_quando_administra_a_rede():
    assert ESCOLAR in modulos.modulos_pedidos("Plataforma SaaS para gestão escolar da rede municipal de ensino, com diário digital")
    assert ESCOLAR in modulos.modulos_pedidos("Fornecimento de software de controle da administração escolar")
    assert ESCOLAR in modulos.modulos_pedidos("Licença de uso de sistema informatizado da merenda escolar")
    # Ipu: ambiente virtual com conteúdo, palestras e atendimento a famílias
    assert modulos.modulos_pedidos("Plataforma digital educacional voltada a famílias de pessoas neurodivergentes, com ambiente virtual "
                                   "de aprendizagem e materiais educativos digitais") == []
    assert ESCOLAR not in modulos.modulos_pedidos("Solução SaaS para gestão de intimações e pesquisa judicial em diários eletrônicos")


def test_consultoria_de_ti_nao_compra_portal():
    assert modulos.modulos_pedidos("Serviços de consultoria em Tecnologia da Informação, com foco nos sistemas usados para "
                                   "transparência ativa e passiva (PNTP/ATRICON)") == []
    assert modulos.modulos_pedidos("Consultoria em tecnologia da informação e licença de uso do portal da transparência") \
        == ["Portal da transparência / LAI"]


def test_aplicativo_so_quando_se_compra_o_aplicativo():
    assert APP in modulos.modulos_pedidos("Solução composta por aplicativo móvel para os sistemas Android e iOS")
    assert APP not in modulos.modulos_pedidos("Disparos de mensagens via WhatsApp", "Conta WhatsApp API oficial, painel, app, setup")
    assert APP not in modulos.modulos_pedidos("Dispositivo portátil com sistema operacional Android versão 10")


def test_nome_do_orgao_nao_e_modulo():
    pedidos = modulos.modulos_pedidos("Infraestrutura em nuvem corporativa e segurança de ambiente tecnológico para a Assembleia "
                                      "Legislativa do Estado do Ceará", "Serviços de Hospedagem de Dados")
    assert pedidos == ["Hospedagem / nuvem / backup (como serviço à parte)", "Acesso remoto / segurança da informação"]


def test_ponto_e_processos():
    assert modulos.modulos_pedidos("Sistema de ponto baseado em plataforma web de gestão de pessoas para o controle de frequência") \
        == ["Ponto eletrônico / frequência"]
    assert modulos.modulos_pedidos("Gestão eletrônica de processos e documentos administrativos da Câmara, em modelo SaaS") \
        == ["Protocolo / processo eletrônico", "Gestão de documentos / digitalização"]


def test_documento_que_falta_vira_aviso():
    exige = {"atestado": "x", "balanco": "x", "falencia": "x"}
    s = habilitacao.situacao(True, exige, 1000, {})
    assert habilitacao.texto_juntar(s) == "Falta juntar: atestado, balanço, certidão de falência"
    tem = dict(atestado=True, balanco=True, falencia=True)
    assert habilitacao.situacao(True, exige, 1000, tem)["juntar"] == []
    assert habilitacao.texto_juntar(habilitacao.situacao(None, {}, 1000, {})) == "Documentos: ainda lendo o edital"


def _linha(cid, processo, numero, prazo):
    r = [None] * 16
    r[0], r[2], r[4], r[12] = cid, processo, prazo, numero
    return r


def test_m2a_repetida_no_pncp_pelo_numero_do_processo():
    prazo, outro = datetime(2027, 1, 7, 8, 59), datetime(2027, 1, 8, 9, 0)
    m = _linha("M2A-fae0", None, "PMPF.01.261126.PE", prazo)
    p = _linha("10462208000186-1-000036/2026", "PMPF.01.261126.PE.SME ", "PMPF.01.261126.PE.SME", prazo)
    assert duplicadas._m2a_pelo_processo([m, p]) == [("M2A-fae0", p[0])]
    p[4] = outro
    assert duplicadas._m2a_pelo_processo([m, p]) == []
