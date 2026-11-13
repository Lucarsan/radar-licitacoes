"""Sonda temporária v2: pesquisa a CoEP, marca a linha, abre a cotação e baixa os anexos (Licitaweb S2GPR/CE)."""
import os, re, traceback
import requests
from bs4 import BeautifulSoup

BASE = "https://s2gpr.sefaz.ce.gov.br/licita-web/paginas/licita/"
OUT = "sonda/out"; os.makedirs(OUT, exist_ok=True)
VERIFY = "sonda/cadeia.pem"
COEP = "2026/35695"
log = open(f"{OUT}/log.txt", "w")
def p(*a):
    print(*a); print(*a, file=log); log.flush()
def salvar(n, t): open(f"{OUT}/{n}", "w", encoding="utf-8").write(t)

s = requests.Session()
s.headers["User-Agent"] = "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"

def campos(html, form_id):
    f = BeautifulSoup(html, "html.parser").find("form", id=form_id)
    d = {}
    for i in f.find_all(["input", "select", "textarea"]):
        n = i.get("name"); t = (i.get("type") or "").lower()
        if not n or t in ("submit", "button", "image", "reset"): continue
        if i.name == "select":
            o = i.find("option", selected=True) or i.find("option"); d[n] = o.get("value", "") if o else ""
        elif t in ("radio", "checkbox"):
            if i.has_attr("checked"): d[n] = i.get("value", "on")
        else:
            d[n] = i.get("value", "") if i.name == "input" else i.get_text()
    return d, f.get("action")

def vs(html):
    m = re.search(r'name="javax.faces.ViewState"[^>]*value="([^"]*)"', html) or re.search(r'id="javax.faces.ViewState"[^>]*value="([^"]*)"', html)
    return m.group(1) if m else None

try:
    r = s.get(BASE + "PublicacaoList.seam", timeout=40, verify=VERIFY)
    d, acao = campos(r.text, "formularioDeCrud"); url = requests.compat.urljoin(r.url, acao)
    p("lista", r.status_code, url)
    d["formularioDeCrud:numeroCoepDecoration:numeroLicitacao"] = COEP
    q = dict(d, AJAXREQUEST="_viewRoot", **{"formularioDeCrud:pesquisar": "formularioDeCrud:pesquisar"})
    r2 = s.post(url, data=q, timeout=60, verify=VERIFY)
    p("pesquisa", r2.status_code, len(r2.text), dict((k, v) for k, v in r2.headers.items() if k.lower() in ("ajax-response", "ajax-location", "content-type")))
    salvar("2_pesquisa.html", r2.text)
    v = vs(r2.text)
    if v: d["javax.faces.ViewState"] = v
    p("viewstate", d.get("javax.faces.ViewState"))
    linhas = re.findall(r"pagedDataTable:(\d+):j_id(\d+)'[^>]*>.{0,1500}?>(\d{4}/\d+)<", r2.text, re.S)
    p("linhas", linhas[:5])
    alvo = next((l for l in linhas if l[2] == COEP), None)
    if not alvo:
        p("CoEP não encontrada na resposta")
    else:
        key, jid, _ = alvo
        param = f"formularioDeCrud:pagedDataTable:{key}:j_id{jid}"
        q = dict(d, AJAXREQUEST="formularioDeCrud:regionDeResultadoDaPesquisa", **{param: param})
        q["ignoreDupResponses"] = "true"
        r3 = s.post(url, data=q, timeout=60, verify=VERIFY)
        p("marcar", r3.status_code, len(r3.text)); salvar("3_marcar.html", r3.text)
        v = vs(r3.text)
        if v: d["javax.faces.ViewState"] = v
        m = re.search(r'id="formularioDeCrud:visualizarSuperior"[^>]*>', r3.text) or re.search(r'<input[^>]*visualizarSuperior[^>]*>', r3.text)
        p("botao visualizar:", m.group(0)[:1500] if m else None)
        oc = re.search(r"onclick=\"([^\"]*)\"", m.group(0)).group(1) if m else ""
        q = dict(d, **{"formularioDeCrud:visualizarSuperior": "Visualizar"})
        if "A4J.AJAX" in oc:
            q["AJAXREQUEST"] = "_viewRoot"
            for k2, v2 in re.findall(r"'([^']+)':'([^']+)'", oc.split("parameters", 1)[-1].split("}", 1)[0]):
                q[k2] = v2
        r4 = s.post(url, data=q, timeout=60, verify=VERIFY, allow_redirects=True)
        p("visualizar", r4.status_code, r4.url, len(r4.text), r4.headers.get("Ajax-Location"))
        loc = r4.headers.get("Ajax-Location")
        mm = re.search(r'name="Location" content="([^"]+)"', r4.text)
        if mm: loc = mm.group(1)
        if loc:
            r4 = s.get(requests.compat.urljoin(r4.url, loc), timeout=60, verify=VERIFY)
            p("seguiu", r4.status_code, r4.url, len(r4.text))
        salvar("4_detalhe.html", r4.text)
        soup = BeautifulSoup(r4.text, "html.parser")
        for i in soup.find_all("input"):
            if i.get("type") in ("radio", "button", "submit") or "ownload" in (i.get("value") or ""):
                p("  det input", i.get("type"), i.get("id"), i.get("name"), i.get("value"), (i.get("onclick") or "")[:400])
        for f in soup.find_all("form"): p("  form", f.get("id"), f.get("action"))
        docs = re.findall(r"([^<>]{3,200}\.(?:pdf|PDF|zip|docx?|xlsx?|rar))<", r4.text)
        p("docs", docs)
        # tentativa de download do 1º e do TR
        rad = [i for i in soup.find_all("input", type="radio") if "ocument" in (i.get("name") or "") or "arquivo" in (i.get("name") or "").lower()]
        if not rad: rad = soup.find_all("input", type="radio")
        bt = next((i for i in soup.find_all("input") if (i.get("value") or "").strip() == "Download"), None)
        if rad and bt:
            fid = bt.find_parent("form").get("id")
            dd, ac = campos(r4.text, fid); urld = requests.compat.urljoin(r4.url, ac)
            for idx in (0, 6):
                if idx >= len(rad): continue
                q = dict(dd, **{rad[idx]["name"]: rad[idx].get("value", "on"), bt["name"]: "Download"})
                r5 = s.post(urld, data=q, timeout=120, verify=VERIFY)
                p("download", idx, r5.status_code, r5.headers.get("content-type"), r5.headers.get("content-disposition"), len(r5.content), r5.content[:6])
                if "html" in (r5.headers.get("content-type") or ""): salvar(f"5_download{idx}.html", r5.text)
        else:
            p("sem radio/botão Download na página de detalhe")
except Exception:
    p(traceback.format_exc())
