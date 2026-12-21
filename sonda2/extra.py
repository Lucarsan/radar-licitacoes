import json, sys
sys.path.insert(0, ".")
from radar import m2a, servicos
todos = m2a.coletar(filtro=None, max_paginas=40, pausa=0.5) if False else None
lista = m2a.coletar(filtro=lambda o: servicos.SISTEMAS in servicos.classificar(o, ""), pausa=0.5)
out = [{k: (str(v) if k in ("prazo", "abertura") else v) for k, v in c.items() if k not in ("docs", "itens")} |
       {"n_itens": len(c.get("itens") or []), "n_docs": len(c.get("docs") or []),
        "valor": sum(i["valor_total"] or 0 for i in c.get("itens") or [])} for c in lista]
json.dump(out, open("sonda2/out/m2a_sistemas_ce.json", "w"), ensure_ascii=False, indent=1)
