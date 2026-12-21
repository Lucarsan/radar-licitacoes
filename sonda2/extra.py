import json, sys
sys.path.insert(0, ".")
import requests
from radar import m2a
s = requests.Session(); out = []; log = []
for sit in ["4", ""]:
    for p in range(1, 16 if sit else 6):
        u = f"{m2a.BASE}/processos/tabela/?search=&regiao=2&uf=&municipio=&modalidade=&modo_disputa=&situacao={sit}&page={p}"
        try:
            r = s.get(u, timeout=40, headers={"User-Agent": m2a.UA, "X-Requested-With": "XMLHttpRequest"})
            log.append(f"{sit} {p} {r.status_code} {len(r.text)}")
            if r.status_code == 200:
                out += [{k: str(v) for k, v in c.items()} | {"q": sit} for c in m2a.ler_lista(r.json().get("html_table") or "")]
        except Exception as e:
            log.append(f"{sit} {p} ERRO {e}")
json.dump({"log": log, "out": out}, open("sonda2/out/m2a_dispensas.json", "w"), ensure_ascii=False, indent=1)
