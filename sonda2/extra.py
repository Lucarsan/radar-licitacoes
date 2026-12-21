import json, re, urllib.request, time
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0", "X-Requested-With": "XMLHttpRequest"}
B = "https://compras.m2atecnologia.com.br"
def get(u):
    r = urllib.request.urlopen(urllib.request.Request(B + u, headers=UA), timeout=40)
    return r.read().decode("utf-8", "replace")
out = {}
ufs = json.loads(get("/processos/unidades_federativas/2"))
out["ufs"] = ufs
ce = [x["id"] for x in ufs["results"] if "Cear" in str(x.get("value"))]
uf = ce[0] if ce else ""
out["uf_ce"] = uf
try:
    out["municipios"] = json.loads(get(f"/processos/municipios/{uf}"))
except Exception as e:
    out["municipios"] = str(e)
for nome, q in [("abertas_ce", f"search=&regiao=2&uf={uf}&municipio=&modalidade=&modo_disputa=&situacao=4&page=1"),
                ("dispensa_ce", f"search=&regiao=2&uf={uf}&municipio=&modalidade=9&modo_disputa=&situacao=&page=1"),
                ("abertas_ce_p2", f"search=&regiao=2&uf={uf}&municipio=&modalidade=&modo_disputa=&situacao=4&page=2")]:
    try:
        t = get("/processos/tabela/?" + q)
        open(f"sonda2/out/{nome}.json", "w").write(t)
    except Exception as e:
        open(f"sonda2/out/{nome}.json", "w").write("ERRO " + str(e))
    time.sleep(2)
# primeiro link de processo da lista aberta, para ver a página de detalhe
try:
    h = json.loads(open("sonda2/out/abertas_ce.json").read())["html_table"]
    links = sorted(set(re.findall(r'href="([^"]+)"', h)))
    out["links"] = links[:40]
    for i, l in enumerate([l for l in links if l.startswith("/processos/")][:2]):
        open(f"sonda2/out/detalhe_{i}.html", "w").write(get(l))
        time.sleep(2)
except Exception as e:
    out["links_erro"] = str(e)
json.dump(out, open("sonda2/out/extra.json", "w"), ensure_ascii=False, indent=1)
