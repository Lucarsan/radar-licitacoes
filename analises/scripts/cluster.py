import re,collections,pickle
STOP=set("PARA COM DOS DAS QUE POR UMA SEUS SUAS PELO PELA PELOS PELAS COMO ENTRE SOBRE ESTE ESTA ESSE ESSA DEVE DEVERA DEVERAO SISTEMA SOLUCAO PLATAFORMA PERMITIR POSSIBILITAR PERMITE POSSIBILITA POSSUIR DISPOR DISPONIBILIZAR TER REALIZAR CONTER ATRAVES MEIO FORMA MODO SENDO OUTROS OUTRAS DEMAIS TODOS TODAS CADA ONDE QUANDO QUAL QUAIS MESMO MODULO SOFTWARE TAMBEM DESDE ATRAVES OPCAO".split())
def tk(l): return frozenset(w[:7] for w in re.findall(r'[A-Z]{3,}',l) if w not in STOP)
def agrupa(linhas, lim=0.55):
  cl=[]; inv=collections.defaultdict(list)
  for rid,mes,mod,l in linhas:
    t=tk(l)
    if len(t)<2: continue
    cand=collections.Counter()
    for w in t:
      for ci in inv[w]: cand[ci]+=1
    best=None;bj=0
    for ci,n in cand.most_common(30):
      c=cl[ci]; j=n/len(t|c['t'])
      if j>bj: bj,best=j,ci
    if best is not None and bj>=lim:
      c=cl[best]; c['ids'].add(rid); c['meses'].add(mes); c['mods'][mod]+=1; c['fr'][l]+=1
    else:
      ci=len(cl); cl.append(dict(t=t,ids={rid},meses={mes},mods=collections.Counter({mod:1}),fr=collections.Counter({l:1})))
      for w in t: inv[w].append(ci)
  return cl
