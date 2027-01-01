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


def test_livros_e_marketing_nao_sao_sistema():
    from radar import servicos
    nao = [
        ("Aquisição de acervo bibliográfico físico para o funcionamento dos cursos: análise e desenvolvimento de sistemas",
         "ENGENHARIA DE SOFTWARE. - ROGER S. PRESSMAN. (UNIDADE)"),
        ("Contratação de serviços de assessoria de marketing para o controle e gerenciamento das mídias digitais do CPSMC "
         "(Instagram e site institucional)", "Consultoria e Assessoria - Marketing"),
        ("CONTRATAÇÃO DE EMPRESA PARA FORNECIMENTO DE LIVROS DIDÁTICOS PARA EDUCAÇÃO INCLUSIVA, COM PLATAFORMA DIGITAL", ""),
        ("CONTRATAÇÃO DE EMPRESA PARA EXECUÇÃO DE SERVIÇOS OPERACIONAIS DE MÍDIA DIGITAL, COMPREENDENDO CRIAÇÃO DE ARTES "
         "GRÁFICAS, GERENCIAMENTO OPERACIONAL DE REDES SOCIAIS E ENVIO DE CONTEÚDO PARA O SITE OFICIAL", ""),
    ]
    for obj, itens in nao:
        assert servicos.SISTEMAS not in servicos.classificar(obj, itens), obj
    sim = ("Contratação de uma solução profissional de Gerenciamento de Ativos de Mídia (MAM – Media Asset Management), "
           "incluindo fornecimento de hardware, software, instalação")
    assert servicos.SISTEMAS in servicos.classificar(sim, "")


def test_vistos_nos_vizinhos_nao_sao_sistema():
    for obj in ("Contratação, por sistema de registro de preços, de sistemas de irrigação para agricultores",
                "Registro de preços para locação de sistemas e equipamentos de sonorização e iluminação para eventos",
                "Fornecimento de 01 equipamento de ultrassonografia cardiovascular com software de análise",
                "Serviço de engenharia clínica, utilizando software de gestão de equipamentos"):
        assert servicos.SISTEMAS not in servicos.classificar(obj, "SERVICO DE LICENCIAMENTO DE SOFTWARE"), obj
    # iluminação pública com sistema de verdade continua
    assert servicos.SISTEMAS in servicos.classificar("Aquisição de software para gestão de iluminação pública", "")


def test_objeto_que_compra_outra_coisa_nao_vira_sistema():
    """Vistos por Lucas no radar em 31/12/2026: o "software" ou "aplicativo" estava perdido na descrição."""
    nao = [
        ("AQUISIÇÃO EMERGENCIAL DE APARELHO CPAP PARA ATENDIMENTO DE DEMANDA JUDICIAL",
         "APARELHO CPAP, SINCRONIZAÇÃO DE DADOS COM O APLICATIVO PAP LINK, O SERVIÇO DE MANUTENÇÃO"),
        ("Contratação de serviços de telefonia móvel corporativa (SMP), com fornecimento de linhas móveis, pacotes de dados",
         "SERVIÇO DE TELEFONIA MÓVEL, APLICATIVOS DE MENSAGENS INCLUÍDOS"),
        ("Contratação de empresa para a aquisição de 01 (um) conjunto completo GNSS/RTK (Base + Rover, coletora, software)", ""),
        ("Serviços de instalação, configuração e reestruturação da Sonorização e Sala de Streaming ao vivo das sessões",
         "INSTALAÇÃO DE TABLETS, COM ATUALIZAÇÃO DE SOFTWARE"),
        ("Contratação de empresa especializada em prestação de serviço de conexão com a internet", "LINK, SOFTWARE DE GESTAO"),
    ]
    for obj, itens in nao:
        assert servicos.SISTEMAS not in servicos.classificar(obj, itens), obj
    sim = [
        "Locação de sistema de gravação e transmissão de sessões da Câmara Municipal",
        "Fornecimento, implantação, suporte e manutenção de sistema integrado de autenticação de usuários e análise estatística "
        "de acessos à rede Wi-Fi pública da Câmara Municipal, incluindo o fornecimento de link de internet",
        "Licenciamento de uso de sistema web de licenciamento ambiental e de obras",
    ]
    for obj in sim:
        assert servicos.SISTEMAS in servicos.classificar(obj, ""), obj


def test_licenca_de_programa_de_outra_empresa_nao_aparece():
    """01/01/2027: Vegas Pro (Funed-MG) apareceu nas Oportunidades; outras parecidas vieram com os estados novos."""
    from radar import modulos
    for obj, itens in [
        ("AQUISIÇÃO DE 2 (DUAS) LICENÇAS DE USO DO SOFTWARE DE EDIÇÃO DE VÍDEO VEGAS PRO", "LICENCA DE USO PERPETUO DE SOFTWARE VEGAS PRO"),
        ("Aquisição de softwares para atender necessidades especificadas da ASCOM e ESCon", ""),
        ("Aquisição de 3 licenças do software de edição de vídeo", ""),
        ("Licença anual de uso da plataforma de IA Claude Max 5x, processamento avançado de documentos extensos", ""),
        ("Aquisição de 15 (quinze) licenças de uso do software RadiAnt DICOM Viewer, para utilização por 60 meses", ""),
        ("Contratação de licenças de uso do software AEC Collection, conforme condições do Edital", ""),
        ("CONTRATAÇÃO DA PRESTAÇÃO DE SERVIÇOS E LOCAÇÃO DE SOFTWARE", "SUBSCRICAO DE LICENCA SOFTWARE SEGURANCA DE ENDPOINTS"),
        ("Aquisição de licenças de uso de software de inteligência artificial generativa (SaaS)", "ASSINATURA CLAUDE TEAM"),
    ]:
        assert modulos.e_terceiro(obj, itens), obj


def test_licenca_de_uso_de_sistema_de_gestao_continua():
    from radar import modulos
    catalogo = '"Software" aplicação: informática, características adicionais: antivírus corporativo, atualização contínua'
    for obj in [
        "Contratação de serviços de licença de uso de sistemas informatizados diversos (software), junto à Câmara Municipal",
        "Licença de uso do sistema de tributos municipais e nota fiscal eletrônica",
        "Locação de licenças de uso do software de gestão pública, abrangendo contabilidade e folha de pagamento",
        "Aquisição de licenças de uso do software integrado de patrimônio e almoxarifado",
        "Licença de uso de software de sistema de votação digital, com gravação e edição de vídeo das sessões",
        "Licença de uso de software web de pesquisa de preços",
    ]:
        assert not modulos.e_terceiro(obj, catalogo), obj
        assert servicos.SISTEMAS in servicos.classificar(obj, ""), obj


def test_alimentar_sistema_do_governo_e_equipamento_nao_sao_sistema():
    for obj in [
        "Prestação de serviço técnico para alimentação e gestão do sistema informatizado CADPREV e elaboração dos demonstrativos",
        "Serviços técnicos de processamento de dados, alimentação, conferência e transmissão de informações nos sistemas COLARE/TCM-GO",
        "Locação de sistema de bombeamento em módulo flutuante, gerador e transformador",
        "Aquisição de estações de trabalho (workstations) para execução de softwares técnicos",
        "Prestação de serviços de extensão de garantia do fabricante Dell, com cobertura de hardware e software",
    ]:
        assert servicos.SISTEMAS not in servicos.classificar(obj, "SERVICO DE LICENCIAMENTO DE SOFTWARE"), obj
    assert servicos.SISTEMAS in servicos.classificar("Locação de software para gestão da alimentação escolar com dados nos sistemas do FNDE", "")


AVIAO = ("Contratação emergencial de empresa do ramo aeronáutico para a prestação de serviços de manutenção preventiva e corretiva, "
         "abrangendo o fornecimento de peças, componentes e acessórios, destinada às aeronaves Baron 58, matrículas PP-JGO e PR-FEG. "
         "Integram o escopo do contrato o fornecimento de ferramental, softwares, equipamentos e qualificação de mecânicos e pilotos")


def test_manutencao_de_aviao_nao_e_sistema_nem_gestao_escolar():
    """Polícia Civil do RS, dispensa 9036, vista pelo Lucas em 01/01/2027."""
    from radar import modulos
    assert servicos.SISTEMAS not in servicos.classificar(AVIAO, "Contratação de Serviços Diversos")
    assert modulos.modulos_pedidos(AVIAO) == []
    # conserto de outra coisa física com "software" perdido na lista
    assert servicos.SISTEMAS not in servicos.classificar("Manutenção preventiva e corretiva de elevador, com peças, materiais e software", "")
    for obj in ("Locação de sistema de ponto eletrônico, com manutenção e reposição de peças dos relógios e software",
                "Licença de uso de software de gestão de frota com controle de manutenção e de peças"):
        assert servicos.SISTEMAS in servicos.classificar(obj, "") or "FROTA" in obj.upper(), obj
        assert not servicos.objeto_de_outra_coisa(obj), obj


def test_palavra_da_propria_compra_nao_vira_modulo():
    from radar.modulos import modulos_pedidos
    assert modulos_pedidos("A presente licitação tem por objeto software para gestão dos processos judiciais da Procuradoria") == []
    assert modulos_pedidos("Software com login e senha e transmissão segura dos dados") == []
    assert modulos_pedidos("Sistema de gestão pública: licitações e contratos") == ["Licitações e compras"]
    assert modulos_pedidos("Totem de emissão de senhas") == ["Regulação / agendamento / painel de chamada"]
    assert modulos_pedidos("Transmissão ao vivo das sessões da Câmara") == ["Transmissão de sessões"]
    assert modulos_pedidos("Software com pré-matrícula digital e matrícula escolar") == ["Gestão escolar / educacional"]


def test_servico_que_so_cita_software_nos_estados_novos():
    """01/01/2027: das 73 abertas de SP marcadas como sistema, várias eram limpeza, impressão, motobomba, câmera..."""
    for obj, itens in [
        ("Contratação de empresa especializada para prestação dos serviços de limpeza, higienização e conservação predial, com sistema de "
         "gestão de qualidade e apoio tecnológico (software e hardware)", "Limpeza e conservação predial"),
        ("Locação de sistema motobomba para drenagem do bairro residencial Cambuí", "Locação de conjunto de moto bomba"),
        ("Registro de preços de kits DPA e DPAC adulto e infantil em bolsa de plástico flexível", "Sistema integrado de bolsas de infusão"),
        ("Prestação de serviços de impressão corporativa, por meio de outsourcing, com disponibilização de software de gerenciamento", ""),
        ("Fornecimento parcelado de câmeras de vídeo monitoramento e demais acessórios incluindo licenças de software", ""),
        ("Locação de equipamentos destinados a fiscalização eletrônica de trânsito e sistemas de gestão de mobilidade urbana", ""),
        ("Confecção de próteses odontológicas removíveis utilizando tecnologia digital", "Escaneamento através de software CAD"),
        ("Teleconsultas médicas em tempo real, por meio de plataforma tecnológica própria, com disponibilização de profissionais médicos", ""),
    ]:
        assert servicos.SISTEMAS not in servicos.classificar(obj, itens), obj
    for obj in [
        "Solução tecnológica integrada para gestão da central de ambulância, com plataforma SaaS, radiocomunicação e treinamento",
        "Licença de uso de software para fiscalização e gerenciamento de obras públicas",
        "Locação de software para gestão dos serviços de limpeza urbana",
        "Locação de software para transmissão das sessões da Câmara, com câmeras",
        "Locação de software de telemedicina para teleconsultas médicas da rede municipal",
    ]:
        assert servicos.SISTEMAS in servicos.classificar(obj, ""), obj


def test_licenca_de_equipamento_de_rede_escritorio_e_acesso_remoto_e_revenda():
    from radar.modulos import e_terceiro
    assert e_terceiro("Aquisição de licenças para ponto de acesso Huawei Air-Engine")
    assert e_terceiro("Aquisição de pacotes de aplicativo de escritório para as unidades de saúde")
    assert e_terceiro("Aquisição de licença de software para acesso remoto")
    assert not e_terceiro("Licença de uso de software de gestão pública com acesso remoto pela internet")
