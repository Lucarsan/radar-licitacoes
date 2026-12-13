"""Quais contratações pedem atestado de capacidade técnica (ACT)?

Lê os documentos publicados no PNCP (aviso, termo de referência, edital, projeto básico) de cada contratação e
procura a exigência de atestado de capacidade/capacitação técnica (ou de qualificação técnica comprovada por
atestado). Resultado por contratação:

- **pede**: o texto exige atestado;
- **dispensa**: o texto diz que a qualificação técnica/atestado não será exigida;
- **não pede**: documentos lidos e nenhuma menção;
- **sem documento legível**: nada publicado, só imagem sem OCR, ou download falhou.

    python -m radar.act analises/entrada/dispensas_sistemas_80_ids.csv --saida analises/act_dispensas_80
"""
import argparse
import csv
import re
from concurrent.futures import ThreadPoolExecutor

from . import julgamento as J
from . import pncp
from .normaliza import norm

OCR_PAGINAS = 30

_PEDE = re.compile(
    r"ATESTADOS? (OU CERTIDO(ES|AO) )?DE (CAPACIDADE|CAPACITACAO|APTIDAO|QUALIFICACAO) TECNICA"
    r"|ATESTADOS? (OU DECLARAC(AO|OES) )?(EMITIDOS? |FORNECIDOS? |EXPEDIDOS? )?POR PESSOAS? JURIDICAS? DE DIREITO (PUBLICO|PRIVADO)"
    r"|COMPROVAC(AO|OES) DE APTIDAO (PARA O DESEMPENHO|TECNICA)|QUALIFICACAO TECNICA[^.]{0,200}ATESTADO")
_DISPENSA = re.compile(
    r"(NAO SERA|NAO SERAO|DISPENSAD[AO]S?|SEM) (EXIGID[AO]S? |EXIGENCIA DE |APRESENTACAO DE |NECESSARI[AO]S? )?"
    r"[^.]{0,40}(QUALIFICACAO TECNICA|ATESTADOS? DE CAPACIDADE)"
    r"|(QUALIFICACAO TECNICA|ATESTADOS? DE CAPACIDADE)[^.]{0,40}(NAO SERA EXIGID|DISPENSAD|NAO SE APLICA)")
_ORDEM = re.compile(r"TERMO DE REFER|\bTR\b|EDITAL|AVISO|PROJETO BASICO|ESTUDO TECNICO|ETP|CONTRAT")


def _texto(pdf):
    from io import BytesIO

    from pypdf import PdfReader
    try:
        rd = PdfReader(BytesIO(pdf))
        txt = "\n".join((pg.extract_text() or "") for i, pg in enumerate(rd.pages) if i < J.MAX_PAGINAS)
    except Exception:  # noqa: BLE001
        txt = ""
    if J._escaneado(txt) and J.ocr_disponivel():
        txt = J._ocr(pdf, OCR_PAGINAS)
    return txt


def analisar(cnpj, ano, seq):
    try:
        arqs = pncp.arquivos(cnpj, ano, seq)
    except Exception as ex:  # noqa: BLE001
        return "sem documento legível", f"lista de arquivos falhou: {ex}", "", 0
    arqs = [a for a in arqs if a.get("statusAtivo") is not False]
    arqs = sorted(arqs, key=lambda a: 0 if _ORDEM.search(norm(f"{a.get('titulo')} {a.get('tipoDocumentoNome')}")) else 1)
    lidos, nomes, dispensa = 0, [], None
    for a in arqs[:6]:
        url, titulo = a.get("url") or a.get("uri"), a.get("titulo") or ""
        if not url:
            continue
        try:
            dados = J.baixar(url)
        except Exception:  # noqa: BLE001
            continue
        if not dados:
            continue
        for nome, pdf in J._pdfs(dados, titulo):
            t = re.sub(r"\((S|ES)\)", r"\1", norm(_texto(pdf)))   # "atestado(s)" -> "atestados"
            if J._escaneado(t):
                continue
            lidos += 1
            nomes.append(nome)
            m = _PEDE.search(t)
            if m:
                return "pede", t[max(0, m.start() - 150): m.end() + 250], nome, lidos
            d = _DISPENSA.search(t)
            if d and not dispensa:
                dispensa = (t[max(0, d.start() - 150): d.end() + 150], nome)
    if dispensa:
        return "dispensa", dispensa[0], dispensa[1], lidos
    if lidos:
        return "não pede", "", " | ".join(nomes[:4]), lidos
    return "sem documento legível", f"{len(arqs)} arquivo(s) publicados, nenhum com texto", "", 0


def rodar(entrada, saida):
    with open(entrada, encoding="utf-8-sig") as f:
        linhas = list(csv.DictReader(f))
    print(f"{len(linhas)} contratações; OCR {'ligado' if J.ocr_disponivel() else 'desligado'}", flush=True)

    def uma(r):
        st, trecho, fonte, n = analisar(r["cnpj"], int(r["ano"]), int(r["sequencial"]))
        print(f"  {r['id_pncp']}: {st}", flush=True)
        return dict(id_pncp=r["id_pncp"], act=st, documentos_lidos=n, documento=fonte, trecho=" ".join(trecho.split())[:600],
                    link=pncp.link_pncp(r["cnpj"], r["ano"], int(r["sequencial"])))

    with ThreadPoolExecutor(4) as ex:
        out = list(ex.map(uma, linhas))
    with open(saida + ".csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, list(out[0].keys()), delimiter=";")
        w.writeheader()
        w.writerows(out)
    cont = {}
    for r in out:
        cont[r["act"]] = cont.get(r["act"], 0) + 1
    md = [f"# Atestado de capacidade técnica (ACT) nas {len(out)} contratações", "",
          "| Resultado | Contratações |", "|---|---:|"]
    md += [f"| {k} | {cont.get(k, 0)} |" for k in ("pede", "dispensa", "não pede", "sem documento legível")]
    md += ["", "## Trechos de quem pede", ""]
    md += [f"- [{r['id_pncp']}]({r['link']}) ({r['documento']}): …{r['trecho'][:300]}…" for r in out if r["act"] == "pede"]
    with open(saida + ".md", "w", encoding="utf-8") as f:
        f.write("\n".join(md) + "\n")
    print("\n".join(md[:8]))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("entrada")
    ap.add_argument("--saida", default="analises/act")
    a = ap.parse_args()
    rodar(a.entrada, a.saida)
