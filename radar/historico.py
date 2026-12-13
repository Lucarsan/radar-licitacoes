"""Histórico dos órgãos de uma lista de contratações: quem fornecia sistema antes, como a dispensa foi feita e os
documentos completos (TR, atas, termos de julgamento).

    python -m radar.historico analises/entrada/dispensas_sistemas_80_ids.csv --saida analises/historico_80

Gera <saida>_compras.csv (modo de disputa e amparo de cada contratação), <saida>_orgaos.csv (contratações de sistemas
dos mesmos órgãos de 2023 a 2025, com vencedor) e <saida>_textos/ (todos os documentos, sem corte).
"""
import argparse
import csv
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from . import act
from . import julgamento as J
from . import pncp, servicos
from .varredura_sistemas import MODALIDADES, SOFTWARE, _vencedores, tipo_sistema

MODS_HIST = (8, 9, 6, 7, 4)   # 9 = inexigibilidade (sistema "exclusivo" contratado direto)
MAX_TEXTO = 600_000


def _compra(r):
    cnpj, ano, seq = r["cnpj"], int(r["ano"]), int(r["sequencial"])
    try:
        c = pncp.get(f"{pncp.BASE}/consulta/v1/orgaos/{cnpj}/compras/{ano}/{seq}", tentativas=3) or {}
    except Exception:  # noqa: BLE001
        c = {}
    partes = []
    try:
        arqs = [a for a in pncp.arquivos(cnpj, ano, seq) if a.get("statusAtivo") is not False]
    except Exception:  # noqa: BLE001
        arqs = []
    for a in arqs[:12]:
        url = a.get("url") or a.get("uri")
        try:
            dados = J.baixar(url) if url else None
        except Exception:  # noqa: BLE001
            continue
        for nome, pdf in J._pdfs(dados or b"", a.get("titulo") or ""):
            t = act._texto(pdf)
            partes.append(f"\n\n===== {nome} [{a.get('tipoDocumentoNome')}] =====\n{t}")
    txt = "".join(partes)[:MAX_TEXTO]
    return dict(id_pncp=r["id_pncp"], cnpj=cnpj, modo_disputa=c.get("modoDisputaNome"), amparo=(c.get("amparoLegal") or {}).get("nome"),
                srp=c.get("srp"), abertura=c.get("dataAberturaProposta"), encerramento=c.get("dataEncerramentoProposta"),
                link_sistema=c.get("linkSistemaOrigem"), n_arquivos=len(arqs),
                arquivos=" | ".join(f"{a.get('tipoDocumentoNome')}: {a.get('titulo')}" for a in arqs)[:1500]), txt


def _orgao(cnpj):
    out = []
    for ano in (2023, 2024, 2025):
        for mod in MODS_HIST:
            p, total = 1, 1
            while p <= total:
                url = (f"{pncp.BASE}/consulta/v1/contratacoes/publicacao?dataInicial={ano}0101&dataFinal={ano}1231"
                       f"&codigoModalidadeContratacao={mod}&cnpj={cnpj}&pagina={p}&tamanhoPagina=50")
                try:
                    j = pncp.get(url, tentativas=4)
                except Exception as ex:  # noqa: BLE001
                    print(f"  aviso {cnpj} {ano} mod {mod}: {ex}", flush=True)
                    break
                if not j or not j.get("data"):
                    break
                out += [c for c in j["data"] if SOFTWARE in servicos.classificar(c.get("objetoCompra") or "")]
                total = j.get("totalPaginas") or 1
                p += 1
    linhas = []
    for c in out:
        c, descr, venc = _vencedores(c)
        top = max(venc, key=lambda v: v[3]) if venc else ("", "", "", 0)
        linhas.append(dict(cnpj=cnpj, orgao=(c.get("orgaoEntidade") or {}).get("razaoSocial"),
                           unidade=(c.get("unidadeOrgao") or {}).get("nomeUnidade"), id_pncp=c["numeroControlePNCP"],
                           data=(c.get("dataPublicacaoPncp") or "")[:10],
                           modalidade=MODALIDADES.get(c.get("modalidadeId"), c.get("modalidadeNome")),
                           objeto=" ".join((c.get("objetoCompra") or "").split()), tipo=tipo_sistema(c.get("objetoCompra")),
                           valor_estimado=c.get("valorTotalEstimado"), valor_homologado=c.get("valorTotalHomologado"),
                           vencedor=top[0], cnpj_vencedor=top[1], porte=top[2], fornecedores=" | ".join(sorted({v[0] for v in venc})),
                           itens=descr or "",
                           link=pncp.link_pncp(c["orgaoEntidade"]["cnpj"], c["anoCompra"], c["sequencialCompra"])))
    print(f"  órgão {cnpj}: {len(linhas)} contratações de sistemas em 2023-2025", flush=True)
    return linhas


def _gravar(caminho, rows):
    cols = max((list(x.keys()) for x in rows), key=len, default=["id_pncp"])
    with open(caminho, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, cols, delimiter=";")
        w.writeheader()
        w.writerows(rows)


def rodar(entrada, saida, so_textos=False):
    with open(entrada, encoding="utf-8-sig") as f:
        lista = list(csv.DictReader(f))
    pasta = saida + "_textos"
    os.makedirs(pasta, exist_ok=True)
    compras = []
    with ThreadPoolExecutor(4) as ex:
        for r, (info, txt) in zip(lista, ex.map(_compra, lista)):
            compras.append(info)
            with open(os.path.join(pasta, f"{r['cnpj']}_{r['ano']}_{r['sequencial']}.txt"), "w", encoding="utf-8") as f:
                f.write(txt)
            print(f"  {r['id_pncp']}: {info['modo_disputa']} · {info['n_arquivos']} arquivos · {len(txt)} caracteres", flush=True)
    _gravar(saida + "_compras.csv", compras)
    if so_textos:
        return
    cnpjs = sorted({r["cnpj"] for r in lista})
    with ThreadPoolExecutor(4) as ex:
        orgaos = [x for ls in ex.map(_orgao, cnpjs) for x in ls]
    _gravar(saida + "_orgaos.csv", orgaos)
    print(f"{len(compras)} contratações, {len(orgaos)} contratações de sistemas anteriores em {len(cnpjs)} órgãos ({date.today()})")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("entrada")
    ap.add_argument("--saida", default="analises/historico")
    ap.add_argument("--so-textos", action="store_true", help="só baixa os documentos (sem o histórico dos órgãos)")
    a = ap.parse_args()
    rodar(a.entrada, a.saida, a.so_textos)
