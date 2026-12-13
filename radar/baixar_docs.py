"""Baixa documentos de compras do PNCP e extrai o texto (pdftotext, OCR se preciso)."""
import io, os, subprocess, sys, zipfile, requests

SAIDA = "analises/disputas"
H = {"User-Agent": "Mozilla/5.0 radar-licitacoes"}

def texto_pdf(b, nome):
    p = f"/tmp/{nome}.pdf"
    open(p, "wb").write(b)
    t = subprocess.run(["pdftotext", "-layout", p, "-"], capture_output=True, text=True).stdout
    if len(t.strip()) < 200:
        subprocess.run(["pdftoppm", "-r", "200", "-png", p, f"/tmp/{nome}_pg"], check=False)
        pgs = sorted(f for f in os.listdir("/tmp") if f.startswith(f"{nome}_pg"))
        t = "\n".join(subprocess.run(["tesseract", f"/tmp/{f}", "-", "-l", "por"], capture_output=True, text=True).stdout for f in pgs[:60])
    return t

def extrair(b, nome):
    if b[:4] == b"%PDF":
        return texto_pdf(b, nome)
    if b[:2] == b"PK":
        out = []
        with zipfile.ZipFile(io.BytesIO(b)) as z:
            for i, n in enumerate(z.namelist()):
                d = z.read(n)
                if d[:4] == b"%PDF":
                    out.append(f"##### {n}\n" + texto_pdf(d, f"{nome}_{i}"))
                elif n.lower().endswith((".txt", ".html", ".htm")):
                    out.append(f"##### {n}\n" + d.decode("utf-8", "ignore"))
        return "\n".join(out)
    return b.decode("utf-8", "ignore")

def main(lista):
    os.makedirs(SAIDA, exist_ok=True)
    for linha in open(lista, encoding="utf-8"):
        linha = linha.strip()
        if not linha or linha.startswith("#"):
            continue
        nome, url = linha.split(";", 1)
        try:
            r = requests.get(url, headers=H, timeout=120)
            t = extrair(r.content, nome)
            print(nome, r.status_code, len(r.content), len(t))
        except Exception as e:
            t = f"ERRO {e}"
            print(nome, "ERRO", e)
        open(f"{SAIDA}/{nome}.txt", "w", encoding="utf-8").write(t)

if __name__ == "__main__":
    main(sys.argv[1])
