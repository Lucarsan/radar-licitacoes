import csv,re,sys,collections,json
sys.path.insert(0,'.')
from radar.normaliza import norm
CAT=[
("Gestão administrativa (ERP)",[
 ("Contabilidade pública (SIM/TCE, MSC, SICONFI)",r"CONTABIL"),
 ("Folha de pagamento / RH",r"FOLHA DE PAGAMENTO|FOLHA WEB|\bFOLHA\b|RECURSOS HUMANOS|GESTAO DE PESSOAS"),
 ("Patrimônio",r"PATRIMONI"),
 ("Almoxarifado / estoque",r"ALMOXARIF|ESTOQUE"),
 ("Frota / combustível",r"FROTA|VEICULOS SIM|CONTROLE DE VEICULOS"),
 ("Licitações e compras",r"\bLICITAC(AO|OES)\b(?! E CONTRATOS ADMINISTRATIVOS)|COMPRAS E CONTROLE"),
 ("Ponto eletrônico / frequência",r"PONTO ELETRONICO|REGISTRO (ELETRONICO )?DE PONTO|CONTROLE DE FREQUENCIA|FREQUENCIA DOS SERVIDORES|RELOGIO DE PONTO"),
 ("Protocolo / processo eletrônico",r"PROTOCOLO|PROCESSOS? (ADMINISTRATIVOS? )?ELETRONICOS?|TRAMITACAO"),
 ("Assinatura eletrônica/digital",r"ASSINATURA (ELETRONICA|DIGITAL)"),
 ("Gestão de documentos / digitalização",r"DIGITALIZAC|GESTAO (ELETRONICA )?(DE )?DOCUMENT|GED\b|ARQUIVO"),
 ("Controle interno / auditoria",r"CONTROLE INTERNO|AUDITORIA"),
 ("RPPS / previdência",r"RPPS|PREVIDENCI"),
]),
("Lei 14.133 (planejamento e contratações)",[
 ("Pesquisa de preços / banco de preços",r"PESQUISAS? DE PRECO|BANCO DE PRECOS|PRECOS PRATICADOS"),
 ("Plano de Contratações Anual (PCA)",r"PLANO (ANUAL )?DE CONTRATAC|\bPCA\b"),
 ("Estudo Técnico Preliminar (ETP)",r"ESTUDOS? TECNICOS? PRELIMINAR|\bETP\b"),
 ("Termo de referência / DFD",r"TERMOS? DE REFERENCIA|\bDFD\b|DOCUMENTO DE FORMALIZACAO"),
 ("Mapa / gestão de riscos",r"MAPA DE RISCO|GESTAO DE RISCO|GERENCIAMENTO DE RISCO"),
 ("Gestão e fiscalização de contratos",r"GESTAO (E ACOMPANHAMENTOS? )?DE CONTRATOS|FISCALIZACAO DE CONTRATOS|ACOMPANHAMENTO DE CONTRATOS|SALDOS? DE CONTRATOS"),
 ("Dispensa eletrônica (plataforma de disputa)",r"DISPENSA ELETRONICA|DISPENSA COM E SEM DISPUTA|PLATAFORMA DE (DISPUTA|LICITAC)|PREGAO ELETRONICO"),
 ("Publicação no PNCP / atas",r"\bPNCP\b|ATAS? DE REGISTRO"),
]),
("Transparência e comunicação",[
 ("Portal da transparência / LAI",r"TRANSPARENCIA|ACESSO A INFORMACAO|\bLAI\b"),
 ("Site oficial",r"\bSITES?\b|SITIO ELETRONICO|PORTAL (OFICIAL|INSTITUCIONAL)"),
 ("e-SIC / ouvidoria",r"E-?SIC|OUVIDORIA"),
 ("E-mail institucional",r"E-?MAILS?"),
 ("Diário oficial eletrônico",r"DIARIO OFICIAL"),
 ("Carta de serviços",r"CARTA DE SERVICOS"),
 ("Aplicativo móvel",r"APLICATIVOS? (MOVEL|MOBILE|PARA (CELULAR|SMARTPHONE|DISPOSITIVOS))|\bAPP\b|ANDROID|\bIOS\b"),
]),
("Legislativo",[
 ("Gestão legislativa (proposituras, pautas, atas)",r"LEGISLATIV|PROPOSITUR|PAUTA"),
 ("Votação e presença eletrônica / painel",r"VOTACAO|PRESENCA|PAINEL ELETRONICO|PLENARI"),
 ("Transmissão de sessões",r"TRANSMISS|STREAMING"),
]),
("Tributação e arrecadação",[
 ("Administração tributária (IPTU, ISS, dívida ativa)",r"TRIBUT|IPTU|\bISS\b|DIVIDA ATIVA|ARRECADA"),
 ("NFS-e / nota fiscal eletrônica",r"NFS|NOTA FISCAL"),
 ("Cadastro imobiliário / geoprocessamento",r"GEOPROCESS|CADASTRO (IMOBILIARIO|TERRITORIAL|MULTIFINALITARIO)|\bSIG\b|SIGWEB"),
 ("Portal do contribuinte / REDESIM / alvarás",r"CONTRIBUINTE|REDESIM|ALVARA"),
]),
("Saúde",[
 ("Prontuário eletrônico / gestão de unidades",r"PRONTUARIO|GESTAO HOSPITALAR|UNIDADES? DE SAUDE|CAPS|HOSPITAL"),
 ("Regulação / agendamento / painel de chamada",r"REGULAC|AGENDAMENTO|PAINEL DE CHAMAD|SENHAS?"),
 ("Atenção primária / e-SUS / indicadores",r"E-?SUS|ATENCAO PRIMARIA|INDICADORES|PREVINE|AGENTES? COMUNITARIO"),
]),
("Educação",[("Gestão escolar / educacional",r"EDUCAC|ESCOLA|ALUNOS?|PEDAGOG|MATRICULA|ENSINO")]),
("Assistência social",[("Gestão da assistência social / CadÚnico",r"ASSISTENCIA SOCIAL|CADUNICO|CRAS\b|CREAS|SOCIOASSIST|BENEFICIOS EVENTUAIS")]),
("Meio ambiente / obras / urbanismo",[("Licenciamento ambiental / obras",r"AMBIENTA|OBRAS|FISCALIZACAO DE OBRAS|URBANIS")]),
("Saneamento (SAAE)",[("Gestão comercial de água (faturamento, leitura)",r"SAAE|FATURAMENTO|LEITURA|GESTAO COMERCIAL|AGUA E ESGOTO")]),
("Infraestrutura de TI",[
 ("Hospedagem / nuvem / backup (como serviço à parte)",r"HOSPEDAGEM DE (SISTEMAS|DADOS|SITE)|BACKUP EM NUVEM|SERVICOS? DE (HOSPEDAGEM|NUVEM)|PROVIMENTO DE RECURSOS DE TI EM NUVEM|NUVEM POR DEMANDA"),
 ("Acesso remoto / segurança da informação",r"ACESSO REMOTO|SEGURANCA DA INFORMACAO|FIREWALL"),
 ("Inteligência artificial",r"INTELIGENCIA ARTIFICIAL|\bIA\b"),
]),
]
r=[x for x in csv.DictReader(open('analises/sistemas_2026.csv',encoding='utf-8-sig'),delimiter=';') if x['modalidade']=='Dispensa' and x['tipo']=='entregável']
cnt=collections.Counter(); meses=collections.defaultdict(set); val=collections.defaultdict(list); exemplos={}
semmod=0
for x in r:
  t=norm(x['objeto']+' | '+x['itens']); m=x['publicacao'][:7]; achou=False
  for cat,mods in CAT:
    for mod,p in mods:
      if re.search(p,t):
        k=(cat,mod); cnt[k]+=1; meses[k].add(m); achou=True
        if float(x['valor_homologado'] or 0): val[k].append(float(x['valor_homologado']))
        exemplos.setdefault(k,x['link'])
  if not achou: semmod+=1
print('sem módulo',semmod,'de',len(r))
import statistics as st
out=[]
for cat,mods in CAT:
  for mod,_ in mods:
    k=(cat,mod); out.append(dict(categoria=cat,modulo=mod,dispensas=cnt[k],meses_com_pedido=len(meses[k]),mediana_homologado=round(st.median(val[k])) if val[k] else '',exemplo=exemplos.get(k,'')))
    print(f"{cat[:28]:28} | {mod[:45]:45} | {cnt[k]:3} | {len(meses[k]):2}/12 | {st.median(val[k]) if val[k] else 0:8.0f}")
json.dump(out,open('/tmp/an/catalogo.json','w'),ensure_ascii=False)
# sem módulo amostra
for x in r:
  t=norm(x['objeto']+' | '+x['itens'])
  if not any(re.search(p,t) for _,mods in CAT for _,p in mods): print('  ?',x['objeto'][:130])
