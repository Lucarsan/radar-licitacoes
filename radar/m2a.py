"""Licitações da M2A Compras (compras.m2atecnologia.com.br), lidas direto na plataforma.

Por que: a maior parte das dispensas de sistemas do Ceará roda na M2A, e o aviso (com prazo de proposta) costuma
chegar ao PNCP só semanas depois do prazo (radar PR #67: 210 dispensas de sistemas da M2A em 2026 chegaram tarde).
A M2A publica a lista de processos na página pública "Processos" (sem login, sem captcha):

  /processos/tabela/?regiao=2&situacao=4&page=N   lista (JSON com o HTML dos cartões), 10 por página
  /processos/publicacao/<uuid>/<slug>/            página do processo: prazos, itens, documentos, link do PNCP

O robô lê a lista do Nordeste com situação "Recebendo propostas", fica com as dos estados marcados e abre só as que parecem
sistemas (mesma regra das Oportunidades). Cada uma entra em `compras` com id "M2A-<uuid>" e cnpj vazio.

Regras do radar mantidas:
  - só sistemas (servicos.classificar) e sem revenda de licença (o portal já descarta modulos.e_terceiro);
  - dispensa só com prova de que era aberta: estar na M2A "Recebendo propostas" com prazo de proposta é o próprio
    aviso com prazo, publicado na plataforma onde a proposta é enviada.

Quando a mesma licitação chega ao PNCP (o link da plataforma no PNCP leva o mesmo uuid), a cópia da M2A vira
duplicata da do PNCP (radar/duplicadas.py) e some das listas.
"""
import html as _html
import re
import time
import unicodedata
from datetime import datetime

import requests

BASE = "https://compras.m2atecnologia.com.br"
PLATAFORMA = "M2A tecnologia"
UA = "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"
TIMEOUT = (10, 40)
PREFIXO = "M2A-"

# modalidade da M2A -> código do PNCP (o resto do radar filtra pelo código)
MODALIDADES = {
    "dispensa": 8, "dispensado": 8, "pregão eletrônico": 6, "pregao eletronico": 6, "pregão presencial": 7,
    "concorrência eletrônica": 4, "concorrência pública": 4, "concorrência": 4, "concorrência presencial": 5,
    "inexigibilidade": 9, "chamada pública": 12, "leilão": 1,
}
NOME_PNCP = {8: "Dispensa", 6: "Pregão - Eletrônico", 7: "Pregão - Presencial", 4: "Concorrência - Eletrônica",
             5: "Concorrência - Presencial", 9: "Inexigibilidade", 12: "Credenciamento", 1: "Leilão - Eletrônico"}

_RE_UUID = re.compile(r"/processos/publicacao/([0-9a-f]{32})/")


def uuid_do_link(link):
    """uuid do processo num link da M2A (o PNCP guarda esse link em linkSistemaOrigem)."""
    m = _RE_UUID.search(link or "")
    return m.group(1) if m else None


def _get(sess, url, json=False):
    for i in range(3):
        try:
            r = sess.get(url, timeout=TIMEOUT, headers={"User-Agent": UA, "X-Requested-With": "XMLHttpRequest"})
            if r.status_code == 200:
                return r.json() if json else r.text
            if r.status_code in (404, 410):
                return None
        except (requests.RequestException, ValueError):
            pass
        time.sleep(3 * (i + 1))
    raise RuntimeError(f"M2A não respondeu: {url}")


def _texto(h):
    """HTML -> texto com ' | ' entre os blocos (os rótulos e valores ficam em blocos separados)."""
    h = re.sub(r"<(script|style|svg)\b.*?</\1>", " ", h, flags=re.S | re.I)
    t = _html.unescape(re.sub(r"<[^>]+>", " | ", h))
    t = re.sub(r"\s+", " ", t)
    return re.sub(r"(\|\s*)+", "| ", t).strip(" |")


def _data(s):
    m = re.search(r"(\d{2})/(\d{2})/(\d{4})(?:\s*(?:às|as|-)?\s*(\d{1,2}):(\d{2}))?", s or "")
    if not m:
        return None
    d, mo, a, hh, mi = m.groups()
    return datetime(int(a), int(mo), int(d), int(hh or 23), int(mi or 59))


def _num(s):
    s = (s or "").strip().replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def _modalidade(nome):
    n = (nome or "").strip().lower()
    return MODALIDADES.get(n) or next((v for k, v in MODALIDADES.items() if n.startswith(k)), None)


def ler_lista(h):
    """Cartões da página de lista: objeto, modalidade, modo, abertura, situação, número, órgão, município, UF."""
    out = []
    for bloco in h.split('<div style="padding-bottom: 15px;">')[1:]:
        m = re.search(r'href="(/processos/publicacao/([0-9a-f]{32})/[^"]*)"', bloco)
        if not m:
            continue
        t = _texto(bloco)
        campos = t.split("| ")

        def depois(rotulo):
            for i, c in enumerate(campos):
                if c.strip().lower().startswith(rotulo.lower()) and i + 1 < len(campos):
                    return campos[i + 1].strip()
            return None
        orgao_mun = re.search(r"\|\s*([^|]+?)\s+-\s+([^|/]+?)\s*/\s*([A-Z]{2})\s*\|\s*Acessar processo", "| " + t + " |")
        numero = re.search(r"CERTAME LICITATÓRIO Nº\s*([^|]+)", t)
        out.append(dict(
            uuid=m.group(2), link=BASE + m.group(1), objeto=campos[0].strip(),
            modalidade=depois("Modalidade"), disputa=depois("Modo de disputa"),
            abertura=_data(depois("Abertura do certame")), situacao=depois("Situação"),
            numero=numero.group(1).strip() if numero else None,
            orgao=orgao_mun.group(1).strip() if orgao_mun else None,
            municipio=orgao_mun.group(2).strip() if orgao_mun else None,
            uf=orgao_mun.group(3) if orgao_mun else None))
    return out


def _paginas(h):
    return max([int(x) for x in re.findall(r"['\"]?page['\"]?\s*[:=]\s*['\"]?(\d+)", h)] + [1])


def ler_detalhe(h):
    """Página do processo: prazo de proposta, itens, documentos e o link do PNCP (quando já foi para lá)."""
    t = _texto(h)

    def rotulo(r):
        m = re.search(r"\|\s*" + r + r"[^|]*\|\s*([^|]+)", "| " + t)
        return m.group(1).strip() if m else None
    prazo = _data(rotulo(r"Recebimento de [Pp]ropostas")) or _data(rotulo(r"Limite (?:para )?(?:envio|recebimento) de propostas"))
    abertura = _data(rotulo(r"Abertura do certame"))
    itens = []
    m = re.search(r">\s*Itens\s*</a>(.*?)</table>", h, flags=re.S)
    if m:
        for tr in re.findall(r"<tr[^>]*kt-datatable__row[^>]*>(.*?)</tr>", m.group(1), flags=re.S):
            tds = [_texto(td) for td in re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.S)]
            if len(tds) >= 6 and tds[0].isdigit():
                itens.append(dict(numero=int(tds[0]), descricao=tds[1], unidade=tds[2], quantidade=_num(tds[3]),
                                  valor_unit=_num(tds[4]), valor_total=_num(tds[5])))
    docs = []
    m = re.search(r">\s*Documentos\s*</a>(.*?)</table>", h, flags=re.S)
    if m:
        for tr in re.findall(r"<tr[^>]*kt-datatable__row[^>]*>(.*?)</tr>", m.group(1), flags=re.S):
            a = re.search(r'href="([^"]+)"', tr)
            tds = [_texto(td) for td in re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.S)]
            if a and tds:
                docs.append(dict(titulo=tds[0], url=_html.unescape(a.group(1))))
    pncp = re.search(r'href="https?://pncp\.gov\.br/app/editais/(\d{14})/(\d{4})/(\d+)"', h)
    modo = rotulo(r"Modo de\s+disputa:")
    return dict(prazo=prazo, abertura=abertura, itens=itens, docs=docs, disputa=modo,
                criterio=rotulo(r"Critério de julgamento:"),
                pncp=(pncp.group(1), int(pncp.group(2)), int(pncp.group(3))) if pncp else None)


def coletar(ufs=("CE",), filtro=None, max_paginas=40, pausa=1.0, log=print):
    """Processos da M2A recebendo propostas nos estados (só do Nordeste), com o detalhe dos que passam no filtro(objeto)."""
    sess = requests.Session()
    cartoes, p, total = [], 1, 1
    while p <= min(total, max_paginas):
        j = _get(sess, f"{BASE}/processos/tabela/?search=&regiao=2&uf=&municipio=&modalidade=&modo_disputa="
                       f"&situacao=4&page={p}", json=True)
        h = (j or {}).get("html_table") or ""
        lidos = ler_lista(h)
        if not lidos:
            break
        cartoes += lidos
        total = max(total, _paginas(h))
        p += 1
        time.sleep(pausa)
    vistos, out = set(), []
    for c in cartoes:
        if c["uuid"] in vistos or c["uf"] not in ufs:
            continue
        vistos.add(c["uuid"])
        if filtro and not filtro(c["objeto"]):
            continue
        try:
            h = _get(sess, c["link"])
        except RuntimeError as ex:
            log("M2A: detalhe falhou", c["link"], ex)
            continue
        if not h:
            continue
        c.update({k: v for k, v in ler_detalhe(h).items() if v or k not in c})
        out.append(c)
        time.sleep(pausa)
    log(f"M2A: {len(cartoes)} processos recebendo propostas no Nordeste, {len(vistos)} em {', '.join(ufs)}, {len(out)} lidos")
    return out


def gravar(conn, lista, agora):
    """Grava/atualiza as da M2A que ainda não estão no PNCP. Devolve (novas, atualizadas)."""
    ja_no_pncp = {uuid_do_link(r[0]) for r in conn.execute(
        "SELECT link_origem FROM compras WHERE id NOT LIKE %s AND link_origem ILIKE %s",
        (PREFIXO + "%", "%m2atecnologia%")).fetchall()}
    antes = {r[0] for r in conn.execute("SELECT id FROM compras WHERE id LIKE %s", (PREFIXO + "%",)).fetchall()}
    novas, atualizadas = [], []
    for c in lista:
        mod = _modalidade(c.get("modalidade"))
        enc = c.get("prazo") or c.get("abertura")
        if not mod or not enc or enc <= agora or c["uuid"] in ja_no_pncp:
            continue
        cid = PREFIXO + c["uuid"]
        valor = sum(i["valor_total"] or 0 for i in c.get("itens") or []) or None
        disputa = c.get("disputa") or ""
        if mod == 8 and not re.search(r"aberto|fechado", disputa, re.I):
            disputa = "Não se aplica"  # dispensa com aviso: manda proposta até o prazo
        conn.execute("""
            INSERT INTO compras(id,cnpj,ano,seq,numero,orgao,unidade,municipio,uf,modalidade_id,modalidade,disputa,
                                abertura,encerramento,objeto,valor_estimado,link_origem,plataforma,situacao,publicado,
                                atualizado_pncp,itens_ok,arquivos_ok,julgamento_ok,valor_edital_ok,subitens_ok,resultado_ok)
            VALUES (%s,'',%s,0,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,true,true,true,true,true,true)
            ON CONFLICT (id) DO UPDATE SET encerramento=excluded.encerramento, abertura=excluded.abertura,
                situacao=excluded.situacao, valor_estimado=excluded.valor_estimado, objeto=excluded.objeto,
                disputa=excluded.disputa""",
            (cid, enc.year, c.get("numero"), c.get("orgao"), c.get("orgao"), c.get("municipio"), c.get("uf"), mod,
             NOME_PNCP.get(mod, c.get("modalidade")), disputa, c.get("abertura"), enc, c.get("objeto"), valor,
             c["link"], PLATAFORMA, c.get("situacao"), agora, agora))
        if c.get("pncp"):  # a M2A já mandou para o PNCP: chave para juntar com a de lá (radar/duplicadas.py)
            conn.execute("UPDATE compras SET processo=%s WHERE id=%s", ("PNCP %s/%s/%s" % c["pncp"], cid))
        ib = _ibge(conn).get((c.get("uf"), _norm(c.get("municipio"))))
        if ib:
            conn.execute("UPDATE compras SET ibge=%s WHERE id=%s", (ib, cid))
        conn.execute("DELETE FROM compra_itens WHERE compra_id=%s", (cid,))
        for i in c.get("itens") or []:
            conn.execute("""INSERT INTO compra_itens(compra_id,numero,descricao,quantidade,unidade,valor_unit_est,valor_total)
                            VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                         (cid, i["numero"], i["descricao"], i["quantidade"], i["unidade"], i["valor_unit"], i["valor_total"]))
        conn.execute("DELETE FROM compra_arquivos WHERE compra_id=%s", (cid,))
        for n, d in enumerate(c.get("docs") or [], 1):
            conn.execute("INSERT INTO compra_arquivos VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                         (cid, n, d["titulo"], "M2A", d["url"]))
        (atualizadas if cid in antes else novas).append(cid)
    conn.commit()
    return novas, atualizadas


_MUN = {}


def _norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z]", "", s.lower())


def _ibge(conn):
    """{(uf, nome normalizado): ibge} dos municípios (a M2A traz só o nome)."""
    if not _MUN:
        _MUN.update({(u, _norm(n)): i for i, n, u in conn.execute("SELECT ibge, nome, uf FROM municipios").fetchall()})
    return _MUN


def ligar_ao_pncp(conn):
    """Cópias da M2A cuja licitação já chegou ao PNCP (abertas ou já encerradas) viram duplicata da do PNCP.
    As abertas o radar/duplicadas.py também junta; aqui cobre as encerradas, que lá não são recalculadas."""
    n = conn.execute("""
        UPDATE compras m SET duplicata_de = p.id
        FROM compras p
        WHERE m.id LIKE %(pre)s AND m.duplicata_de IS NULL AND p.id NOT LIKE %(pre)s
          AND (p.link_origem ILIKE '%%/processos/publicacao/' || substr(m.id, %(n)s) || '/%%'
               OR m.processo = 'PNCP ' || p.cnpj || '/' || p.ano || '/' || p.seq)""",
        dict(pre=PREFIXO + "%", n=len(PREFIXO) + 1)).rowcount
    conn.commit()
    return n


def sincronizar(conn, ufs=("CE",)):
    """Uma rodada: lê a M2A e grava. Só sistemas (o resto da M2A não interessa ao radar)."""
    from . import db, servicos
    lista = coletar(ufs, filtro=lambda obj: servicos.SISTEMAS in servicos.classificar(obj, ""))
    novas, atualizadas = gravar(conn, lista, db.agora())
    return novas, atualizadas, ligar_ao_pncp(conn)
