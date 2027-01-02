"""Módulos do sistema de governo: em que estado cada um está e quais licitações de sistemas abertas dá para disputar.

- O catálogo (45 módulos + "Requisitos gerais") e os requisitos que se repetem nos TRs vêm de
  db/modulos_2026.json.gz, tirado de 959 termos de referência de sistemas do Ceará em 2026
  (analises/requisitos_por_modulo_2026.xlsx). Entra no banco uma vez; depois estado e requisitos marcados
  ficam no banco.
- Cada licitação de sistemas aberta (categoria "Software / sistemas / licenças") é lida pelo objeto e pelos
  itens e ganha a lista de módulos que pede. Pode ser corrigida à mão na página dos módulos.
- Situação: "pode" (todos os módulos pedidos estão prontos), "quase" (falta um), "longe" (faltam dois ou mais),
  "sem_modulo" (o radar não reconheceu nenhum módulo) e "terceiro" (revenda de licença de outra empresa).
"""
import gzip
import hashlib
import json
import re

from . import db, servicos, valor_edital
from . import estados as estados_br  # aqui `estados` já é o estado de cada módulo
from .normaliza import norm

SOFTWARE = "Software / sistemas / licenças"

ESTADOS = [("nao_iniciado", "Não iniciado"), ("construcao", "Em construção"),
           ("demonstrar", "Pronto pra demonstrar"), ("cliente", "Pronto com cliente usando")]
ESTADO_NOME = dict(ESTADOS)
PRONTOS = {"demonstrar", "cliente"}
GERAL = "Geral"  # requisitos de todo sistema; não é um módulo que a licitação pede

# Como reconhecer cada módulo no objeto/itens da licitação (o mesmo usado na varredura de 2026).
REGRAS = {
    # Painel de planejamento/execução orçamentária (KPIs de receita e despesa) é leitura da contabilidade.
    "Contabilidade pública (SIM/TCE, MSC, SICONFI)": r"CONTABIL|PLANEJAMENTO ORCAMENTARIO|EXECUCAO ORCAMENTARIA",
    # "Gestão de pessoas para o controle de frequência" é ponto, não folha (Várzea Alegre).
    "Folha de pagamento / RH": r"FOLHA DE PAGAMENTO|FOLHA WEB|\bFOLHA\b|RECURSOS HUMANOS|GESTAO DE PESSOAS(?! PARA O CONTROLE DE:? FREQUENCIA)",
    "Patrimônio": r"PATRIMONI",
    # Custo de cada unidade do órgão. "Planilha de custos" e "centro de custo" são de qualquer compra; não contam.
    "Apuração de custos": r"(APURACAO|APROPRIACAO|MENSURACAO|CONTABILIDADE|GESTAO) DE CUSTOS|MODELO (CONCEITUAL )?DE CUSTOS|CUSTOS DO SETOR PUBLICO|CUSTOS DAS UNIDADES ADMINISTRATIVAS",
    "Almoxarifado / estoque": r"ALMOXARIF|ESTOQUE",
    "Frota / combustível": r"FROTA|VEICULOS SIM|CONTROLE DE VEICULOS",
    "Licitações e compras": r"\bLICITAC(AO|OES)\b(?! E CONTRATOS ADMINISTRATIVOS)|COMPRAS E CONTROLE",
    "Ponto eletrônico / frequência": r"PONTO ELETRONICO|REGISTRO (ELETRONICO )?DE PONTO|CONTROLE DE FREQUENCIA|FREQUENCIA DOS SERVIDORES|RELOGIO DE PONTO",
    "Protocolo / processo eletrônico": r"PROTOCOLO|PROCESSOS? (ADMINISTRATIVOS? )?ELETRONICOS?|TRAMITACAO"
                                       r"|GESTAO ELETRONICA DE PROCESSOS|PROCESSOS DIGITAIS",
    "Assinatura eletrônica/digital": r"ASSINATURA (ELETRONICA|DIGITAL)",
    "Gestão de documentos / digitalização": r"DIGITALIZAC|GESTAO (ELETRONICA )?(DE )?(PROCESSOS E )?DOCUMENT|GED\b|ARQUIVO",
    # "Auditoria" sozinha pegava ponto (auditoria da frequência), SAAE, PAM e a auditoria ISO da CGE; "controladoria"
    # é nome de órgão. Só o que é controle interno de verdade.
    "Controle interno / auditoria": r"CONTROLE INTERNO|AUDITORIAS? (INTERNAS?|GOVERNAMENTA\w+|DE CONFORMIDADE|DE REGULARIDADE)"
                                    r"|AUTORIZAC\w* DE PAGAMENTO",
    # Só sistema de gestão do RPPS. "PREVIDENCIA" sozinho pegava tudo que o instituto compra (folha, patrimônio,
    # site, PCA, pesquisa de preços) e a previdência complementar do Estado (EFPC/PREVIC), que não é RPPS.
    "RPPS / previdência": r"(?s)^(?!.*(PREVIDENCIA COMPLEMENTAR|\bEFPC\b))(?=.*(\bRPPS\b|REGIME PROPRIO DE PREVIDENCIA"
                          r"|GESTAO PREVIDENCIARIA|SISTEMAS? (INTEGRADOS? )?DE (GESTAO )?PREVIDENCI|SIPREV|CENSO PREVIDENCIARIO"
                          r"|RECADASTRAMENTO PREVIDENCIARIO|COMPENSACAO PREVIDENCIARIA|COMPREV|APOSENTADORIAS? E PENSO))",
    "Pesquisa de preços / banco de preços": r"PESQUISAS? DE PRECO|BANCO DE PRECOS|PRECOS PRATICADOS|ANALISE DE MERCADO",
    "Plano de Contratações Anual (PCA)": r"PLANO (ANUAL )?DE CONTRATAC|\bPCA\b",
    "Estudo Técnico Preliminar (ETP)": r"ESTUDOS? TECNICOS? PRELIMINAR|\bETP\b",
    # "conforme termo de referência" aparece em quase todo objeto: só conta quando o sistema elabora o TR/DFD.
    "Termo de referência / DFD": r"\bDFDS?\b|DOCUMENTOS? DE FORMALIZACAO|ARTEFATOS (DE|DO) PLANEJAMENTO|PLANEJAMENTO DAS CONTRATACOES"
                                 r"|(ELABORACAO|GERACAO|CONFECCAO)( E GESTAO)?( DE| DO| DOS)? (TERMOS? DE REFERENCIA|PROJETOS? BASICOS?)"
                                 r"|FASE (INTERNA|PREPARATORIA)",
    "Mapa / gestão de riscos": r"MAPA DE RISCO|GESTAO DE RISCO|GERENCIAMENTO DE RISCO",
    "Gestão e fiscalização de contratos": r"GESTAO (E ACOMPANHAMENTOS? )?DE CONTRATOS|FISCALIZACAO DE CONTRATOS|ACOMPANHAMENTO DE CONTRATOS|SALDOS? DE CONTRATOS",
    # "Pregão eletrônico" sozinho é a modalidade da própria compra, não o que se compra (Jaguaribara: georreferenciamento).
    "Dispensa eletrônica (plataforma de disputa)": r"DISPENSAS? ELET\w*\b(?! N)|COM E SEM DISPUTA|PLATAFORMA (ELETRONICA )?DE (DISPUTA|LICITAC)"
                                                   r"|PLATAFORMA (DE )?PREGAO|(PLATAFORMA|SISTEMA|SOFTWARE|LICENCA|MODULO|SOLUCAO)S?\b[^.;|]{0,80}"
                                                   r"(CONTRATAC(AO|OES) DIRETAS?|DISPENSAS? DE LICITAC)",
    "Publicação no PNCP / atas": r"\bPNCP\b|ATAS? DE REGISTRO",
    "Portal da transparência / LAI": r"TRANSPARENCIA|ACESSO A INFORMACAO|\bLAI\b",
    # "Manutenção on-site" é atendimento no local, não página na internet (alarme do BNB).
    "Site oficial": r"(?<!ON-)(?<!ON )\bSITES?\b|SITIO ELETRONICO|PORTAL (OFICIAL|INSTITUCIONAL)",
    "e-SIC / ouvidoria": r"E-?SIC|OUVIDORIA",
    # Só caixa postal/webmail do órgão. "E-mail" sozinho pegava qualquer sistema que manda e-mail (recuperar senha,
    # relatório por e-mail), e Google Workspace/Microsoft 365 já caem em _TERCEIROS.
    "E-mail institucional": r"E-?MA[I1]LS? (INSTITUCION|CORPORATIV|OFICIA)|WEBMAIL|CORREIO ELETRONICO (INSTITUCION|CORPORATIV|OFICIA)"
                            r"|CAIXAS? (POSTA|DE E-?MAIL)|HOSPEDAGEM DE E-?MAIL|SISTEMA (WEB )?DE E-?MAIL",
    # "Diário Oficial" sozinho pegava onde o aviso saiu, assessoria que alimenta o diário e anúncio pago em jornal/DOE/DOU.
    "Diário oficial eletrônico": r"(SISTEMA|SOFTWARE|PLATAFORMA|MODULO|LICENCA|FERRAMENTA)S?\b[^.;|]{0,120}\bDIARIOS? OFICIA(L|IS)(?! (DO ESTADO|DA UNIAO))"
                                 r"|SOLUC(AO|OES)\b[^.;|]{0,120}\bDIARIOS? OFICIA(L|IS)(?! (DO ESTADO|DA UNIAO))"
                                 r"|DIARIOS? OFICIA(L|IS) (ELETRONIC|DIGITA)|OUVIDORIA E DIARIO\b",
    # Também o balcão do cidadão (serviços, pedidos e agendamento) e a pesquisa de satisfação dos serviços (Lei 13.460,
    # art. 23). "Carta de serviço" no singular aparece em Tauá.
    "Carta de serviços": r"CARTAS? DE SERVICO|PESQUISAS? DE SATISFACAO|BALCAO (DA CIDADANIA|DO CIDADAO)"
                         r"|QUALIDADE DO ATENDIMENTO PRESTADO AO CIDADAO",
    # Só quando se compra o aplicativo: "sistema operacional Android" é do aparelho (rádio de Cascavel) e "painel, app"
    # é acessório da plataforma de WhatsApp (Maracanaú).
    "Aplicativo móvel": r"APLICATIVOS? (MOVEL|MOBILE|PARA (CELULAR|SMARTPHONE|DISPOSITIVOS))|(?<!PAINEL, )\bAPP\b"
                        r"|(?<!SISTEMA OPERACIONAL )ANDROID|\bIOS\b",
    # Nome de quem compra não conta: Assembleia Legislativa, Poder Legislativo, Escola Legislativa.
    "Gestão legislativa (proposituras, pautas, atas)": r"(?<!ASSEMBLEIA )(?<!ESCOLA )(?<!PODER )LEGISLATIV|PROPOSITUR|PAUTA",
    "Votação e presença eletrônica / painel": r"VOTACAO|SESSO(ES|AO) PLENARIA(?!S VIRTUA)|PAINEL ELETRONICO (DE VOTACAO|APREGOADOR)|PAINEL DE VOTACAO|PRESENCA (DIGITAL|ELETRONICA)|PRESENCA DOS (VEREADORES|PARLAMENTARES)",
    "Transmissão de sessões": r"TRANSMISS(AO|OES)\b(?! (DE|DOS|DAS|SEGURA DOS|AUTOMATICA DOS) (DADOS|ARQUIVOS|INFORMACOES))"
                              r"(?! E GUARDA DE DADOS)(?!, RECEPCAO)(?!: ?\d)(?! ONLINE E GRAVACAO DIGITAL DE VIDEO ?MONITORAMENTO)|STREAMING\b",
    "Administração tributária (IPTU, ISS, dívida ativa)": r"TRIBUT|IPTU|\bISS\b|DIVIDA ATIVA|ARRECADA",
    # NFS-e do município (emissão pelo contribuinte, ISS). Fora: NFC-e/NF-e de venda de produto (lojas Ceart do Estado).
    "NFS-e / nota fiscal eletrônica": r"NFS-?E\b|NOTAS? FISCA(L|IS)(?! ELETRONICAS? (DO CONSUMIDOR|\(NFE\)))",
    "Cadastro imobiliário / geoprocessamento": r"GEOPROCESS|CADASTRO (IMOBILIARIO|TERRITORIAL|MULTIFINALITARIO)|\bSIG\b|SIGWEB",
    "Portal do contribuinte / REDESIM / alvarás": r"CONTRIBUINTE|REDESIM|ALVARA",
    # Só software de saúde: "HOSPITAL"/"UNIDADES DE SAÚDE" sozinhos pegavam engenharia clínica, gases medicinais,
    # ponto e PABX de hospital (o hospital é quem compra, não o que se compra).
    "Prontuário eletrônico / gestão de unidades": r"PRONTUARIO|\bPEP\b|GESTAO HOSPITALAR|GESTAO (EM|DE|DA) SAUDE|GESTAO DE SERVICOS DE SAUDE"
                                                  r"|(SOFTWARE|SISTEMA)S? (INTEGRADO )?DE GESTAO (PARA |DO |DE )?(O |A )?(HOSPITAL|UNIDADES? DE SAUDE)"
                                                  r"|SOLUCAO INTEGRADA DE SOFTWARE[^|]{0,250}(HOSPITAL|UNIDADES DE SAUDE)"
                                                  r"|AUTOMACAO DE TODAS AS UNIDADES DE SAUDE|CONTAS MEDICAS|\bAIH|\bBPA\b",
    "Regulação / agendamento / painel de chamada": r"REGULACAO(?! E FISCALIZACAO)|AGENDAMENTO|PAINEL DE CHAMAD"
                                                   r"|(EMISSAO|CHAMADA|GERENCIA\w+|GESTAO|CONTROLE|PAINEL|FILAS?)( DE| E)? SENHAS|\d SENHAS",
    # "Indicadores" sozinho pegava painel orçamentário (Assaré, R2X), gestão escolar e proteção social: só o que é APS.
    "Atenção primária / e-SUS / indicadores": r"E-?SUS\b|ATENCAO PRIMARIA|ATENCAO BASICA|PREVINE|AGENTES? COMUNITARIOS? DE SAUDE"
                                              r"|INDICADORES DE SAUDE|NOVO FINANCIAMENTO DA APS|INTEGRADO COM (O )?PEC\b",
    # Só o sistema que administra a rede (matrícula, diário, notas, merenda). "Educação"/"ensino" sozinhos pegavam curso
    # EAD e plataforma de conteúdo (Ipu), material didático, sala multissensorial (Pires Ferreira) e nome de secretaria.
    "Gestão escolar / educacional": r"GESTAO (INTEGRADA )?(ESCOLAR|EDUCACIONAL|ACADEMICA|PEDAGOGICA|DA (REDE|EDUCACAO|SECRETARIA DE EDUCACAO)|DE ACOES PEDAGOGICAS)"
                                    r"|ADMINISTRACAO ESCOLAR|(CONTROLE|SISTEMA|SOFTWARE) (ACADEMICO|ESCOLAR)|DIARIO (DIGITAL|ELETRONICO|ONLINE)\b|DIARIOS? (DE CLASSE|ESCOLAR)"
                                    r"|(PRE-?|REDE DE |GESTAO DE |CONTROLE DE )MATRICULAS?\b|MATRICULAS? (ESCOLAR|DIGITA|ON-?LINE|DE ALUNO|DOS ALUNO)|(MERENDA|ALIMENTACAO) ESCOLAR|(GESTAO|GERENCIAMENTO) D[EO] TRANSPORTE ESCOLAR|SOFTWARE EDUCACIONAL INTEGRADO",
    # Crédito por aluno para comprar em loja credenciada. Comprar o uniforme ou o material em si não é sistema.
    "Auxílio escolar (material e uniforme)": r"(AUXILIO|CARTAO|VOUCHER|VALE|CREDITOS?|BENEFICIO)S?\b[^.;|]{0,60}?\b(UNIFORMES?|MATERIA(L|IS)) ?(ESCOLAR(ES)?)?\b(?=[^|]*ESCOLAR|[^|]*ALUNO)",
    # "Assistência social" sozinho é nome de secretaria (que também compra GED, ponto, IA, Adobe...): só o que é
    # sistema do CadÚnico / SUAS.
    "Gestão da assistência social / CadÚnico": r"CADASTRO UNICO|CADUNICO|SISTEMAS INFORMATIZADOS DO \(?MINISTERIO DO DESENVOLVIMENTO"
                                               r"|VIGILANCIA SOCIOASSISTENCIAL|GESTAO (DO )?SUAS|PRONTUARIO (ELETRONICO )?(DO )?SUAS"
                                               r"|BENEFICIOS EVENTUAIS|BOLSA FAMILIA|PROTECAO SOCIAL ESPECIAL|PROJETOS E SERVICOS DA SECRETARIA DO TRABALHO E DESENVOLVIMENTO SOCIAL",
    "Licenciamento ambiental / obras": r"(?<!SANEAMENTO )(?<!IMPACTOS )AMBIENTA(L|IS)\b|(?<!SERVICOS E )\bOBRAS\b"
                                       r"|(?<!ARQUITETURA E )URBANIS",
    # Só o que é sistema comercial de água: "SAAE"/"ÁGUA E ESGOTO" é o nome do órgão (o SAAE também compra folha,
    # site, GED...), e "faturamento"/"leitura" sozinhos pegavam faturamento SUS e leitura de documentos.
    "Gestão comercial de água (faturamento, leitura)": r"GESTAO COMERCIAL|SISTEMA COMERCIAL|CONTAS? D.?AGUA|CONSUMO DE AGUA"
                                                       r"|HIDROMETRO|COLETA DE LEITURAS?|FATURAS? SIMULTANEA|FATURAMENTO SIMULTANEO"
                                                       r"|EMISSAO SIMULTANEA|LEITURA E IMPRESSAO SIMULTANEA|COMERCIAL (DE|EM) SANEAMENTO",
    "Hospedagem / nuvem / backup (como serviço à parte)": r"HOSPEDAGEM DE (SISTEMAS|DADOS|SITE)|BACKUP EM NUVEM|SERVICOS? DE (HOSPEDAGEM|NUVEM)|PROVIMENTO DE RECURSOS DE TI EM NUVEM|NUVEM POR DEMANDA",
    "Acesso remoto / segurança da informação": r"ACESSO REMOTO|SEGURANCA DA INFORMACAO|SEGURANCA D[EO] AMBIENTE TECNOLOGICO|FIREWALL",
    "Inteligência artificial": r"INTELIGENCIA ARTIFICIAL|\bIA\b",
}
_REGRAS = [(m, re.compile(p)) for m, p in REGRAS.items()]

# Nome do órgão que contrata não é módulo pedido: "...junto à Secretaria de Educação" não pede gestão escolar.
_ORGAO = re.compile(r"(SECRETARIAS?|FUNDOS?|FUNDACAO|AUTARQUIA|DEPARTAMENTO|COORDENADORIA)( MUNICIPA(L|IS))?( D[EOA]S?)? "
                    r"[A-Z ,]{0,60}?(EDUCAC\w*|SAUDE|ASSISTENCIA SOCIAL|MEIO AMBIENTE|OBRAS|INFRAESTRUTURA|FINANCAS|ADMINISTRACAO)")

# A própria compra não é módulo de licitações nem de atas: "A presente licitação tem por objeto...", "detentora da ata de...".
_ESTA_COMPRA = re.compile(r"(OBJETO D[AE]( PRESENTE)?|PRESENTE|DESTA|EDITAL D[AE]|EM) LICITACAO\b|DETENTORA DA ATA DE REGISTRO")

# Consultoria de TI é hora de profissional: cita o portal que o órgão já tem, não compra um (Ipu, PNTP/ATRICON).
_CONSULTORIA = re.compile(r"CONSULTORIA (TECNICA )?(ESPECIALIZADA )?EM (TI\b|TECNOLOGIA DA INFORMACAO)")
_DO_PORTAL = {"Portal da transparência / LAI", "Site oficial"}
_LICENCA = re.compile(r"LICENC|LOCACAO|CESSAO|\bSAAS\b|SOFTWARE COMO SERVICO")

# Produto de outra empresa revendido (Office, antivírus, AutoCAD...): não é sistema que a gente entrega.
_TERCEIROS = re.compile(
    r"\bOFFICE\b|MICROSOFT|WINDOWS|\bM365\b|GOOGLE WORKSPACE|G SUITE|ADOBE|ACROBAT|CREATIVE CLOUD|PHOTOSHOP"
    r"|ANTIVIRUS|ANTI-VIRUS|KASPERSKY|\bESET\b|SOPHOS|BITDEFENDER|TREND MICRO|NORTON|MCAFEE|SYMANTEC|ENDPOINT"
    r"|AUTOCAD|AUTODESK|REVIT|SKETCHUP|CORELDRAW|\bCOREL\b|ARCGIS|\bESRI\b|\bSPSS\b|MATLAB|SOLIDWORKS"
    r"|VEEAM|VMWARE|ORACLE|SQL SERVER|RED HAT|FORTINET|FORTIGATE|FIREWALL|PALO ALTO|CISCO"
    r"|FIGMA|\bJIRA\b|JOTFORM|ISTOCK|SHUTTERSTOCK|ENVATO|CLAUDE (TEAM|MAX|PRO|CODE|ENTERPRISE)\b|ANTHROPIC"
    r"|VEGAS PRO|PREMIERE PRO|FINAL CUT|DAVINCI RESOLVE|FILMORA|DEVEXPRESS|COMMVAULT|AEC COLLECTION"
    r"|(CREDITOS|RECURSOS)[^;]{0,120}GOOGLE CLOUD|(LICENCAS?|ASSINATURAS?)[^.;|]{0,60}BANCOS? DE IMAGENS"
    r"|\b(SOFTWARES?|PROGRAMAS?) (DE|PARA) EDICAO (DE|E TRATAMENTO DE) (VIDEO|IMAGE|AUDIO|FOTO)"
    r"|PROTECAO (DE|PARA) ESTACOES DE TRABALHO|PACKS? DE LICENCIAMENTO"
    r"|SOLUCAO( INTEGRADA)? DE SEGURANCA CIBERNETICA|INSPECAO DE TRAFEGO|MANAGED SECURITY"
    r"|AQUISICAO DE (SOFTWARES|LICENCAS DE SOFTWARES?) PARA ATENDER"
    r"|VIRTUAL PATCHING|ZERO TRUST|ACESSO PRIVILEGIADO|APPLICATION SECURITY TESTING"
    r"|APLICATIVOS? DE ESCRITORIO|LICENCAS PARA PONTOS? DE ACESSO|HUAWEI"
    r"|(LICENCAS?|LICENCIAMENTO) (DE USO )?D[EO] SOFTWARES? (PARA|DE) ACESSO REMOTO"
    r"|POWER ?BI|CAPCUT|TABLEAU|SAP\b|TOTVS|ZOOM|CANVA|CHATGPT|OPENAI|COPILOT|DROPBOX|CERTIFICADOS? DIGITA|SUBSCRIC|LICENCAS? ORIGINA"
    r"|ASSINATURA (ANUAL )?DE (REVISTA|JORNAL|PERIODICO|PLATAFORMA DE (CONTEUDO|PESQUISA)|BASE DE DADOS)")

# Licença de um programa chamado pelo nome ("15 licenças de uso do software RadiAnt"): é produto pronto de outra empresa.
# Quando depois de "software" vem o que ele faz ("software de gestão", "software integrado"), é sistema que a gente pode entregar.
_LICENCA_DE_MARCA = re.compile(r"\bLICENCAS (DE USO )?D[EO] SOFTWARE (?!(DE|DO|DA|DOS|DAS|PARA|E|EM|COM|QUE|WEB|COMO|INTEGRADO|"
                               r"ESPECIALIZADO|ESPECIFICO|PUBLICO|LIVRE|DESTINADO|INFORMATIZADO|CORPORATIVO|EDUCACIONAL)\b)[A-Z]")
# Objeto que só fala em licença ou software, sem dizer de quê: aí quem conta é o item ("Shutterstock", "solução de endpoint").
_SO_LICENCA = re.compile(r"LICENC|SOFTWARE|ASSINATURA|SUBSCRIC")
_SISTEMA_NOSSO = re.compile(r"GESTAO|GERENCIAMENTO|HOSPEDAGEM|SISTEMAS? |PLATAFORMA WEB|TERMINAL SERVER")

SITUACOES = [("pode", "Pode disputar"), ("quase", "Quase (falta 1 módulo)"), ("longe", "Faltam 2 ou mais módulos"),
             ("sem_modulo", "Módulo não reconhecido"), ("terceiro", "Licença de terceiro (revenda)"),
             ("fora", "Não é sistema pra nós")]
FORA = "*fora*"  # marcação manual: a licitação não é de sistema que a gente entregaria
SITUACAO_NOME = dict(SITUACOES)

MIGRACOES = [
    """CREATE TABLE IF NOT EXISTS sis_modulos (
         id serial PRIMARY KEY, categoria text NOT NULL, nome text NOT NULL UNIQUE, ordem int NOT NULL DEFAULT 0,
         estado text NOT NULL DEFAULT 'nao_iniciado', notas text NOT NULL DEFAULT '',
         dispensas int, meses int, mediana numeric, trs int, hoje text, exemplo text,
         atualizado timestamptz NOT NULL DEFAULT now())""",
    """CREATE TABLE IF NOT EXISTS sis_requisitos (
         id serial PRIMARY KEY, modulo_id int NOT NULL REFERENCES sis_modulos(id) ON DELETE CASCADE,
         texto text NOT NULL, trs int, pct numeric, meses int, prioridade text, exemplo text,
         feito boolean NOT NULL DEFAULT false, feito_em timestamptz)""",
    "CREATE INDEX IF NOT EXISTS sis_requisitos_modulo ON sis_requisitos(modulo_id)",
    # módulos de uma licitação corrigidos à mão (quando o radar errou)
    """CREATE TABLE IF NOT EXISTS sis_compra_modulos (
         compra_id text PRIMARY KEY REFERENCES compras(id) ON DELETE CASCADE, modulos jsonb NOT NULL,
         atualizado timestamptz NOT NULL DEFAULT now())""",
    # alerta de licitação de sistemas que dá para disputar já enviado
    "ALTER TABLE compras ADD COLUMN IF NOT EXISTS notificado_sistema boolean NOT NULL DEFAULT false",
]


def _arquivo():
    caminho = db.RAIZ / "db" / "modulos_2026.json.gz"
    return json.load(gzip.open(caminho, "rt", encoding="utf-8")), hashlib.sha1(caminho.read_bytes()).hexdigest()[:12]


def carregar(conn):
    """Põe o catálogo de módulos e requisitos no banco. Se o arquivo mudou (correção de classificação), acerta os
    requisitos de cada módulo sem mexer em estado e notas; o "feito" volta na próxima leitura do manifesto."""
    dados, versao = _arquivo()
    if conn.execute("SELECT count(*) FROM sis_modulos").fetchone()[0]:
        atual = conn.execute("SELECT valor FROM config WHERE chave='catalogo_versao'").fetchone()
        if atual and atual[0] == versao:
            return 0
        _modulos_novos(conn, dados)
        n = _sincronizar_requisitos(conn, dados)
        db.set_cfg(conn, "catalogo_versao", versao)
        return n
    ids = {}
    for i, m in enumerate(dados["modulos"]):
        ids[m["modulo"]] = conn.execute(
            """INSERT INTO sis_modulos(categoria, nome, ordem, dispensas, meses, mediana, trs, hoje, exemplo)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (m["categoria"], m["modulo"], i, m["dispensas"], m["meses"], m["mediana"], m["trs"], m["hoje"], m["exemplo"])).fetchone()[0]
    with conn.cursor() as cur:
        cur.executemany("""INSERT INTO sis_requisitos(modulo_id, texto, trs, pct, meses, prioridade, exemplo)
                           VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                        [(ids[r[0]], r[1], r[2], r[3], r[4], r[5], r[6]) for r in dados["requisitos"] if r[0] in ids])
    db.set_cfg(conn, "catalogo_versao", versao)
    return len(ids)


def _modulos_novos(conn, dados):
    """Módulo que entrou no arquivo depois da primeira carga; a ordem da página segue a do arquivo."""
    tem = {r[0] for r in conn.execute("SELECT nome FROM sis_modulos").fetchall()}
    for i, m in enumerate(dados["modulos"]):
        if m["modulo"] in tem:
            conn.execute("UPDATE sis_modulos SET ordem=%s WHERE nome=%s", (i, m["modulo"]))
        else:
            conn.execute("""INSERT INTO sis_modulos(categoria, nome, ordem, dispensas, meses, mediana, trs, hoje, exemplo)
                            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                         (m["categoria"], m["modulo"], i, m["dispensas"], m["meses"], m["mediana"], m["trs"], m["hoje"], m["exemplo"]))


def _sincronizar_requisitos(conn, dados):
    """Deixa sis_requisitos igual ao arquivo: tira o que saiu do módulo, põe o que entrou, atualiza contagens."""
    ids = dict(conn.execute("SELECT nome, id FROM sis_modulos").fetchall())
    quer = {(ids[r[0]], r[1]): r for r in dados["requisitos"] if r[0] in ids}
    tem = {(m, t): i for i, m, t in conn.execute("SELECT id, modulo_id, texto FROM sis_requisitos").fetchall()}
    sair = [i for k, i in tem.items() if k not in quer]
    if sair:
        conn.execute("DELETE FROM sis_requisitos WHERE id = ANY(%s)", (sair,))
    with conn.cursor() as cur:
        cur.executemany("""INSERT INTO sis_requisitos(modulo_id, texto, trs, pct, meses, prioridade, exemplo)
                           VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                        [(k[0], r[1], r[2], r[3], r[4], r[5], r[6]) for k, r in quer.items() if k not in tem])
        cur.executemany("UPDATE sis_requisitos SET trs=%s, pct=%s, meses=%s, prioridade=%s WHERE id=%s",
                        [(r[2], r[3], r[4], r[5], tem[k]) for k, r in quer.items() if k in tem])
    return len(sair) + len([k for k in quer if k not in tem])


# ------------------------------------------------------------------ licitações
def modulos_pedidos(objeto, itens=""):
    """Módulos que a licitação pede, lidos no objeto e nos itens."""
    t = norm((objeto or "") + " | " + (itens or ""))
    so_consultoria = _CONSULTORIA.search(t) and not _LICENCA.search(t)
    t = _ESTA_COMPRA.sub(" ", _ORGAO.sub(" ", t))
    return [m for m, p in _REGRAS if p.search(t) and not (so_consultoria and m in _DO_PORTAL)]


def e_terceiro(objeto, itens=""):
    """Revenda de programa pronto de outra empresa. O objeto manda; os itens só contam quando o objeto não diz o que o software
    faz (o texto padrão do catálogo de compras cita "antivírus" até em item de sistema de tributos)."""
    o = norm(objeto or "")
    if _TERCEIROS.search(o) or _LICENCA_DE_MARCA.search(o):
        return True
    if not itens or not _SO_LICENCA.search(o) or _SISTEMA_NOSSO.search(o):
        return False
    if set(modulos_pedidos(objeto)) - {"Inteligência artificial"}:
        return False
    return bool(_TERCEIROS.search(norm(itens).replace("ANTIVIRUS CORPORATIVO", " ")))


# não é tela para construir: é servidor contratado, cópia de segurança e gente de plantão
SERVICO = {"Hospedagem / nuvem / backup (como serviço à parte)"}


def situacao(pedidos, estados, terceiro=False):
    """(situação, módulos que faltam) para uma licitação, dado {módulo: estado}."""
    if FORA in pedidos:
        return "fora", []
    if terceiro:
        return "terceiro", []
    if not pedidos:
        return "sem_modulo", []
    faltam = [m for m in pedidos if estados.get(m) not in PRONTOS]
    return ("pode" if not faltam else "quase" if len(faltam) == 1 else "longe"), faltam


_CACHE = {}  # (id, atualizado_pncp) -> (é software, módulos, terceiro)


def estados(conn):
    return dict(conn.execute("SELECT nome, estado FROM sis_modulos").fetchall())


def abertas(conn, cfg, agora=None, ufs=None):
    """Licitações de sistemas abertas nos estados marcados (ou em ufs), com os módulos pedidos e a situação de cada uma."""
    agora = agora or db.agora()
    mods = list(cfg.get("modalidades") or [8, 6, 7]) + [m for m in servicos.MODALIDADES_EXTRAS
                                                         if m not in (cfg.get("modalidades") or [8, 6, 7])]
    rows = conn.execute("""
        SELECT c.id, c.atualizado_pncp, c.objeto,
               (SELECT left(string_agg(ci.descricao, ' | ' ORDER BY ci.numero), 4000) FROM compra_itens ci
                WHERE ci.compra_id = c.id) itens,
               c.orgao, c.unidade, c.municipio, c.modalidade, c.encerramento, c.plataforma, c.cnpj, c.ano, c.seq,
               CASE WHEN coalesce(c.valor_estimado, 0) = 0 THEN coalesce((SELECT nullif(sum(coalesce(nullif(x.valor_total, 0),
                    x.quantidade * x.valor_unit_est)), 0) FROM compra_itens x WHERE x.compra_id = c.id), c.valor_estimado)
                    ELSE c.valor_estimado END,
               c.valor_edital, c.valor_edital_tipo, a.fase, m.modulos, c.notificado_sistema, c.uf, c.situacao
        FROM compras c LEFT JOIN acompanhamento a ON a.compra_id = c.id
             LEFT JOIN sis_compra_modulos m ON m.compra_id = c.id
        WHERE c.encerramento > %s AND NOT c.descartada AND c.duplicata_de IS NULL AND c.modalidade_id = ANY(%s)
          AND coalesce(c.uf, 'CE') = ANY(%s) AND """ + db.VIVA_SQL,
        (agora, mods, estados_br.marcados(cfg) if ufs is None else ufs)).fetchall()
    est = estados(conn)
    out = []
    for r in rows:
        chave = (r[0], r[1])
        if chave not in _CACHE:
            soft = SOFTWARE in servicos.classificar(r[2], r[3])
            _CACHE[chave] = (soft, modulos_pedidos(r[2], r[3]) if soft else [], e_terceiro(r[2], r[3]) if soft else False)
        soft, pedidos, terceiro = _CACHE[chave]
        if not soft:
            continue
        manual = r[17] is not None
        if manual:
            pedidos, terceiro = [m for m in r[17] if m in est or m == FORA], False
        if terceiro:  # revenda de licença de outra empresa: o portal não mostra
            continue
        sit, faltam = situacao(pedidos, est, terceiro)
        out.append(dict(id=r[0], objeto=r[2], orgao=r[4], unidade=r[5], municipio=r[6], modalidade=r[7], encerramento=r[8],
                        plataforma=r[9], cnpj=r[10], ano=r[11], seq=r[12], valor=valor_edital.melhor(r[13], r[14], r[15]),
                        fase=r[16], modulos=pedidos, manual=manual, situacao=sit, faltam=faltam, notificado=r[18], uf=r[19], parada=db.parada(r[20]),
                        sem_atestado=[m for m in pedidos if m in est and est[m] != "cliente"]))
    out.sort(key=lambda o: o["encerramento"])
    return out


# ------------------------------------------------------------------ módulos
def lista(conn):
    """Módulos com a contagem de requisitos (principais = pedidos em 4+ TRs) e quantos já estão feitos."""
    rows = conn.execute("""
        SELECT m.id, m.categoria, m.nome, m.estado, m.notas, m.dispensas, m.meses, m.mediana, m.trs, m.hoje, m.exemplo,
               count(r.id) FILTER (WHERE r.prioridade IN ('Alta', 'Média')),
               count(r.id) FILTER (WHERE r.prioridade IN ('Alta', 'Média') AND r.feito),
               count(r.id), count(r.id) FILTER (WHERE r.feito), m.atualizado
        FROM sis_modulos m LEFT JOIN sis_requisitos r ON r.modulo_id = m.id
        GROUP BY m.id ORDER BY m.ordem""").fetchall()
    chaves = ["id", "categoria", "nome", "estado", "notas", "dispensas", "meses", "mediana", "trs", "hoje", "exemplo",
              "princ", "princ_feitos", "total", "feitos", "atualizado"]
    return [dict(zip(chaves, r)) for r in rows]


# ------------------------------------------------------------------ manifesto do sistema
# O sistema (repo govmosaico-sistema) publica GET <url>/manifesto.json, gerado pela CI a partir dos testes que passam:
# {"sistema", "versao" (commit), "gerado_em", "url", "modulos": [{"nome", "estado", "requisitos": [{"texto", "ok", "testes"}]}]}
# O radar não deixa marcar à mão: estado e requisitos feitos vêm só daqui. Exceção: "cliente" (cliente usando de verdade)
# nunca é rebaixado pelo manifesto.
def manifesto_url(cfg):
    import os
    url = (os.environ.get("MANIFESTO_URL") or cfg.get("manifesto_url") or "").strip().rstrip("/")
    if url and not url.endswith(".json"):
        url += "/manifesto.json"
    return url


def aplicar_manifesto(conn, dados):
    """Atualiza estados e requisitos feitos a partir do manifesto. Devolve o resumo gravado em config['manifesto']."""
    if not isinstance(dados, dict) or not isinstance(dados.get("modulos"), list):
        raise ValueError("manifesto sem a lista 'modulos'")
    mods = {r[1]: (r[0], r[2]) for r in conn.execute("SELECT id, nome, estado FROM sis_modulos").fetchall()}
    avisos, vistos, n_ok = [], set(), 0
    feitos = set()  # ids de requisitos cumpridos
    novos_estados = {}
    for m in dados["modulos"]:
        nome = str((m or {}).get("nome") or "").strip()
        if nome not in mods:
            avisos.append(f"Módulo não encontrado no catálogo: {nome!r}")
            continue
        mid, atual = mods[nome]
        vistos.add(nome)
        est = (m.get("estado") or "construcao").strip()
        if est not in ESTADO_NOME:
            avisos.append(f"{nome}: estado desconhecido {est!r}")
            est = "construcao"
        novos_estados[mid] = "cliente" if atual == "cliente" else est
        textos = {norm(t): i for i, t in conn.execute("SELECT id, texto FROM sis_requisitos WHERE modulo_id=%s", (mid,)).fetchall()}
        for r in m.get("requisitos") or []:
            if not (r or {}).get("ok"):
                continue
            rid = textos.get(norm(str(r.get("texto") or "")))
            if rid is None:
                avisos.append(f"{nome}: requisito não encontrado: {str(r.get('texto'))[:120]!r}")
                continue
            feitos.add(rid)
            n_ok += 1
    for nome, (mid, atual) in mods.items():
        est = novos_estados.get(mid, "cliente" if atual == "cliente" else "nao_iniciado")
        conn.execute("UPDATE sis_modulos SET estado=%s, atualizado=now() WHERE id=%s AND estado IS DISTINCT FROM %s",
                     (est, mid, est))
    conn.execute("""UPDATE sis_requisitos SET feito = id = ANY(%(f)s),
                    feito_em = CASE WHEN id = ANY(%(f)s) THEN coalesce(feito_em, now()) END
                    WHERE feito IS DISTINCT FROM (id = ANY(%(f)s)) OR (id = ANY(%(f)s) AND feito_em IS NULL)""",
                 dict(f=list(feitos)))
    resumo = dict(sistema=dados.get("sistema"), versao=dados.get("versao"), gerado_em=dados.get("gerado_em"),
                  url_sistema=dados.get("url"), lido_em=db.agora().isoformat(timespec="minutes"), modulos=len(vistos),
                  requisitos=n_ok, avisos=avisos[:50], n_avisos=len(avisos), erro=None)
    db.set_cfg(conn, "manifesto", resumo)
    conn.commit()
    return resumo


def sincronizar(conn, cfg=None):
    """Baixa o manifesto do sistema e aplica. Sem URL configurada, não faz nada (devolve None)."""
    import urllib.request
    cfg = cfg or db.cfg(conn)
    url = manifesto_url(cfg)
    if not url:
        return None
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "radar-licitacoes"})
        # o sistema roda no plano free do Render: parado, a primeira resposta leva ~50 s
        with urllib.request.urlopen(req, timeout=90) as r:
            dados = json.loads(r.read().decode("utf-8"))
        return aplicar_manifesto(conn, dados)
    except Exception as ex:  # noqa: BLE001 — guarda o erro para a página mostrar
        conn.rollback()
        anterior = dict(cfg.get("manifesto") or {})
        anterior.update(erro=f"{type(ex).__name__}: {ex}"[:300], tentativa_em=db.agora().isoformat(timespec="minutes"))
        db.set_cfg(conn, "manifesto", anterior)
        conn.commit()
        return anterior
