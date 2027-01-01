"""Cliente da API pública do PNCP (sem captcha, sem login)."""
import json
import time
import urllib.error
import urllib.request
from datetime import date, timedelta

BASE = "https://pncp.gov.br/api"
UA = "radar-licitacoes/1.0 (LK Infortech)"


def get(url, tentativas=5):
    erro = None
    for i in range(tentativas):
        espera = min(3 * (i + 1), 15)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=60) as r:
                corpo = r.read()
                return json.loads(corpo) if corpo else None
        except urllib.error.HTTPError as e:
            if e.code in (204, 404):
                return None
            erro = e
            if e.code == 429:  # PNCP pediu calma: espera o que ele mandar (ou cada vez mais)
                try:
                    espera = max(int(e.headers.get("Retry-After") or 0), 20 * (i + 1))
                except ValueError:
                    espera = 20 * (i + 1)
        except Exception as e:  # rede, timeout, JSON truncado
            erro = e
        if i < tentativas - 1:
            time.sleep(min(espera, 90))
    raise RuntimeError(f"PNCP não respondeu: {url} ({erro})")


def abertas(uf="CE", modalidades=(8, 6, 7), tentativas=5):
    """Contratações com prazo de proposta em aberto."""
    fim = (date.today() + timedelta(days=365)).strftime("%Y%m%d")
    out = []
    for mod in modalidades:
        p = 1
        while True:
            j = get(f"{BASE}/consulta/v1/contratacoes/proposta?dataFinal={fim}&uf={uf}"
                    f"&codigoModalidadeContratacao={mod}&pagina={p}&tamanhoPagina=50", tentativas)
            if not j or not j.get("data"):
                break
            out += j["data"]
            if p >= (j.get("totalPaginas") or 1):
                break
            p += 1
    return out


def itens(cnpj, ano, seq, tentativas=5):
    out, p = [], 1
    while True:
        j = get(f"{BASE}/pncp/v1/orgaos/{cnpj}/compras/{ano}/{seq}/itens?pagina={p}&tamanhoPagina=500", tentativas)
        if not j:
            break
        out += j
        if len(j) < 500:
            break
        p += 1
    return out


def compra(cnpj, ano, seq, tentativas=5):
    """Uma contratação, no mesmo formato da lista de abertas."""
    return get(f"{BASE}/consulta/v1/orgaos/{cnpj}/compras/{ano}/{seq}", tentativas)


def arquivos(cnpj, ano, seq):
    return get(f"{BASE}/pncp/v1/orgaos/{cnpj}/compras/{ano}/{seq}/arquivos") or []


def link_pncp(cnpj, ano, seq):
    return f"https://pncp.gov.br/app/editais/{cnpj}/{ano}/{seq}"
