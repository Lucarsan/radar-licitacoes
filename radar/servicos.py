"""Licitações de serviço: classifica as licitações abertas nas categorias de serviço que a LK atende.

Não há catálogo nem margem: o radar só reconhece a categoria pelo objeto e pela descrição dos itens
e mostra o valor estimado pelo órgão.
"""
import re

from .normaliza import norm

# (grupo, [(categoria, regex obrigatória, regex que também precisa aparecer ou None, regex que exclui ou None)])
_MANUT = r"MANUTEN|CONSERT|REPARO|RECUPERAC|REVISA|ASSISTENCIA TECNICA|PREVENTIVA|CORRETIVA"
_AR = r"AR[ -]?CONDICIONADO|CONDICIONADORES? DE AR|SPLIT|CLIMATIZ"
_SOFTWARE = (r"SOFTWARE|\bSAAS\b|\bERP\b|\bAPLICATIVOS?\b|ANTIVIRUS|SUBSCRIC"
             r"|SISTEMAS? (INFORMATIZ|DE GESTAO|WEB|COMPUTACIONA|INTEGRADO)"
             r"|SOLUC(AO|OES) (INFORMATIZADA|DIGITA|TECNOLOGICA|DE SOFTWARE|INTEGRADA DE (GESTAO|SOFTWARE))"
             r"|LICENC(A|IAMENTO|AS) (ORIGINA|DE (USO|SOFTWARE|SISTEMA))|LOCACAO DE (SISTEMA|SOFTWARE)"
             r"|PLATAFORMA (WEB|DIGITAL|TECNOLOGICA|ONLINE|EDUCACIONAL|DE (GESTAO|ENSINO|CORRECAO|AVALIAC))"
             r"|CONSULTORIA EM TECNOLOGIA DA INFORMACAO|DESENVOLVIMENTO DE (SOFTWARE|SISTEMA|APLICATIVO|SITE|PORTAL)"
             r"|HOSPEDAGEM (DE (SITE|SISTEMA|DADOS|PORTAL)|EM NUVEM)|COMPUTACAO EM NUVEM|NUVEM (CORPORATIVA|PUBLICA|PRIVADA)"
             r"|(IMPLANTACAO|HOSPEDAGEM|MANUTENCAO) D[EO] (SITE|PORTAL)|SITES? (INSTITUCIONA|OFICIA)|PRONTUARIO ELETRONICO|GESTAO ELETRONICA DE"
             r"|WHATSAPP|CHATBOT|DISPAROS? DE MENSAGENS|ATENDIMENTO (VIRTUAL|AUTOMATIZADO)")
# Objetos que citam software mas são outra coisa: cartão de abastecimento, aparelho de raio-X, outsourcing de impressão,
# câmeras e compra de equipamento que vem com o programa junto
_NAO_SOFTWARE = (r"COMBUSTIV|ABASTECIMENTO|\bFROTA|RAIOS?[ -]X|RADIOLOG|TOMOGRAF|OUTSOURCING DE IMPRESS|IMPRESSAO,? COPIA"
                 r"|VIDEOMONITORAMENTO|\bCFTV\b|^AQUISICAO DE EQUIPAMENTOS"
                 # livros e marketing/redes sociais: citam "software", "plataforma digital" ou "site", mas não são sistema
                 r"|ACERVO BIBLIOGRAFICO|LIVROS DIDATICOS|FORNECIMENTO DE E-?BOOKS|MARKETING|SOCIAL MEDIA"
                 # equipamento ou equipe que vem com um programa junto: sala multissensorial, alarme, rádio PTT, apoio ao SUAS
                 r"|SALAS? MULTISSENSORIA|SISTEMA INTEGRADO DE SEGURANCA ELETRONICA|PUSH[ -]TO[ -]TALK"
                 r"|APOIO TECNICO, OPERACIONAL E ADMINISTRATIVO AO ACOMPANHAMENTO DOS SISTEMAS"
                 # som de evento, aparelho médico, irrigação, engenharia clínica e laboratório escolar (vistos nos estados vizinhos)
                 r"|SISTEMAS? (E EQUIPAMENTOS )?DE SONORIZACAO|ULTRASSONOGRAF|ECOCARDIOGRAF|ENGENHARIA CLINICA|SISTEMAS? DE IRRIGACAO|DIAGNOSTICO LABORATORIAL"
                 r"|^LOCACAO DE EQUIPAMENTOS|AMBIENTE TECNOLOGICO DE EDUCACAO CIENTIFICA"
                 r"|(GERENCIAMENTO|GESTAO)( OPERACIONAL)? D[AEO]S? (REDES|MIDIAS) SOCIAIS")

# O objeto manda: quando ele compra uma destas coisas, um "aplicativo" ou "software" perdido na descrição não faz dela sistema
# (31/12/2026: aparelho CPAP que "sincroniza com o aplicativo", linhas de celular, kit GNSS/RTK, som de plenário).
_OBJETO_NAO_SISTEMA = re.compile(
    r"\bCPAP\b|\bBIPAP\b"
    r"|(SERVICOS?|PLANOS?) DE TELEFONIA|TELEFONIA (MOVEL|FIXA)|\bLINHAS MOVEIS\b"
    # só no começo do objeto: controle de acesso ao Wi-Fi que traz o link junto é sistema (câmaras de Itapajé e Pindoretama)
    r"|^.{0,90}(CONEXAO (COM A|A|DE) INTERNET|LINKS? (DEDICADOS? )?(DE (ACESSO (A )?)?)?INTERNET)"
    r"|AQUISICAO.{0,60}\b(GNSS|RTK)\b"
    r"|HIPERCONVERG"
    r"|(INSTALACAO|MANUTENCAO|REESTRUTURACAO|AQUISICAO|EQUIPAMENTOS?)[^.;]{0,60}\bSONORIZACAO"
    r"|LABORATORIOS? (EDUCACIONA(L|IS) )?MOVE(L|IS)"
    r"|LOGISTICA INTEGRADA|OPERACAO LOGISTICA"
    r"|MATERIA(L|IS) (DE APOIO PEDAGOGICO|DIDATICO)|TEMATIZACAO DOS ESPACOS"
    r"|TRANSPORTE DE PASSAGEIROS"
    r"|(ASSISTENCIA TECNICA|MANUTENCAO|SUPORTE)( E SUPORTE)? (EM|DE|DOS) EQUIPAMENTOS DE INFORMATICA"
    r"|TESTES? DE INTRUSAO"
    # alimentar o sistema que o governo já tem é serviço de gente, não fornecimento de sistema (CADPREV, COLARE)
    r"|ALIMENTACAO (E GESTAO )?D[EO]S? SISTEMAS?\b|\bALIMENTACAO\b(?! ESCOLAR)[^.;]{0,120}\bNOS SISTEMAS\b"
    # equipamento, obra, material e serviço de outro ramo que os estados novos trouxeram (01/01/2027)
    r"|SISTEMAS? DE BOMBEAMENTO|TIRAS REAGENTES|REAGENTES, INSUMOS|FOTOVOLTAIC|\bWORKSTATIONS?\b|VIDEO ?WALL|NOBREAKS? (TRIFASICO|MODULAR)"
    r"|AQUISICAO (DE|CENTRALIZADA)[^.;]{0,90}\b(SMARTPHONES?|SWITCHES|STORAGE|COLETOR PORTATIL)|SWITCHES SAN|SERVIDORES X86"
    r"|FORNECIMENTO DE SERVIDOR FISICO|SERVIDOR DE ALTA PERFORMANCE|EXTENSAO DE GARANTIA|ACELERADOR LINEAR"
    r"|SUSCEPTIBILIDADE A ANTIMICROBIANOS|MICROBIOLOGIA CLINICA|SERVICOS MEDICOS ESPECIALIZADOS"
    r"|PASSAGENS AEREAS|BENEFICIOS DE VALE[ -]?ALIMENTACAO|(REALIZACAO|EXECUCAO)[^.;]{0,30} DE CONCURSO PUBLICO|AQUISICAO DE MAQUINAS"
    r"|SUSTENTACAO DA CENTRAL TELEFONICA|TELEFONIA (IP|CORPORATIVA)|OPENSCAPE|MOBILIARIO URBANO|DISTRIBUICAO DE ENERGIA ELETRICA"
    r"|SISTEMA DE GESTAO DA QUALIDADE NO"
    # 01/01/2027, avião da Polícia Civil do RS e o que mais veio junto
    r"|\bAERONAVES?\b[^.;]{0,40}\b(MATRICULA|BARON|PREFIXO)|RAMO AERONAUTICO|EXECUCAO DAS OBRAS|AQUISICAO DE TENIS"
    r"|CARTOES DE VALE|TRANSPORTE TERRESTRE OU AGENCIAMENTO|DESTINO FINAL DE RESIDUOS|ROBOTICA EDUCACIONAL"
    r"|LAUDOS DE ELETROCARDIOGRAMA|EXAMES OCUPACIONAIS|RASTREAMENTO E MONITORAMENTO ELETRONICO PARA VEICULOS"
    r"|CLOUD PBX|PABX (IP|EM NUVEM)|SERVICO ESPECIALIZADO DE CONTACT CENTER|WI-?FI COMO SERVICO|INFRAESTRUTURA (COMPLETA DE HARDWARE|DE REDE\.?$)"
    r"|AQUISICAO DE (PRODUTOS E )?EQUIPAMENTOS DE INFORMATICA|LEVANTAMENTOS TOPOGRAFICOS"
    # 01/01/2027, estados novos (SP, SC, RJ...): impressão, limpeza, trânsito, saúde, rádio e engenharia que citam um software
    r"|IMPRESSAO CORPORATIVA|OUTSOURCING DE IMPRESS|COPIA POLICROMATICA"
    r"|(PRESTACAO|EXECUCAO) D[EO]S? SERVICOS?( CONTINUADOS?| CONTINUOS?)? DE LIMPEZA"
    r"|MOTO ?BOMBA|\bKITS? DPA\b|PROTESES? (DENTARI|ODONTOLOGIC)|\bCONSULTAS MEDICAS|TELECONSULTAS MEDICAS[^.;]{0,140}PROFISSIONAIS MEDICOS"
    r"|EQUIPAMENTOS[^.;]{0,60}\bFISCALIZACAO ELETRONICA|CONTROLE DE VELOCIDADE E FISCALIZACAO"
    r"|EQUIPAMENTOS DE COMUNICACAO DIGITAL|MONITORAMENTO METEOROLOGICO|STOP MOTION"
    r"|(AQUISICAO|FORNECIMENTO)( PARCELAD[AO])? DE CAMERAS\b|MONITORAMENTO COM CAMERAS|TRANSMISSAO ONLINE E GRAVACAO DIGITAL DE VIDEO"
    r"|FORNECIMENTO DESSES MEDICAMENTOS|LICENCIAMENTO DE SISTEMAS VIARIOS"
    r"|APOIO AO ACOMPANHAMENTO[^.;]{0,80}GERENCIAMENTO DE OBRAS|GERENCIAL A UNIDADE EXECUTORA DO PROGRAMA|CONTROLADOR LOGICO PROGRAMAVEL"
    r"|CONSULTORIA TECNICA ESPECIALIZADA NAS AREAS ORCAMENTARIA|DEMARCACAO TOPOGRAFICA"
    r"|GUARDA EXTERNA|SD-?WAN|DESKTOPS VIRTUAIS|AUTOMACAO DO SISTEMA INTEGRADO DE MOBILIDADE|SERVICOS COMERCIAIS CONTINUOS|SUSTENTACAO DA INFRAESTRUTURA DE HARDWARE")

# Conserto de coisa física: fala em manutenção e em peças, e o software só aparece na lista do que vem junto
# ("fornecimento de ferramental, softwares, equipamentos"). Se o objeto cita sistema, plataforma ou licença, não mexe.
_CONSERTO = re.compile(r"(?s)^(?=.*\bMANUTENCAO\b)(?=.*\b(PECAS|FERRAMENTAL)\b)"
                       r"(?!.*\b(SISTEMAS?|PLATAFORMAS?|SOLUC(AO|OES)|LICENCAS?|LICENCIAMENTO|SAAS|APLICATIVOS?|PONTO)\b)")


def objeto_de_outra_coisa(objeto):
    o = norm(objeto or "")
    return bool(_OBJETO_NAO_SISTEMA.search(o) or _CONSERTO.search(o))


GRUPOS = [
    ("Climatização e refrigeração", [
        ("Ar-condicionado – manutenção e limpeza", _AR, _MANUT + r"|LIMPEZA|HIGIENIZ", r"VEICUL|AMBULANC|ONIBUS"),
        ("Ar-condicionado – instalação/desinstalação", _AR, r"INSTALAC|DESINSTALAC|REMANEJ|REMOCAO", r"VEICUL|AMBULANC|ONIBUS"),
        ("Refrigeração (geladeira, bebedouro, freezer)", r"GELADEIRA|REFRIGERADOR|BEBEDOURO|FREEZER|CAMARA FRIA|FRIGOBAR",
         _MANUT, None),
    ]),
    ("Manutenção predial", [
        ("Manutenção predial geral (pequenos reparos)",
         r"MANUTENCAO PREDIAL|PEQUENOS REPAROS|REPAROS PREDIAIS|MANUTENCAO E CONSERVACAO (DE|DOS|DAS) (PREDIOS|IMOVEIS|ESCOLAS|UNIDADES)"
         r"|INSTALACOES (ELETRICAS|HIDRAULICAS|PREDIAIS)|ELETRICA E HIDRAULICA|HIDRAULICA E ELETRICA", None, None),
        ("Portas, portões, grades e serralheria", r"SERRALHERIA|\bPORTOES?\b|GRADES? (DE PROTECAO|METALICA|DE FERRO)|GRADIL|ESQUADRIA|FECHADURA|\bPORTAS? (DE )?(VIDRO|ACO|ENROLAR|MADEIRA)",
         None, None),
        ("Pintura e demarcação", r"PINTURA|DEMARCAC|SINALIZACAO HORIZONTAL", None, r"TINTAS? (PARA|ACRILICA|LATEX)"),
        ("Forro, telhado, piso e alvenaria", r"\bFORRO|TELHADO|\bTELHAS\b|\bCOBERTA\b|ALVENARIA|\bPISOS?\b|REVESTIMENTO CERAMICO|IMPERMEABILIZ",
         None, r"PISO[ -]TETO|PERSIANA"),
    ]),
    ("Limpeza e saneamento", [
        ("Limpeza de reservatório / caixa d'água", r"RESERVATORIO|CAIXAS? D.?AGUA|CISTERNA", r"LIMPEZA|HIGIENIZ|DESINFEC", None),
        ("Limpeza de fossa e desobstrução", r"FOSSA|DESOBSTRU|DESENTUP|LIMPA[ -]?FOSSA|ESGOTAMENTO SANITARIO", None, None),
        ("Limpeza, asseio e conservação predial",
         r"LIMPEZA,? ASSEIO|ASSEIO E CONSERVACAO|LIMPEZA E CONSERVACAO|CONSERVACAO PREDIAL|LIMPEZA PREDIAL|LIMPEZA (DE|DOS|DAS) (PREDIOS|AMBIENTES|UNIDADES)",
         None, None),
    ]),
    ("Áreas verdes", [
        ("Capina, roçagem, jardinagem e poda", r"CAPINA|ROCAGEM|ROCADA|ROCO\b|JARDINAGEM|PODA|PAISAGISM|AREAS VERDES", None, None),
    ]),
    ("Gráfica e comunicação visual", [
        ("Impressos gráficos (apostilas, agendas, blocos, folders)",
         r"\bGRAFIC|IMPRESSOS|APOSTILA|\bAGENDAS?\b|FOLDER|PANFLET|CARTILHA|BLOCOS? DE (ANOTAC|RECEITU|REQUISIC|NOTAS)|CARTAZ|CONFECCAO DE (LIVROS|REVISTAS|CALENDARIOS)",
         None, None),
        ("Banners, placas, adesivos e comunicação visual",
         r"BANNER|ADESIVOS? (PERSONALIZ|VINIL|IMPRESS|DE PAREDE|DE PISO|DE PORTA)|ADESIVAC|ADESIVAGEM|COMUNICACAO VISUAL|\bFAIXAS\b|LETREIRO|OUTDOOR|PLOTAGEM|\bLONAS?\b|PLACAS? (DE )?(IDENTIFICAC|SINALIZAC|INAUGURAC|OBRA|ACRILIC|ACM|PVC|ALUSIVA|INDICATIVA)",
         None, None),
        ("Crachás, cordões e carimbos", r"CRACHA|CORDOES|CORDAO|CARIMBO", None, None),
    ]),
    ("Tecnologia e segurança eletrônica", [
        ("Software / sistemas / licenças", _SOFTWARE, None, _NAO_SOFTWARE),
        ("Manutenção de impressoras e informática",
         r"IMPRESSORA|COMPUTADOR|NOTEBOOK|INFORMATICA|EQUIPAMENTOS DE (TI|TIC)|NOBREAK|RECARGA DE (CARTUCHO|TONER)|OUTSOURCING DE IMPRESS",
         _MANUT + r"|OUTSOURCING|LOCACAO|RECARGA", None),
        ("Câmeras / CFTV / alarme", r"CFTV|CAMERAS?\b|VIDEOMONITORAMENTO|MONITORAMENTO ELETRONICO|ALARME|CIRCUITO FECHADO", None, None),
    ]),
    ("Mão de obra", [
        ("Terceirização de mão de obra / apoio administrativo",
         r"MAO DE OBRA|TERCEIRIZ|APOIO ADMINISTRATIVO|POSTOS? DE TRABALHO|DEDICACAO EXCLUSIVA|RECEPCIONISTA|COPEIRA|AUXILIAR DE SERVICOS GERAIS",
         None, None),
        ("Vigilância e segurança", r"VIGILANCIA|SEGURANCA PATRIMONIAL|VIGILANTE|\bVIGIAS?\b|PORTARIA",
         None, r"VIGILANCIA (SANITARIA|EPIDEMIOLOGICA|EM SAUDE|AMBIENTAL|SOCIOASSISTENCIAL|NUTRICIONAL)"),
    ]),
    ("Consertos diversos", [
        ("Manutenção de equipamentos diversos", r"(MANUTENCAO|CONSERTO|REPARO|ASSISTENCIA TECNICA)[A-Z ,]{0,40}(EQUIPAMENTOS|MAQUINAS|APARELHOS)",
         None, None),
        ("Instrumentos musicais e equipamentos de som (conserto)",
         r"INSTRUMENTOS? MUSICA|EQUIPAMENTOS? DE (SOM|AUDIO)|APARELHOS? DE SOM|SONORIZAC|CAIXAS? DE SOM", _MANUT + r"|AFINAC", None),
    ]),
]

CATEGORIAS = [c for _, cs in GRUPOS for c, *_ in cs]
# A categoria que o portal mostra nas oportunidades (o portal é só de sistemas)
SISTEMAS = "Software / sistemas / licenças"
# Parte de produtos (radar de itens, catálogo, fornecedores, alertas e resumo do Telegram): desligada
PRODUTOS_LIGADO = False
# Modalidades buscadas só para serviços (4 = concorrência eletrônica): reformas e manutenção costumam sair assim.
# Não entram no radar de produtos nem nos alertas.
MODALIDADES_EXTRAS = [4]
_REGRAS = [(c, re.compile(a), re.compile(b) if b else None, re.compile(x) if x else None) for _, cs in GRUPOS for c, a, b, x in cs]
# Categorias que contam mesmo quando o objeto diz "aquisição" (são confecção sob encomenda)
# e software (licença comprada é software do mesmo jeito: "aquisição de licenças Kaspersky")
_PRODUZIDOS = {"Impressos gráficos (apostilas, agendas, blocos, folders)",
               "Banners, placas, adesivos e comunicação visual", "Crachás, cordões e carimbos",
               "Software / sistemas / licenças"}
_SERVICO = re.compile(r"SERVIC|MANUTEN|PRESTAC|CONTRATACAO DE EMPRESA|EMPRESA ESPECIALIZADA|CONFECC|LICENCIAMENTO|INSTALAC|CONSERTO|LOCACAO DE (SISTEMA|SOFTWARE)|TERCEIRIZ")
_AQUISICAO = re.compile(r"^(\[[A-Z]+\] - )?(.{0,80}(REGISTRO DE PRECOS?|SELECAO DE (MELHOR )?PROPOSTA).{0,60})?"
                        r"(AQUISIC|COMPRA|FORNECIMENTO DE (MATERIA|PRODUTO|GENERO|BENS)|MATERIA(L|IS) DE|GENEROS)")
_FORA = re.compile(r"LOCACAO DE (VEICULO|MAQUINA|CAMINH|TRATOR|AMBULANC|ONIBUS)|FUNERA|TRANSPORTE ESCOLAR")
_GENERICAS = {"Manutenção de equipamentos diversos", "Manutenção predial geral (pequenos reparos)",
              "Terceirização de mão de obra / apoio administrativo"}


# licenciamento/assinatura de plataforma também é serviço (SaaS): "LICENCIAMENTO DA PLATAFORMA (SAAS): ASSINATURA MENSAL"
_LINHA_SERVICO = re.compile(r"SERVIC|MANUTEN|CONSERT|REPARO|CONFECC|INSTALACAO DE|PRESTACAO|LICENCIAMENTO|ASSINATURA")


def _casa(texto, regras, obj=""):
    """Categorias que casam com o texto. A exclusão vale também para o objeto: um item que diz "locação de sistema"
    não faz de uma locação de raio-X uma licitação de software."""
    out = []
    for cat, a, b, x in regras:
        if a.search(texto) and (not b or b.search(texto)) and not (x and (x.search(texto) or x.search(obj))):
            out.append(cat)
    return out


def classificar(objeto, itens=""):
    """Categorias da licitação, já sem a de sistemas quando o objeto compra outra coisa (_OBJETO_NAO_SISTEMA)."""
    out = _classificar(objeto, itens)
    if SISTEMAS in out and objeto_de_outra_coisa(objeto):
        out = [c for c in out if c != SISTEMAS]
    return out


def _classificar(objeto, itens=""):
    """Categorias de serviço da licitação (lista vazia = não é serviço que a LK atende).

    O objeto manda. A descrição dos itens só entra quando o objeto é genérico (ex.: "Manutenção e conservação
    de máquinas e equipamentos") e, mesmo assim, só as linhas que descrevem serviço."""
    obj = norm(objeto or "")
    if _FORA.search(obj):
        return []
    aquisicao = bool(_AQUISICAO.search(obj)) and not re.search(r"^.{0,60}SERVIC", obj)
    servico = bool(_SERVICO.search(obj)) and not aquisicao
    produzidos = [r for r in _REGRAS if r[0] in _PRODUZIDOS]
    out = _casa(obj, _REGRAS if servico else produzidos)
    if out and not set(out) <= _GENERICAS:
        return out
    linhas = [ln for ln in norm(itens or "").split(" | ") if _LINHA_SERVICO.search(ln)]
    if aquisicao:  # só serviço gráfico/comunicação visual pedido como item de serviço
        linhas = [ln for ln in linhas if "SERVIC" in ln]
    extra = _casa(" | ".join(linhas), _REGRAS if not aquisicao else produzidos, obj) if linhas else []
    return out + [c for c in extra if c not in out]
