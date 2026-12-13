"""Varredura das licitações de sistemas já publicadas no Ceará (PNCP), com vencedor e valor.

Lê todas as contratações do CE publicadas no período (dispensa, pregão e concorrência), fica com as que a
categoria "Software / sistemas / licenças" reconhece e separa em dois tipos:

- **entregável**: sistema que uma software house entrega (gestão, plataforma, site, app, desenvolvimento,
  locação/licenciamento de sistema próprio do fornecedor);
- **licença de terceiro**: revenda de produto de outra empresa (Office, Windows, Google Workspace, Adobe,
  antivírus, AutoCAD, certificados digitais...).

Não usa o banco: grava `analises/sistemas_<ano>.csv`, `.xlsx` e um resumo em `.md`.

    python -m radar.varredura_sistemas --de 2026-01-01 --ate 2026-12-13
"""
import argparse
import csv
import json
import os
import re
import statistics
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from . import pncp, servicos
from .normaliza import norm

MODALIDADES = {8: "Dispensa", 6: "Pregão eletrônico", 7: "Pregão presencial", 4: "Concorrência eletrônica"}
SOFTWARE = "Software / sistemas / licenças"

# Produto de outra empresa revendido (não é sistema que a gente desenvolve e entrega)
_TERCEIROS = re.compile(
    r"\bOFFICE\b|MICROSOFT|WINDOWS|\bM365\b|GOOGLE WORKSPACE|G SUITE|ADOBE|ACROBAT|CREATIVE CLOUD|PHOTOSHOP"
    r"|ANTIVIRUS|ANTI-VIRUS|KASPERSKY|\bESET\b|SOPHOS|BITDEFENDER|TREND MICRO|NORTON|MCAFEE|SYMANTEC|ENDPOINT"
    r"|AUTOCAD|AUTODESK|REVIT|SKETCHUP|CORELDRAW|\bCOREL\b|ARCGIS|\bESRI\b|\bSPSS\b|MATLAB|SOLIDWORKS"
    r"|VEEAM|VMWARE|ORACLE|SQL SERVER|RED HAT|FORTINET|FORTIGATE|FIREWALL|PALO ALTO|CISCO"
    r"|ZOOM|CANVA|CHATGPT|OPENAI|COPILOT|DROPBOX|CERTIFICADOS? DIGITA|SUBSCRIC|LICENCAS? ORIGINA"
    r"|ASSINATURA (ANUAL )?DE (REVISTA|JORNAL|PERIODICO|PLATAFORMA DE (CONTEUDO|PESQUISA)|BASE DE DADOS)")


def tipo_sistema(objeto):
    return "licença de terceiro" if _TERCEIROS.search(norm(objeto or "")) else "entregável"


def janelas(ini, fim, dias=14):
    d = ini
    while d <= fim:
        ate = min(d + timedelta(days=dias), fim)
        yield d, ate
        d = ate + timedelta(days=1)


def listar(ini, fim, mods):
    out, pulos = {}, 0
    for d, ate in janelas(ini, fim):
        for mod in mods:
            p, total = 1, 1
            while p <= total:
                url = (f"{pncp.BASE}/consulta/v1/contratacoes/publicacao?dataInicial={d:%Y%m%d}&dataFinal={ate:%Y%m%d}"
                       f"&codigoModalidadeContratacao={mod}&uf=CE&pagina={p}&tamanhoPagina=50")
                try:
                    j = pncp.get(url, tentativas=6)
                except Exception as ex:  # noqa: BLE001
                    print(f"  aviso: página pulada ({d:%d/%m}-{ate:%d/%m}, mod {mod}, p {p}): {ex}", flush=True)
                    pulos += 1
                    p += 1
                    continue
                if not j or not j.get("data"):
                    break
                for c in j["data"]:
                    out[c["numeroControlePNCP"]] = c
                total = j.get("totalPaginas") or 1
                p += 1
        print(f"  {ate:%d/%m}: {len(out)} contratações lidas", flush=True)
    return list(out.values()), pulos


def _vencedores(c):
    """Itens e vencedores (quem ganhou e por quanto) de uma contratação."""
    cnpj, ano, seq = c["orgaoEntidade"]["cnpj"], c["anoCompra"], c["sequencialCompra"]
    try:
        its = pncp.itens(cnpj, ano, seq)
    except Exception:  # noqa: BLE001
        return c, None, []
    descr = " | ".join(" ".join((i.get("descricao") or "").split())[:200] for i in its[:15])
    venc = []
    for i in its[:30]:
        if not i.get("temResultado"):
            continue
        try:
            res = pncp.get(f"{pncp.BASE}/pncp/v1/orgaos/{cnpj}/compras/{ano}/{seq}/itens/{i['numeroItem']}/resultados") or []
        except Exception:  # noqa: BLE001
            continue
        for r in res:
            if r.get("situacaoCompraItemResultadoId") in (2, 3):  # cancelado / revogado
                continue
            venc.append((r.get("nomeRazaoSocialFornecedor") or "", r.get("niFornecedor") or "",
                         r.get("porteFornecedorNome") or "", float(r.get("valorTotalHomologado") or 0)))
            break
    return c, descr, venc


def rodar(ini, fim, mods, saida, parcial=None):
    t0 = time.time()
    print(f"Listando contratações do CE publicadas de {ini} a {fim}", flush=True)
    todas, pulos = listar(ini, fim, mods)
    por_mod = Counter(c.get("modalidadeId") for c in todas)
    sist = [c for c in todas if SOFTWARE in servicos.classificar(c.get("objetoCompra") or "")]
    print(f"{len(todas)} contratações, {len(sist)} de sistemas; lendo itens e vencedores", flush=True)
    linhas = []
    with ThreadPoolExecutor(8) as ex:
        for n, (c, descr, venc) in enumerate(ex.map(_vencedores, sist), 1):
            uo = c.get("unidadeOrgao") or {}
            forn = defaultdict(lambda: [0.0, "", ""])
            for nome, ni, porte, v in venc:
                f = forn[ni or nome]
                f[0] += v
                f[1], f[2] = nome, porte
            princ = max(forn.values(), key=lambda f: f[0]) if forn else [0.0, "", ""]
            linhas.append({
                "id_pncp": c["numeroControlePNCP"],
                "modalidade": MODALIDADES.get(c.get("modalidadeId"), c.get("modalidadeNome")),
                "publicacao": (c.get("dataPublicacaoPncp") or "")[:10],
                "municipio": uo.get("municipioNome"),
                "orgao": (c.get("orgaoEntidade") or {}).get("razaoSocial"),
                "objeto": " ".join((c.get("objetoCompra") or "").split()),
                "tipo": tipo_sistema(c.get("objetoCompra")),
                "situacao": c.get("situacaoCompraNome"),
                "valor_estimado": c.get("valorTotalEstimado") or 0,
                "valor_homologado": c.get("valorTotalHomologado") or 0,
                "vencedor": princ[1],
                "cnpj_vencedor": next((k for k, f in forn.items() if f is princ), ""),
                "porte_vencedor": princ[2],
                "n_vencedores": len(forn),
                "itens": descr or "",
                "link": pncp.link_pncp(c["orgaoEntidade"]["cnpj"], c["anoCompra"], c["sequencialCompra"]),
            })
            if n % 50 == 0:
                print(f"  {n}/{len(sist)}", flush=True)
    if parcial:  # um pedaço do ano (um job do GitHub Actions); o job final junta tudo com --juntar
        os.makedirs(saida, exist_ok=True)
        _csv(os.path.join(saida, f"parcial_{parcial}.csv"), linhas)
        with open(os.path.join(saida, f"parcial_{parcial}.json"), "w") as f:
            json.dump({"por_mod": {str(k): v for k, v in por_mod.items()}, "pulos": pulos, "seg": time.time() - t0}, f)
        print(f"parcial {parcial}: {len(todas)} contratações, {len(linhas)} de sistemas", flush=True)
        return
    _escrever(saida, ini, fim, len(todas), por_mod, linhas, pulos, time.time() - t0)


def _csv(caminho, linhas):
    cols = list(linhas[0].keys()) if linhas else ["id_pncp"]
    with open(caminho, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, cols, delimiter=";")
        w.writeheader()
        w.writerows(linhas)
    return cols


def _escrever(saida, ini, fim, n_todas, por_mod, linhas, pulos, seg):
    linhas.sort(key=lambda r: (r["publicacao"], r["id_pncp"]))
    os.makedirs(saida, exist_ok=True)
    base = os.path.join(saida, f"sistemas_{ini.year}")
    cols = _csv(base + ".csv", linhas)
    _xlsx(base + ".xlsx", cols, linhas)
    with open(base + ".md", "w", encoding="utf-8") as f:
        f.write(_resumo(ini, fim, n_todas, por_mod, linhas, pulos, seg))
    print(open(base + ".md", encoding="utf-8").read())


def juntar(pasta, saida, ini, fim):
    """Junta os pedaços (parcial_*.csv/json) num resultado só."""
    linhas, vistos, por_mod, pulos, seg, n = [], set(), Counter(), 0, 0.0, 0
    for nome in sorted(os.listdir(pasta)):
        caminho = os.path.join(pasta, nome)
        if nome.endswith(".json"):
            j = json.load(open(caminho))
            por_mod.update({int(k): v for k, v in j["por_mod"].items()})
            pulos += j["pulos"]
            seg = max(seg, j["seg"])
            n += 1
        elif nome.endswith(".csv"):
            for r in csv.DictReader(open(caminho, encoding="utf-8-sig"), delimiter=";"):
                if r.get("id_pncp") and r["id_pncp"] not in vistos:
                    vistos.add(r["id_pncp"])
                    for k in ("valor_estimado", "valor_homologado"):
                        r[k] = float(r[k] or 0)
                    linhas.append(r)
    print(f"{n} pedaços juntados", flush=True)
    _escrever(saida, ini, fim, sum(por_mod.values()), por_mod, linhas, pulos, seg)


_ILEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _limpo(v):
    return _ILEGAL.sub(" ", v) if isinstance(v, str) else v


def _xlsx(caminho, cols, linhas):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Sistemas"
    ws.append(cols)
    for r in linhas:
        ws.append([_limpo(r[c]) for c in cols])
    ws.auto_filter.ref = ws.dimensions
    ws.freeze_panes = "A2"
    for col, larg in zip("ABCDEFGHIJKLMNOP", (26, 22, 11, 16, 30, 70, 18, 14, 14, 14, 34, 18, 12, 8, 60, 40)):
        ws.column_dimensions[col].width = larg
    wb.save(caminho)


def _brl(v):
    return "R$ " + f"{v:,.0f}".replace(",", ".")


def _resumo(ini, fim, n_todas, por_mod, linhas, pulos, seg):
    out = [f"# Licitações de sistemas no Ceará ({ini:%d/%m/%Y} a {fim:%d/%m/%Y})", "",
           f"Fonte: PNCP, todas as contratações do CE publicadas no período ({n_todas} lidas"
           + (f", {pulos} páginas puladas por erro do PNCP" if pulos else "") + f", {seg / 60:.0f} min).", ""]
    out += ["## Quantas", "", "| Modalidade | Contratações lidas | De sistemas | Entregáveis | Licença de terceiro | Homologadas (entregáveis) |",
            "|---|---:|---:|---:|---:|---:|"]
    for mod, nome in MODALIDADES.items():
        ls = [r for r in linhas if r["modalidade"] == nome]
        if not por_mod.get(mod) and not ls:
            continue
        ent = [r for r in ls if r["tipo"] == "entregável"]
        out.append(f"| {nome} | {por_mod.get(mod, 0)} | {len(ls)} | {len(ent)} | {len(ls) - len(ent)} | "
                   f"{sum(1 for r in ent if r['valor_homologado'])} |")
    ent = [r for r in linhas if r["tipo"] == "entregável"]
    for nome in ("Dispensa", None):
        ls = [r for r in ent if r["modalidade"] == nome] if nome else ent
        hom = [float(r["valor_homologado"]) for r in ls if r["valor_homologado"]]
        if hom:
            out += ["", f"**{'Dispensas' if nome else 'Todas as modalidades'}, entregáveis homologados:** {len(hom)}, "
                    f"soma {_brl(sum(hom))}, mediana {_brl(statistics.median(hom))} por contratação."]
    out += ["", "## Dispensas de sistemas entregáveis por mês", "", "| Mês | Dispensas | Valor homologado |", "|---|---:|---:|"]
    mes = defaultdict(lambda: [0, 0.0])
    for r in ent:
        if r["modalidade"] == "Dispensa":
            m = mes[r["publicacao"][:7]]
            m[0] += 1
            m[1] += float(r["valor_homologado"] or 0)
    for k in sorted(mes):
        out.append(f"| {k} | {mes[k][0]} | {_brl(mes[k][1])} |")
    out += ["", "## Quem mais ganha (entregáveis, todas as modalidades)", "", "| Fornecedor | Porte | Vitórias | Valor homologado |",
            "|---|---|---:|---:|"]
    ganh = defaultdict(lambda: [0, 0.0, ""])
    for r in ent:
        if r["vencedor"]:
            g = ganh[r["vencedor"]]
            g[0] += 1
            g[1] += float(r["valor_homologado"] or 0)
            g[2] = r["porte_vencedor"]
    for nome, (n, v, porte) in sorted(ganh.items(), key=lambda x: (-x[1][0], -x[1][1]))[:25]:
        out.append(f"| {nome} | {porte} | {n} | {_brl(v)} |")
    out += ["", "## Municípios que mais contratam (entregáveis)", "", "| Município | Contratações |", "|---|---:|"]
    for m, n in Counter(r["municipio"] for r in ent).most_common(20):
        out.append(f"| {m} | {n} |")
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--de", default=f"{date.today().year}-01-01")
    ap.add_argument("--ate", default=date.today().isoformat())
    ap.add_argument("--modalidades", default="8,6,7,4")
    ap.add_argument("--saida", default="analises")
    ap.add_argument("--parcial", help="nome do pedaço (grava parcial_<nome>.csv/json em --saida)")
    ap.add_argument("--juntar", help="pasta com os pedaços para juntar")
    a = ap.parse_args()
    de, ate = date.fromisoformat(a.de), date.fromisoformat(a.ate)
    if a.juntar:
        juntar(a.juntar, a.saida, de, ate)
    else:
        rodar(de, ate, [int(m) for m in a.modalidades.split(",")], a.saida, a.parcial)
