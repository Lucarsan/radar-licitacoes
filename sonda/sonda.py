"""Sonda temporária: descobre o caminho público do Licitaweb (S2GPR/CE) para listar e baixar os anexos."""
import os, re, subprocess, traceback, urllib.request
import certifi, requests
from bs4 import BeautifulSoup

HOST = "s2gpr.sefaz.ce.gov.br"
BASE = f"https://{HOST}/licita-web/paginas/licita/"
OUT = "sonda/out"
os.makedirs(OUT, exist_ok=True)
log = open(f"{OUT}/log.txt", "w")
def p(*a):
    print(*a); print(*a, file=log); log.flush()

def salvar(nome, txt):
    open(f"{OUT}/{nome}", "w", encoding="utf-8").write(txt)

# 1) cadeia do certificado
r = subprocess.run(f"echo | openssl s_client -showcerts -servername {HOST} -connect {HOST}:443",
                   shell=True, capture_output=True, text=True, timeout=30)
salvar("cert.txt", r.stdout + "\n---\n" + r.stderr)
pems = re.findall(r"-----BEGIN CERTIFICATE-----.+?-----END CERTIFICATE-----", r.stdout, re.S)
bundle = open(certifi.where()).read()
extra = []
for pem in pems:
    t = subprocess.run(["openssl", "x509", "-noout", "-text"], input=pem, capture_output=True, text=True).stdout
    p("CERT subject/issuer:", re.findall(r"(Subject:.*|Issuer:.*)", t))
    for url in re.findall(r"CA Issuers - URI:(\S+)", t):
        p("  AIA:", url)
        try:
            der = urllib.request.urlopen(url, timeout=30).read()
            q = subprocess.run(["openssl", "x509", "-inform", "DER" if not der.startswith(b"-----") else "PEM"],
                               input=der, capture_output=True).stdout.decode()
            if not q:  # pode ser p7c
                q = subprocess.run(["openssl", "pkcs7", "-inform", "DER", "-print_certs"], input=der,
                                   capture_output=True).stdout.decode()
            extra.append(q)
            p("  baixado", len(q))
        except Exception as e:
            p("  falhou", e)
open(f"{OUT}/cadeia_extra.pem", "w").write("\n".join(extra))
open("/tmp/bundle.pem", "w").write(bundle + "\n" + "\n".join(extra) + "\n" + "\n".join(pems[1:]))

s = requests.Session()
s.headers["User-Agent"] = "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"
VERIFY = "/tmp/bundle.pem"
try:
    s.get(BASE + "PublicacaoList.seam", timeout=40, verify=certifi.where())
    p("TLS ok só com certifi")
    VERIFY = certifi.where()
except Exception as e:
    p("TLS com certifi falhou:", type(e).__name__, str(e)[:200])

def form_post(html, url, extra_fields, botao_txt=None, botao_id=None, nome="x"):
    soup = BeautifulSoup(html, "html.parser")
    alvo = None
    if botao_id:
        alvo = soup.find(id=botao_id)
    else:
        for b in soup.find_all(["input", "button", "a"]):
            v = (b.get("value") or b.get_text() or "").strip()
            if v == botao_txt:
                alvo = b
                break
    if not alvo:
        p(f"[{nome}] botão {botao_txt or botao_id} não achado"); return None
    form = alvo.find_parent("form")
    data = {}
    for i in form.find_all(["input", "select", "textarea"]):
        n = i.get("name")
        if not n: continue
        t = (i.get("type") or "").lower()
        if i.name == "select":
            o = i.find("option", selected=True) or i.find("option")
            data[n] = o.get("value", "") if o else ""
        elif t in ("submit", "button", "image", "reset"):
            continue
        elif t in ("radio", "checkbox"):
            if i.has_attr("checked"): data[n] = i.get("value", "on")
        else:
            data[n] = i.get("value", "") if i.name == "input" else i.get_text()
    data.update(extra_fields)
    oc = alvo.get("onclick") or ""
    p(f"[{nome}] botão tag={alvo.name} id={alvo.get('id')} name={alvo.get('name')} onclick={oc[:300]}")
    if alvo.name == "input" and alvo.get("name"):
        data[alvo["name"]] = alvo.get("value", "")
    elif alvo.name == "a" and alvo.get("id"):
        data[alvo["id"]] = alvo["id"]
    acao = form.get("action") or url
    acao = requests.compat.urljoin(url, acao)
    p(f"[{nome}] POST {acao} campos={ {k: (v[:40] if isinstance(v,str) else v) for k,v in data.items() if 'ViewState' not in k} }")
    return s.post(acao, data=data, timeout=60, verify=VERIFY)

try:
    url = BASE + "PublicacaoList.seam"
    r = s.get(url, timeout=40, verify=VERIFY)
    p("lista", r.status_code, r.url, len(r.text))
    salvar("1_lista.html", r.text)
    soup = BeautifulSoup(r.text, "html.parser")
    for i in soup.find_all(["input", "select"]):
        p("  campo", i.name, i.get("type"), i.get("id"), i.get("name"), (i.get("value") or "")[:30])
    campo = next((i for i in soup.find_all("input") if i.get("type") in (None, "text") and re.search("ublica", i.get("id") or "", re.I)), None)
    p("campo nº publicação:", campo and campo.get("name"))
    r2 = form_post(r.text, r.url, {campo["name"]: "2026/35695"} if campo else {}, botao_txt="Pesquisar", nome="pesquisa")
    if r2 is not None:
        p("pesquisa", r2.status_code, len(r2.text)); salvar("2_pesquisa.html", r2.text)
        soup = BeautifulSoup(r2.text, "html.parser")
        radios = [i for i in soup.find_all("input", type="radio")]
        for i in radios: p("  radio", i.get("id"), i.get("name"), i.get("value"), (i.get("onclick") or "")[:200])
        extra_ = {}
        if radios: extra_[radios[0]["name"]] = radios[0].get("value", "on")
        r3 = form_post(r2.text, r2.url, extra_, botao_txt="Visualizar", nome="visualizar")
        if r3 is not None:
            p("visualizar", r3.status_code, r3.url, len(r3.text)); salvar("3_detalhe.html", r3.text)
            soup = BeautifulSoup(r3.text, "html.parser")
            radios = [i for i in soup.find_all("input", type="radio")]
            for i in radios: p("  radio doc", i.get("id"), i.get("name"), i.get("value"), (i.get("onclick") or "")[:200])
            for a in soup.find_all("a", href=True):
                if re.search(r"download|arquivo|\.pdf", a["href"], re.I): p("  link", a["href"])
            if radios:
                r4 = form_post(r3.text, r3.url, {radios[0]["name"]: radios[0].get("value", "on")}, botao_txt="Download", nome="download")
                if r4 is not None:
                    p("download", r4.status_code, r4.headers.get("content-type"), r4.headers.get("content-disposition"), len(r4.content))
                    if "html" in (r4.headers.get("content-type") or ""): salvar("4_download.html", r4.text)
                    else: p("  início:", r4.content[:8])
except Exception:
    p(traceback.format_exc())
