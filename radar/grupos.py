"""Grupos das Oportunidades: em que gaveta cada licitação entra, para olhar por assunto e não uma por uma.

Cada licitação entra em um grupo só. Manda o que o órgão escreveu no objeto; quando o objeto não diz ("LOCAÇÃO DE SOFTWARES"),
valem os módulos reconhecidos e depois os itens. O que pede vários sistemas da administração junta fica em ERP. O que não couber
em nenhum fica em OUTROS, à vista no fim da lista.
"""
import re

from . import modulos
from .normaliza import norm

ERP = "Gestão pública integrada"
OUTROS = "Outros sistemas"

_ERP = re.compile(r"GESTAO (INTEGRADA )?(PUBLICA|MUNICIPAL|GOVERNAMENTAL)|ERP GOVERNAMENTAL|\bSIAFIC\b|ADMINISTRACAO PUBLICA, EM CONFORMIDADE|"
                  r"SISTEMAS INFORMATIZADOS DIVERSOS|ADMINISTRACAO DE SECRETARIAS")
# os módulos da administração: pedir três ou mais deles é comprar o sistema integrado
_ADMIN = {"Contabilidade pública (SIM/TCE, MSC, SICONFI)", "Folha de pagamento / RH", "Patrimônio", "Almoxarifado / estoque",
          "Frota / combustível", "Licitações e compras", "Administração tributária (IPTU, ISS, dívida ativa)",
          "Portal da transparência / LAI", "Protocolo / processo eletrônico"}

# (grupo, o que o objeto diz, módulos que levam a ele). Vale o primeiro: os mais específicos vêm antes.
_GRUPOS = [(g, re.compile(r), mods) for g, r, mods in [
    ("Nuvem, backup e segurança", r"COMPUTACAO EM NUVEM, COMPREENDENDO|INFRAESTRUTURA COMPUTACIONAL|\bIAAS\b|^.{0,70}(BACKUP|SEGURANCA DA INFORMACAO)|HOSPEDAGEM DE TI|SUPORTE TECNICO PARA O SGBD",
     set()),
    ("Assistência social", r"POLITICA DE ASSISTENCIA SOCIAL|(DO|PRONTUARIO) SUAS\b|CADASTRO UNICO|CADUNICO", {"Gestão da assistência social / CadÚnico"}),
    ("Câmaras e sessões", r"(ATIVIDADES|PROCESSO|GESTAO|ATOS) LEGISLATIV|SESSOES (PLENARIAS|LEGISLATIVAS)|VOTACAO|ELABORACAO DE ATAS?\b"
     r"|TRANSMISSAO (ONLINE|AO VIVO)",
     {"Gestão legislativa (proposituras, pautas, atas)", "Votação e presença eletrônica / painel", "Transmissão de sessões"}),
    ("Saúde", r"SAUDE (PUBLICA|MUNICIPAL|DIGITAL)|GESTAO (DE|DA|EM) SAUDE|APLICADA A SAUDE|PRONTUARIO|HOSPITALAR|TELEMEDICINA|TELECONSULTA|AMBULANCIA|\bSAMU\b"
     r"|\bPACS\b|REGULACAO DO SERVICO|ATENCAO (PRIMARIA|BASICA)|SERVICOS DE SAUDE",
     {"Prontuário eletrônico / gestão de unidades", "Regulação / agendamento / painel de chamada", "Atenção primária / e-SUS / indicadores"}),
    ("Ponto eletrônico", r"RELOGIOS? (ELETRONICOS? )?(DE|PARA REGISTRO DE) (PONTO|FREQUENCIA)|COLETOR(ES)? DE PONTO|CONTROLE ELETRONICO DE PONTO"
     r"|REGISTRADORES ELETRONICOS DE PONTO|(CONTROLE|REGISTRO) DE (FREQUENCIA|PONTO)|PONTO (ELETRONICO|BIOMETRICO)|REGISTRO ELETRONICO DE PONTO",
     {"Ponto eletrônico / frequência"}),
    ("Educação", r"GESTAO ?(ESCOLAR|EDUCACIONAL|ACADEMICA)|ADMINISTRACAO ACADEMICA|(TECNOLOGIA|PLATAFORMA) EDUCACIONAL|ESTUDANTES|MATERIAIS ESCOLARES"
     r"|OBJETOS DE APRENDIZAGEM|AREA DA EDUCACAO|SECRETARIA MUNICIPAL DE EDUCACAO",
     {"Gestão escolar / educacional", "Auxílio escolar (material e uniforme)"}),
    ("Água e esgoto", r"\bAGUA\b.{0,20}ESGOTO|FATURAS? DE AGUA|GESTAO COMERCIAL DE", {"Gestão comercial de água (faturamento, leitura)"}),
    ("Previdência dos servidores", r"GESTAO PREVIDENCIARIA|(SISTEMA|CENSO)[^.;]{0,40}PREVIDENCIARI", {"RPPS / previdência"}),
    ("Folha e consignado", r"CONSIGNA(DO|VE|VEL|VEIS|CAO)\b|FOLHA DE PAGAMENTO|E-?SOCIAL", {"Folha de pagamento / RH"}),
    ("Cadastro imobiliário e mapas", r"(CADASTR\w*|ACERVO|BASE \w*)[^.;]{0,20} IMOBILIARI|IMOBILIARI[AO] E|RECADASTRAMENTO|GEOPROCESS|GEORREF|WEBGIS|AEROLEVANT|AEROFOTO"
     r"|MULTIFINALITARIO|PLANTA GENERICA|REGULARIZACAO FUNDIARIA|VALORES DE REFERENCIA PARA IMPOSTOS", {"Cadastro imobiliário / geoprocessamento"}),
    ("Tributos e nota fiscal", r"\bISSQ?N?\b|NFS-?E|TRIBUTA|FISCALIZACAO PROPRIA MUNICIPAL|SOBRE SERVICOS DE QUALQUER",
     {"Administração tributária (IPTU, ISS, dívida ativa)", "NFS-e / nota fiscal eletrônica", "Portal do contribuinte / REDESIM / alvarás"}),
    ("Atendimento e WhatsApp", r"SUPERAPP|OUVIDORIA|WHATSAPP BUSINESS|CHATBOT|OMNICHANNEL|CENTRAL DE ATENDIMENTO|CONTACT CENTER|ATENDIMENTO (AO CIDADAO|DIGITAL)"
     r"|FEEDBACK|MENSAGENS", {"e-SIC / ouvidoria", "Carta de serviços"}),
    ("Trânsito e estacionamento", r"ESTACIONAMENTO|(INTEGRADO DE|URBANA E) MOBILIDADE|FINANCIAMENTO DE VEICULOS|ZONA AZUL", set()),
    ("Jurídico e procuradoria", r"PROCESSOS JUDICIAIS|PROCURADORIA|DOCUMENTOS JURIDICOS", set()),
    ("Compras e contratos", r"PLATAFORMA ELETRONICA DE LICITAC|COTACOES|PESQUISA DE PRECO|BANCO DE PRECOS|PLANEJAMENTO DAS CONTRATACOES|GESTAO DE CONTRATOS",
     {"Licitações e compras", "Pesquisa de preços / banco de preços", "Plano de Contratações Anual (PCA)", "Estudo Técnico Preliminar (ETP)",
      "Termo de referência / DFD", "Mapa / gestão de riscos", "Gestão e fiscalização de contratos",
      "Dispensa eletrônica (plataforma de disputa)", "Publicação no PNCP / atas"}),
    ("Site, transparência e e-mail", r"PORTAL DA TRANSPARENCIA|DIARIO OFICIAL|CORREIO ELETRONICO|\bSITES?\b(?!,)|PORTAL INSTITUCIONAL",
     {"Site oficial", "Portal da transparência / LAI", "E-mail institucional", "Diário oficial eletrônico"}),
    ("Documentos e processos", r"DOCUMENT(AL|OS) |GED\b|DIGITALIZAC|PROCESSOS (DIGITAIS|ADMINISTRATIVOS)|PROCESSO DIGITAL|GESTAO ?DOCUMENTAL",
     {"Gestão de documentos / digitalização", "Protocolo / processo eletrônico", "Assinatura eletrônica/digital"}),
    ("Desenvolvimento e equipe de TI", r"(DESENVOLVIMENTO|SUSTENTACAO)[^.;]{0,60}(SOFTWARE|SISTEMAS)|PERFIL PROFISSIONAL|POSTOS DE TRABALHO|CUSTOMIZACAO DE SOFTWARE"
     r"|PROGRAMAS DE INFORMATICA|SOLUCOES DIGITAIS", set()),
    ("Inteligência artificial", r"INTELIGENCIA ARTIFICIAL", {"Inteligência artificial"}),
    ("Patrimônio, estoque e frota", r"GESTAO PATRIMONIAL|AFETOS A AVIACAO|ALMOXARIFADO|PATRIMONIAIS",
     {"Patrimônio", "Almoxarifado / estoque", "Frota / combustível"}),
    ("Obras e meio ambiente", r"GESTAO URBANA|DEMANDAS URBANAS|LICENCIAMENTO AMBIENTAL", {"Licenciamento ambiental / obras"}),
    ("Nuvem, backup e segurança", r"(?!)", {"Hospedagem / nuvem / backup (como serviço à parte)", "Acesso remoto / segurança da informação"}),
    (ERP, r"CONTABILIDADE PUBLICA", {"Contabilidade pública (SIM/TCE, MSC, SICONFI)", "Controle interno / auditoria", "Apuração de custos"}),
]]
NOMES = [*dict.fromkeys([ERP] + [g for g, _, _ in _GRUPOS]), OUTROS]


def grupo(objeto, pedidos=(), itens=""):
    """O grupo da licitação, dado o objeto, os módulos reconhecidos (ou corrigidos à mão) e os itens."""
    o = norm(objeto or "")
    pedidos = [m for m in pedidos if m != modulos.FORA]
    if _ERP.search(o) or len(_ADMIN & set(pedidos)) >= 3:
        return ERP
    for g, r, _ in _GRUPOS:
        if r.search(o):
            return g
    for g, _, mods in _GRUPOS:
        if mods & set(pedidos):
            return g
    i = norm(itens or "")
    return next((g for g, r, _ in _GRUPOS if r.search(i)), OUTROS)
