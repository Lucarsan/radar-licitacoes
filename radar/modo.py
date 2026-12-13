"""Modo de disputa de cada contratação de uma lista (CSV com id_pncp): com disputa, sem disputa, prazo de propostas.

    python -m radar.modo analises/sistemas_2026.csv --saida analises/modo_2026.csv
"""
import argparse
import csv
import re
from concurrent.futures import ThreadPoolExecutor

from . import pncp

_ID = re.compile(r"(\d{14})-\d-(\d+)/(\d{4})")


def um(r):
    m = _ID.match(r["id_pncp"])
    cnpj, seq, ano = m.group(1), int(m.group(2)), int(m.group(3))
    try:
        c = pncp.get(f"{pncp.BASE}/consulta/v1/orgaos/{cnpj}/compras/{ano}/{seq}", tentativas=3) or {}
    except Exception as ex:  # noqa: BLE001
        c = {"erro": str(ex)}
    return dict(id_pncp=r["id_pncp"], modalidade=r.get("modalidade"), tipo=r.get("tipo"),
                modo_disputa=c.get("modoDisputaNome"), modo_disputa_id=c.get("modoDisputaId"),
                amparo=(c.get("amparoLegal") or {}).get("nome"), amparo_desc=(c.get("amparoLegal") or {}).get("descricao"),
                abertura=c.get("dataAberturaProposta"), encerramento=c.get("dataEncerramentoProposta"),
                publicacao=c.get("dataPublicacaoPncp"), link_sistema=c.get("linkSistemaOrigem"),
                usuario=c.get("usuarioNome"), situacao=c.get("situacaoCompraNome"),
                valor_estimado=c.get("valorTotalEstimado"), valor_homologado=c.get("valorTotalHomologado"), erro=c.get("erro"))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("entrada")
    ap.add_argument("--saida", default="analises/modo.csv")
    a = ap.parse_args()
    with open(a.entrada, encoding="utf-8-sig") as f:
        lista = list(csv.DictReader(f, delimiter=";"))
    with ThreadPoolExecutor(6) as ex:
        out = list(ex.map(um, lista))
    with open(a.saida, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, list(out[0].keys()), delimiter=";")
        w.writeheader()
        w.writerows(out)
    from collections import Counter
    print(Counter((o["modalidade"], o["modo_disputa"]) for o in out))

