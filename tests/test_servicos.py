"""Quais licitações contam como sistemas (radar/servicos.py). Rodar: python -m pytest tests"""
from radar import servicos


def test_whatsapp_saas_maracanau():
    # Maracanaú, dispensa BLL até 23/12/2026: o objeto não diz "sistema"; o item diz SaaS
    obj = ("Contratação de empresa especializada para prestação de serviços de implantação, licenciamento e operação "
           "de disparos de mensagens personalizadas via whatsapp, incluindo infraestrutura para a Secretaria do Trabalho")
    itens = ("LICENCIAMENTO DA PLATAFORMA (SAAS/CPAAS): ASSINATURA MENSAL POR SECRETARIA, INCLUINDO USUÁRIOS ILIMITADOS, "
             "CONTA WHATSAPP API OFICIAL, PAINEL, APP, SETUP, SUPORTE E TREINAMENTO.")
    assert servicos.SISTEMAS in servicos.classificar(obj, itens)
    assert servicos.SISTEMAS in servicos.classificar(obj, "")


def test_licenciamento_de_veiculo_nao_e_sistema():
    assert servicos.SISTEMAS not in servicos.classificar("Pagamento de licenciamento anual dos veículos da frota",
                                                         "LICENCIAMENTO DE VEICULO")
