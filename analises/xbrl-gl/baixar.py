"""Baixa a taxonomia XBRL GL (XBRL International) seguindo imports/linkbases, e os PDFs da STN sobre a MSC em XBRL."""
import os, re, subprocess, sys, urllib.parse
import requests

OUT = "analises/xbrl-gl"
S = requests.Session()
S.headers["User-Agent"] = "Mozilla/5.0"

def baixar(url, destino):
    try:
        r = S.get(url, timeout=60)
    except Exception as e:
        print("ERRO", url, e, flush=True)
        return None
    print(r.status_code, url, flush=True)
    if r.status_code != 200:
        return None
    os.makedirs(os.path.dirname(destino), exist_ok=True)
    open(destino, "wb").write(r.content)
    return r.content

RAIZ = "http://www.xbrl.org/int/gl/"
fila = ["http://www.xbrl.org/int/gl/plt/case-c-b-m-u-t-s/gl-plt-all-2015-03-25.xsd",
        "http://www.xbrl.org/int/gl/plt/case-c-b-m-u-t-s-r/gl-plt-all-2015-03-25.xsd",
        "http://www.xbrl.org/int/gl/cor/gl-cor-2015-03-25.xsd",
        "http://www.xbrl.org/int/gl/bus/gl-bus-2015-03-25.xsd",
        "http://www.xbrl.org/int/gl/srcd/gl-srcd-2015-03-25.xsd"]
visto = set()
while fila:
    u = fila.pop()
    if u in visto or not u.startswith(RAIZ):
        continue
    visto.add(u)
    c = baixar(u, os.path.join(OUT, "taxonomia", u[len(RAIZ):]))
    if c:
        for ref in re.findall(rb'(?:schemaLocation|xlink:href)="([^"#]+)', c):
            fila.append(urllib.parse.urljoin(u, ref.decode()))

for u in sys.argv[1:] if os.environ.get("PDFS") else []:
    nome = u.rsplit("/", 1)[-1]
    d = os.path.join(OUT, "stn", nome)
    if baixar(u, d) and nome.lower().endswith(".pdf"):
        subprocess.run(["pdftotext", "-layout", d, d[:-4] + ".txt"])
        img = d[:-4] + "_img"
        os.makedirs(img, exist_ok=True)
        subprocess.run(["pdfimages", "-png", d, img + "/p"])
        for f in sorted(os.listdir(img)):
            if f.endswith(".png"):
                subprocess.run(["tesseract", os.path.join(img, f), os.path.join(img, f[:-4]), "-l", "por"], capture_output=True)

for nome, u in [] if not os.environ.get("CNPJ") else [("brasilapi", "https://brasilapi.com.br/api/cnpj/v1/00000000000191"),
                ("receitaws", "https://receitaws.com.br/v1/cnpj/00000000000191"),
                ("cnpjws", "https://publica.cnpj.ws/cnpj/00000000000191"),
                ("minhareceita", "https://minhareceita.org/00000000000191")]:
    baixar(u, os.path.join(OUT, "cnpj", nome + ".json"))
