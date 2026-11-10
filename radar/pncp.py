"""Cliente da API pública do PNCP (sem captcha, sem login)."""
import json
import time
import urllib.error
import urllib.request
from datetime import date, timedelta

BASE = "https://pncp.gov.br/api"
UA = "radar-licitacoes/1.0 (LK Infortech)"


def get(url, tentativas=4):
    erro = None
    for i in range(tentativas):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=60) as r:
                corpo = r.read()
                return json.loads(corpo) if corpo else None
        except urllib.error.HTTPError as e:
            if e.code in (204, 404):
                return None
            erro = e
        except Exception as e:  # rede, timeout, JSON truncado
            erro = e
        time.sleep(min(3 * (i + 1), 15))
    raise RuntimeError(f"PNCP não respondeu: {url} ({erro})")


def abertas(uf="CE", modalidades=(8, 6, 7)):
    """Contratações com prazo de proposta em aberto."""
    fim = (date.today() + timedelta(days=365)).strftime("%Y%m%d")
    out = []
    for mod in modalidades:
        p = 1
        while True:
            j = get(f"{BASE}/consulta/v1/contratacoes/proposta?dataFinal={fim}&uf={uf}"
                    f"&codigoModalidadeContratacao={mod}&pagina={p}&tamanhoPagina=50")
            if not j or not j.get("data"):
                break
            out += j["data"]
            if p >= (j.get("totalPaginas") or 1):
                break
            p += 1
    return out


def itens(cnpj, ano, seq):
    out, p = [], 1
    while True:
        j = get(f"{BASE}/pncp/v1/orgaos/{cnpj}/compras/{ano}/{seq}/itens?pagina={p}&tamanhoPagina=500")
        if not j:
            break
        out += j
        if len(j) < 500:
            break
        p += 1
    return out


def arquivos(cnpj, ano, seq):
    return get(f"{BASE}/pncp/v1/orgaos/{cnpj}/compras/{ano}/{seq}/arquivos") or []


def link_pncp(cnpj, ano, seq):
    return f"https://pncp.gov.br/app/editais/{cnpj}/{ano}/{seq}"
