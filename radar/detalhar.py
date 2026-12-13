"""Detalha uma lista de contratações do PNCP: dados da compra, itens com vencedor e preço, textos dos documentos
e a população do município (IBGE), para estudar o que pedem e quanto pagam.

    python -m radar.detalhar analises/entrada/dispensas_sistemas_80_ids.csv --saida analises/detalhe_80

Gera <saida>_compras.csv, <saida>_itens.csv e <saida>_textos/<cnpj>_<ano>_<seq>.txt.
"""
import argparse
import csv
import json
import os
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from . import act
from . import julgamento as J
from . import pncp
from .normaliza import norm

MAX_TEXTO = 80_000


def populacao_ce():
    """{código IBGE (7 dígitos): população estimada} dos municípios do CE (IBGE, estimativa mais recente)."""
    url = ("https://servicodados.ibge.gov.br/api/v3/agregados/6579/periodos/-1/variaveis/9324"
           "?localidades=N6[N3[23]]")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": pncp.UA}), timeout=60) as r:
            j = json.loads(r.read())
        out = {}
        for s in j[0]["resultados"][0]["series"]:
            v = list(s["serie"].values())[-1]
            out[s["localidade"]["id"]] = int(v) if v and v.isdigit() else None
        return out
    except Exception as ex:  # noqa: BLE001
        print("IBGE falhou:", ex, flush=True)
        return {}


def _textos(cnpj, ano, seq):
    try:
        arqs = [a for a in pncp.arquivos(cnpj, ano, seq) if a.get("statusAtivo") is not False]
    except Exception:  # noqa: BLE001
        return ""
    arqs.sort(key=lambda a: 0 if act._ORDEM.search(norm(f"{a.get('titulo')} {a.get('tipoDocumentoNome')}")) else 1)
    partes = []
    for a in arqs[:5]:
        url = a.get("url") or a.get("uri")
        try:
            dados = J.baixar(url) if url else None
        except Exception:  # noqa: BLE001
            continue
        for nome, pdf in J._pdfs(dados or b"", a.get("titulo") or ""):
            t = act._texto(pdf)
            if not J._escaneado(t):
                partes.append(f"\n\n===== {nome} =====\n{t}")
    return "".join(partes)[:MAX_TEXTO]


def uma(r, pop, pasta):
    cnpj, ano, seq = r["cnpj"], int(r["ano"]), int(r["sequencial"])
    try:  # a rota /pncp/v1/... da compra responde 301; a de consulta é a pública
        c = pncp.get(f"{pncp.BASE}/consulta/v1/orgaos/{cnpj}/compras/{ano}/{seq}", tentativas=3) or {}
    except Exception as ex:  # noqa: BLE001
        print(f"  {r['id_pncp']}: dados da compra falharam ({ex})", flush=True)
        c = {}
    uo, oe = c.get("unidadeOrgao") or {}, c.get("orgaoEntidade") or {}
    itens = []
    try:
        its = pncp.itens(cnpj, ano, seq)
    except Exception:  # noqa: BLE001
        its = []
    for i in its:
        res = []
        if i.get("temResultado"):
            try:
                res = pncp.get(f"{pncp.BASE}/pncp/v1/orgaos/{cnpj}/compras/{ano}/{seq}/itens/{i['numeroItem']}/resultados") or []
            except Exception:  # noqa: BLE001
                res = []
        res = [x for x in res if x.get("situacaoCompraItemResultadoId") not in (2, 3)]
        v = res[0] if res else {}
        itens.append(dict(id_pncp=r["id_pncp"], item=i.get("numeroItem"), descricao=" ".join((i.get("descricao") or "").split()),
                          quantidade=i.get("quantidade"), unidade=i.get("unidadeMedida"),
                          unit_estimado=i.get("valorUnitarioEstimado"), total_estimado=i.get("valorTotal"),
                          unit_homologado=v.get("valorUnitarioHomologado"), total_homologado=v.get("valorTotalHomologado"),
                          vencedor=v.get("nomeRazaoSocialFornecedor"), cnpj_vencedor=v.get("niFornecedor"),
                          porte_vencedor=v.get("porteFornecedorNome"), n_propostas=len(res)))
    txt = _textos(cnpj, ano, seq)
    with open(os.path.join(pasta, f"{cnpj}_{ano}_{seq}.txt"), "w", encoding="utf-8") as f:
        f.write(txt)
    ibge = str(uo.get("codigoIbge") or "")
    venc = {x["vencedor"] for x in itens if x["vencedor"]}
    compra = dict(id_pncp=r["id_pncp"], orgao=oe.get("razaoSocial"), poder=oe.get("poderId"), esfera=oe.get("esferaId"),
                  municipio=uo.get("municipioNome"), ibge=ibge, populacao=pop.get(ibge),
                  objeto=" ".join((c.get("objetoCompra") or "").split()), amparo=(c.get("amparoLegal") or {}).get("nome"),
                  data=(c.get("dataPublicacaoPncp") or "")[:10], situacao=c.get("situacaoCompraNome"),
                  valor_estimado=c.get("valorTotalEstimado"), valor_homologado=c.get("valorTotalHomologado"),
                  n_itens=len(itens), vencedores=" | ".join(sorted(venc)), chars_texto=len(txt),
                  link=pncp.link_pncp(cnpj, ano, seq))
    print(f"  {r['id_pncp']}: {len(itens)} itens, {len(txt)} caracteres", flush=True)
    return compra, itens


def _seguro(r, pop, pasta):
    try:
        return uma(r, pop, pasta)
    except Exception as ex:  # noqa: BLE001
        print(f"  {r['id_pncp']}: falhou ({ex})", flush=True)
        return dict(id_pncp=r["id_pncp"], objeto=f"FALHOU: {ex}"), []


def rodar(entrada, saida):
    with open(entrada, encoding="utf-8-sig") as f:
        linhas = list(csv.DictReader(f))
    pasta = saida + "_textos"
    os.makedirs(pasta, exist_ok=True)
    pop = populacao_ce()
    print(f"{len(linhas)} contratações; população de {len(pop)} municípios", flush=True)
    with ThreadPoolExecutor(4) as ex:
        res = list(ex.map(lambda r: _seguro(r, pop, pasta), linhas))
    for nome, rows in (("compras", [c for c, _ in res]), ("itens", [i for _, its in res for i in its])):
        with open(f"{saida}_{nome}.csv", "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, max((list(x.keys()) for x in rows), key=len, default=["id_pncp"]), delimiter=";")
            w.writeheader()
            w.writerows(rows)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("entrada")
    ap.add_argument("--saida", default="analises/detalhe")
    a = ap.parse_args()
    rodar(a.entrada, a.saida)
