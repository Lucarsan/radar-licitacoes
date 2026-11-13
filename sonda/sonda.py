"""Teste do radar/portal_ce.py de verdade, sem banco: abre duas cotações e baixa todos os anexos."""
import os, sys, time, traceback
sys.path.insert(0, ".")
from radar import portal_ce
OUT = "sonda/out"; os.makedirs(OUT, exist_ok=True)
log = open(f"{OUT}/log.txt", "w")
def p(*a):
    print(*a); print(*a, file=log); log.flush()
for numero in ("202635695", "202635963"):
    try:
        t = time.time()
        c = portal_ce.Cotacao(portal_ce.coep(numero))
        docs = c.abrir()
        p(numero, c.coep, "docs:", len(docs), f"{time.time()-t:.1f}s")
        for i, nome in docs:
            try:
                n2, dados = c.baixar(i)
                p("  ", i, nome, "->", n2, len(dados) if dados else dados, dados[:5] if dados else "")
            except Exception as ex:
                p("  ", i, nome, "ERRO", ex)
        p("  total", f"{time.time()-t:.1f}s")
    except Exception:
        p(numero, traceback.format_exc())
