import json, re, urllib.request, time, traceback
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0", "X-Requested-With": "XMLHttpRequest"}
B = "https://compras.m2atecnologia.com.br"
log = open("sonda2/out/extra_log.txt", "w")
def get(u):
    try:
        r = urllib.request.urlopen(urllib.request.Request(B + u, headers=UA), timeout=40)
        t = r.read().decode("utf-8", "replace"); log.write(f"{u} 200 {len(t)}\n"); return t
    except Exception as e:
        log.write(f"{u} ERRO {e}\n"); return ""
for nome, q in [("abertas_ne", "search=&regiao=2&uf=&municipio=&modalidade=&modo_disputa=&situacao=4&page=1"),
                ("abertas_ne_p2", "search=&regiao=2&uf=&municipio=&modalidade=&modo_disputa=&situacao=4&page=2"),
                ("todas", "search=&regiao=&uf=&municipio=&modalidade=&modo_disputa=&situacao=&page=1"),
                ("sistema_abertas", "search=sistema&regiao=&uf=&municipio=&modalidade=&modo_disputa=&situacao=4&page=1")]:
    t = get("/processos/tabela/?" + q)
    open(f"sonda2/out/{nome}.json", "w").write(t)
    time.sleep(2)
try:
    h = json.loads(open("sonda2/out/abertas_ne.json").read())["html_table"]
    links = sorted(set(re.findall(r'href="([^"]+)"', h)))
    log.write("LINKS " + json.dumps(links[:60]) + "\n")
    det = [l for l in links if "/processos/" in l][:2]
    for i, l in enumerate(det):
        l = l.replace(B, "")
        open(f"sonda2/out/detalhe_{i}.html", "w").write(get(l)); time.sleep(2)
except Exception:
    log.write(traceback.format_exc())
log.close()
