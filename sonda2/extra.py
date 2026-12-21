import json, sys
sys.path.insert(0, ".")
import requests
from radar import m2a
s = requests.Session(); out = []
for p in range(1, 6):
    j = m2a._get(s, f"{m2a.BASE}/processos/tabela/?search=&regiao=2&uf=&municipio=&modalidade=9&modo_disputa=&situacao=&page={p}", json=True)
    out += [{k: str(v) for k, v in c.items()} for c in m2a.ler_lista((j or {}).get("html_table") or "")]
json.dump(out, open("sonda2/out/m2a_dispensas.json", "w"), ensure_ascii=False, indent=1)
