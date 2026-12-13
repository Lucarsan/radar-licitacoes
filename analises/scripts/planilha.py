import pickle,json,re,collections,csv
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
CL=pickle.load(open('/tmp/an/CL.pkl','rb')); R,trs=pickle.load(open('/tmp/an/R.pkl','rb'))
cat=json.load(open('/tmp/an/catalogo.json'))
S={x['id_pncp']:x for x in csv.DictReader(open('analises/sistemas_2026.csv',encoding='utf-8-sig'),delimiter=';')}
ntr=collections.defaultdict(set)
for i,mod,mes,c,m,l in R: ntr[(c,m)].add(i)
FP={"Almoxarifado / estoque":"Base parecida (estoque/inventário)","Patrimônio":"Base parecida (inventário)","Aplicativo móvel":"Parcial (link público, WhatsApp)",
 "Site oficial":"Parcial (páginas públicas, SEO)","e-SIC / ouvidoria":"Base parecida (CRM/WhatsApp)","Protocolo / processo eletrônico":"Base parecida (OS com etapas e link de acompanhamento)",
 "Regulação / agendamento / painel de chamada":"Base parecida (agenda)","NFS-e / nota fiscal eletrônica":"Base parecida (NFC-e via ACBr)",
 "Administração tributária (IPTU, ISS, dívida ativa)":"Parcial (PIX com conciliação serve ao DAM)"}
def limpa(l):
  l=ILLEGAL_CHARACTERS_RE.sub("",l)
  l=re.sub(r"^(O SISTEMA |A SOLUCAO |A PLATAFORMA |O SOFTWARE |O APLICATIVO |O MODULO )?(DEVERA|DEVE)\s+","",l)
  l=re.sub(r"\s+\d{1,3}$","",l).strip(" ;.,")
  return l[:1]+l[1:].lower()
def prio(m): return "Alta" if m>=10 else ("Média" if m>=4 else "Baixa")
wb=Workbook()
ws0=wb.active; ws0.title="Leia-me"
for r in [["Checklist de requisitos dos sistemas contratados no Ceará em 2026"],[""],
 ["Fonte: 959 termos de referência e avisos (585 dispensas + pregões e concorrências de sistemas), baixados do PNCP."],
 ["Cada linha de 'Requisitos' junta frases parecidas de TRs diferentes. 'TRs' = em quantos TRs aquele requisito apareceu; '% do módulo' = sobre os TRs que descrevem o módulo."],
 ["Prioridade: Alta = pedido em 10 ou mais TRs; Média = 4 a 9 TRs; Baixa = 2 ou 3 TRs. Cada órgão escreve o TR do seu jeito, então mesmo os requisitos mais pedidos aparecem com palavras diferentes."],
 ["'Pedidos uma vez' traz o que apareceu em só um TR, para conferir que nada fique de fora."],
 ["O texto está sem acento porque foi normalizado para comparar os TRs. A separação por módulo é automática e pode ter erros pontuais."],
 ["A coluna 'Já temos?' está em branco para você marcar."]]: ws0.append(r)
ws0.column_dimensions['A'].width=140
ws1=wb.create_sheet("Módulos")
ws1.append(["Categoria","Módulo","Dispensas 2026","Meses com pedido (de 12)","Mediana homologada (R$)","TRs lidos","Prioridade alta","Média","Baixa","Pedidos uma vez","ficoupronto hoje","Exemplo"])
ws2=wb.create_sheet("Requisitos"); ws2.append(["Categoria","Módulo","Requisito","TRs","% do módulo","Meses","Prioridade","Já temos?","Exemplo"])
ws3=wb.create_sheet("Pedidos uma vez"); ws3.append(["Categoria","Módulo","Requisito","Exemplo"])
catd={(c['categoria'],c['modulo']):c for c in cat}
keys=sorted(CL, key=lambda k:(k[0]=="Requisitos gerais (todo sistema)", -catd.get(k,{}).get('dispensas',0)))
tot=collections.Counter(); resumo=[]
for k in keys:
  cl=CL[k]; n=max(len(ntr[k]),1); c=catd.get(k,{})
  cnt=collections.Counter()
  for g in cl:
    m=len(g['ids']); frase=limpa(g['fr'].most_common(1)[0][0]); ex=S[sorted(g['ids'])[0]]['link']
    if len(frase)<15: continue
    if m>=2:
      p=prio(m); cnt[p]+=1
      ws2.append([k[0],k[1],frase,m,round(m/n,3),len(g['meses']),p,"",ex])
    else:
      cnt['1']+=1; ws3.append([k[0],k[1],frase,ex])
  tot.update(cnt); resumo.append((k,c.get('dispensas',0),c.get('meses_com_pedido',0),len(ntr[k]),cnt))
  ws1.append([k[0],k[1],c.get('dispensas',""),c.get('meses_com_pedido',""),c.get('mediana_homologado',""),len(ntr[k]),cnt['Alta'],cnt['Média'],cnt['Baixa'],cnt['1'],FP.get(k[1],"Não tem" if k[0]!="Requisitos gerais (todo sistema)" else "Grande parte (web, perfis, backup, auditoria parcial)"),c.get('exemplo',"")])
for ws,wd in [(ws1,[30,45,10,10,12,9,10,8,10,10,40,50]),(ws2,[28,40,110,6,9,7,11,10,50]),(ws3,[28,40,120,50])]:
  for i,w in enumerate(wd): ws.column_dimensions[chr(65+i)].width=w
  for cell in ws[1]: cell.font=Font(bold=True,color="FFFFFF"); cell.fill=PatternFill("solid",fgColor="1F4E78"); cell.alignment=Alignment(wrap_text=True)
  ws.freeze_panes="A2"; ws.auto_filter.ref=ws.dimensions
for row in ws2.iter_rows(min_row=2,min_col=5,max_col=5):
  for x in row: x.number_format='0%'
wb.save('/mnt/project-files/analises/requisitos_por_modulo_2026.xlsx')
print(tot, ws2.max_row-1, ws3.max_row-1)
for k,d,m,n,c in resumo[:15]: print(d,m,n,dict(c),k[1])
pickle.dump(resumo,open('/tmp/an/resumo.pkl','wb'))
