"""Confere a empresa nos cadastros de punidos e guarda o resultado com a data (tabela consultas).

- CEIS e CNEP: a CGU publica a lista inteira todo dia. Baixamos e procuramos aqui, sem mandar dado nosso a ninguém. O
  sócio é procurado pelo nome completo: se aparecer, pode ser homônimo, e a tela pede para conferir.
- CNJ (improbidade): consulta aberta pelo CNPJ. Só a empresa.
- TCU: o site não atende robô. Fica para conferir na tela, como o CNJ do sócio.

Só grava "nada consta" quando a resposta prova que a busca funcionou.

    python -m radar.sancoes            # confere o que tem mais de um dia (o coletor chama)
"""
import csv
import io
import re
import urllib.parse
import urllib.request
import zipfile

from . import db, papelada
from .normaliza import norm

_UA = {"User-Agent": "Mozilla/5.0"}
_LISTA = "https://portaldatransparencia.gov.br/download-de-dados/"
_CNJ = "https://www.cnj.jus.br/improbidade_adm/consultar_requerido.php"
MINIMO = {"ceis": 5000, "cnep": 300}   # menos que isso = arquivo quebrado (em 31/12/2026: 23.478 e 1.909)


def _abrir(url, dados=None):
    with urllib.request.urlopen(urllib.request.Request(url, data=dados, headers=_UA), timeout=90) as r:
        return r.read()


def baixar_lista(cadastro):
    """[{coluna: valor}] da lista mais nova publicada."""
    pagina = _abrir(_LISTA + cadastro).decode("utf-8", "replace")
    datas = re.findall(r'"ano"\s*:\s*"(\d{4})",\s*"mes"\s*:\s*"(\d{2})",\s*"dia"\s*:\s*"(\d{2})"', pagina)
    if not datas:
        raise ValueError(f"{cadastro}: a página não informa a data da lista")
    z = zipfile.ZipFile(io.BytesIO(_abrir(_LISTA + cadastro + "/" + "".join(max(datas)))))
    linhas = list(csv.DictReader(io.StringIO(z.read(z.namelist()[0]).decode("latin-1")), delimiter=";"))
    if len(linhas) < MINIMO[cadastro] or "CPF OU CNPJ DO SANCIONADO" not in linhas[0]:
        raise ValueError(f"{cadastro}: lista incompleta ({len(linhas)} linhas)")
    return linhas


def procurar(linhas, cnpj, socio):
    """{"empresa": detalhe ou None, "socio": detalhe ou None}. A empresa é achada pela raiz do CNPJ (matriz e filiais)."""
    achou = dict(empresa=None, socio=None)
    raiz, nome = re.sub(r"\D", "", cnpj)[:8], norm(socio or "").strip()
    for x in linhas:
        doc = re.sub(r"\D", "", x["CPF OU CNPJ DO SANCIONADO"] or "")
        diz = f"{(x.get('CATEGORIA DA SANÇÃO') or 'punição').strip()}, {(x.get('ÓRGÃO SANCIONADOR') or '').strip()}"[:200]
        if len(doc) == 14 and doc[:8] == raiz:
            achou["empresa"] = diz
        if nome and x.get("TIPO DE PESSOA") == "F" and norm(x["NOME DO SANCIONADO"] or "").strip() == nome:
            achou["socio"] = "mesmo nome, pode ser outra pessoa: " + diz
    return achou


def cnj(cnpj, abrir=_abrir):
    """Detalhe do registro de improbidade da empresa, ou None quando o CNJ responde que não encontrou."""
    args = ["", "", "", re.sub(r"\D", "", cnpj), "", "J", "I", "0", "POSICAO_INICIAL_PAGINACAO_PHP0", "QUANTIDADE_REGISTROS_PAGINACAO15"]
    corpo = urllib.parse.urlencode([("rs", "pesquisarRequeridoGetTabela"), ("rst", ""), ("rsrnd", "1")] + [("rsargs[]", a) for a in args])
    texto = norm(abrir(_CNJ, corpo.encode()).decode("latin-1"))
    if "NENHUM REQUERIDO ENCONTRADO" in texto:
        return None
    if "PROCESSO" in texto and re.search(r"REGISTROS", texto):
        return "há processo no nome da empresa"
    raise ValueError("cnj: resposta que não reconheço")


def rodar(conn, forcar=False):
    papelada.preparar(conn)
    emp = db.cfg(conn).get("empresa") or {}
    if not re.sub(r"\D", "", emp.get("cnpj") or ""):
        print("sanções: sem CNPJ da empresa em Ajustes")
        return
    feitas = {r[0] for r in conn.execute(
        "SELECT cadastro FROM consultas WHERE fonte = 'robô' AND alvo = 'empresa' AND conferido_em > now() - interval '20 hours'").fetchall()}
    conn.commit()
    for k in ("ceis", "cnep", "cnj"):
        if k in feitas and not forcar:
            continue
        try:
            achou = dict(empresa=cnj(emp["cnpj"])) if k == "cnj" else procurar(baixar_lista(k), emp["cnpj"], emp.get("representante"))
        except Exception as e:  # noqa: BLE001 — site fora do ar: vale a última conferência, com a data dela
            print(f"sanções: {k} não respondeu ({type(e).__name__}: {e})", flush=True)
            continue
        for alvo, detalhe in achou.items():
            if alvo == "socio" and not emp.get("representante"):
                continue
            papelada.anotar(conn, k, alvo, detalhe is not None, "robô", detalhe or ("busca pelo seu nome" if alvo == "socio" else None))
            print(f"sanções: {k} {alvo}: {'CONSTA' if detalhe else 'nada consta'}", flush=True)
        conn.commit()


if __name__ == "__main__":
    with db.conectar() as cx:
        rodar(cx)
