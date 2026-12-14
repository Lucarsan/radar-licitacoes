"""Raio-X das disputas: acompanha licitações escolhidas até o resultado e junta tudo sobre elas.

Automático (PNCP): importa a licitação (mesmo encerrada), itens, arquivos e o resultado oficial de cada item
(quem ganhou, porte, preço). A leitura completa (participantes, lances, desclassificações e motivos, marca e
modelo) vem da plataforma da disputa e é registrada em `participantes` e `disputa_notas`.
"""
import re
from concurrent.futures import ThreadPoolExecutor

from . import db, match, pncp

# Desligado em 14/12/2026: a lista era de produtos e a análise das disputas de sistemas é feita na conversa com o Claude
# (a tela Encerradas mostra vencedor e valor). Os dados ficam no banco; para religar, True aqui e em web.RAIOX_LIGADO.
LIGADO = False

_ID = re.compile(r"(\d{14})-\d-(\d{1,6})/(\d{4})")
_LINK = re.compile(r"editais/(\d{14})/(\d{4})/(\d+)")


def normalizar_id(texto):
    """Aceita o número de controle do PNCP ou o link da página do edital no PNCP."""
    t = (texto or "").strip()
    m = _ID.search(t)
    if m:
        return f"{m.group(1)}-1-{int(m.group(2)):06d}/{m.group(3)}"
    m = _LINK.search(t)
    if m:
        return f"{m.group(1)}-1-{int(m.group(3)):06d}/{m.group(2)}"
    return None


def _partes(cid):
    m = _ID.match(cid)
    return m.group(1), int(m.group(3)), int(m.group(2))


def importar(conn, cid):
    """Garante a licitação em `compras` (busca no PNCP se ainda não está)."""
    if conn.execute("SELECT 1 FROM compras WHERE id=%s", (cid,)).fetchone():
        return True
    from .coletor import gravar_compras
    cnpj, ano, seq = _partes(cid)
    c = pncp.get(f"{pncp.BASE}/consulta/v1/orgaos/{cnpj}/compras/{ano}/{seq}")
    if not c or not c.get("numeroControlePNCP"):
        return False
    gravar_compras(conn, [c])
    conn.execute("UPDATE compras SET notificado=true WHERE id=%s", (cid,))
    conn.commit()
    return True


def _itens(conn, cid, its):
    # o lote de cada item (lido do edital ou informado à mão) não vem do PNCP: guarda antes de regravar os itens
    lotes = dict(conn.execute("SELECT numero, grupo FROM compra_itens WHERE compra_id=%s AND grupo IS NOT NULL",
                              (cid,)).fetchall())
    conn.execute("DELETE FROM compra_itens WHERE compra_id=%s", (cid,))
    with conn.cursor() as cur:
        cur.executemany("""INSERT INTO compra_itens(compra_id,numero,descricao,quantidade,unidade,valor_unit_est,
                           valor_total,beneficio,situacao,catmat) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                           ON CONFLICT DO NOTHING""",
                        [(cid, i["numeroItem"], " ".join((i.get("descricao") or "").split()), i.get("quantidade"),
                          i.get("unidadeMedida"), i.get("valorUnitarioEstimado"), i.get("valorTotal"),
                          i.get("tipoBeneficioNome"), i.get("situacaoCompraItemNome"), i.get("catalogoCodigoItem"))
                         for i in its])
    conn.execute("UPDATE compras SET itens_ok=true WHERE id=%s", (cid,))
    for grupo in set(lotes.values()):
        conn.execute("UPDATE compra_itens SET grupo=%s WHERE compra_id=%s AND numero = ANY(%s)",
                     (grupo, cid, [n for n, g in lotes.items() if g == grupo]))
    # grupos lidos do relatório da plataforma continuam valendo depois de recarregar os itens
    conn.execute("""UPDATE compra_itens ci SET grupo=dl.lote FROM disputa_lotes dl
                    WHERE ci.compra_id=%s AND dl.compra_id=ci.compra_id AND ci.numero = ANY(dl.itens)""", (cid,))


def atualizar(conn, ids=None):
    """Atualiza itens, arquivos e resultados das licitações observadas. Retorna nº de itens com resultado."""
    ids = ids or [r[0] for r in conn.execute("SELECT compra_id FROM observadas WHERE status <> 'analisada'").fetchall()]
    total = 0
    for cid in ids:
        try:
            if not importar(conn, cid):
                print("não achei no PNCP:", cid)
                continue
            cnpj, ano, seq = _partes(cid)
            its = pncp.itens(cnpj, ano, seq)
            if its:
                _itens(conn, cid, its)
            try:
                arqs = pncp.arquivos(cnpj, ano, seq)
                conn.execute("DELETE FROM compra_arquivos WHERE compra_id=%s", (cid,))
                for a in arqs:
                    if a.get("statusAtivo") is not False:
                        conn.execute("INSERT INTO compra_arquivos VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                                     (cid, a.get("sequencialDocumento"), a.get("titulo"), a.get("tipoDocumentoNome"), a.get("url")))
            except Exception as ex:
                print("arquivos:", cid, ex)
            com_res = [i["numeroItem"] for i in its or [] if i.get("temResultado")]

            def res(n):
                try:
                    return n, pncp.get(f"{pncp.BASE}/pncp/v1/orgaos/{cnpj}/compras/{ano}/{seq}/itens/{n}/resultados") or []
                except Exception:
                    return n, None

            with ThreadPoolExecutor(8) as ex:
                for n, rs in ex.map(res, com_res):
                    if rs is None:
                        continue
                    conn.execute("DELETE FROM resultados_item WHERE compra_id=%s AND item_numero=%s", (cid, n))
                    for r in rs:
                        conn.execute("""INSERT INTO resultados_item(compra_id,item_numero,fornecedor,cnpj,porte,valor_unit,
                                        quantidade,data,situacao) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                                     (cid, n, r.get("nomeRazaoSocialFornecedor"), r.get("niFornecedor") or "?",
                                      r.get("porteFornecedorNome"), r.get("valorUnitarioHomologado"),
                                      r.get("quantidadeHomologada"), (r.get("dataResultado") or "")[:10] or None,
                                      r.get("situacaoCompraItemResultadoNome")))
                    total += 1
            if com_res:
                conn.execute("UPDATE observadas SET status='resultado', atualizado=now() WHERE compra_id=%s AND status='aguardando'", (cid,))
            match.recalcular(conn, db.cfg(conn), [cid])
            conn.commit()
        except Exception as ex:
            conn.rollback()
            print("raio-x falhou:", cid, ex)
    return total


def analise(conn, cid, cfg):
    """Tudo o que a página do raio-X mostra, item a item."""
    mm = cfg["margem_min_pct"] / 100
    itens = conn.execute("""SELECT numero, descricao, quantidade, unidade, valor_unit_est FROM compra_itens
                            WHERE compra_id=%s ORDER BY numero""", (cid,)).fetchall()
    res = {}
    for n, forn, cnpj, porte, vu, q, data, sit in conn.execute(
            """SELECT item_numero, fornecedor, cnpj, porte, valor_unit, quantidade, data, situacao
               FROM resultados_item WHERE compra_id=%s""", (cid,)).fetchall():
        res.setdefault(n, []).append(dict(fornecedor=forn, cnpj=cnpj, porte=porte, valor=float(vu) if vu is not None else None,
                                          qtd=q, data=data, situacao=sit))
    nossos = {}
    for r in conn.execute("""SELECT m.item_numero, ic.nome, ic.id, m.custo_unit, m.preco_minimo, co.fornecedor_nome,
                             m.confianca, m.alerta
                             FROM matches m JOIN itens_catalogo ic ON ic.id=m.catalogo_id
                             LEFT JOIN cotacoes co ON co.id=m.cotacao_id WHERE m.compra_id=%s
                             ORDER BY (m.confianca = 'baixa'), m.custo_unit""", (cid,)).fetchall():
        nossos.setdefault(r[0], dict(nome=r[1], cat=r[2], custo=float(r[3]), pmin=float(r[4]) if r[4] else None, forn=r[5],
                                     conf=r[6], alerta=r[7]))
    parts = {}
    for row in conn.execute("""SELECT item_numero, cnpj, nome, uf, porte, valor_ofertado, valor_final, posicao, situacao,
                               motivo, marca, modelo, fonte FROM participantes WHERE compra_id=%s
                               ORDER BY item_numero, posicao NULLS LAST, valor_final NULLS LAST, valor_ofertado""", (cid,)).fetchall():
        parts.setdefault(row[0], []).append(dict(zip(["n", "cnpj", "nome", "uf", "porte", "ofertado", "final", "posicao",
                                                       "situacao", "motivo", "marca", "modelo", "fonte"], row)))
    # vencedor pelo relatório da plataforma quando o PNCP ainda não publicou o resultado
    for n, ps in parts.items():
        if n not in res:
            v = next((p for p in ps if (p["situacao"] or "").lower() == "vencedor"), None)
            if v and v["final"] is not None:
                res[n] = [dict(fornecedor=v["nome"], cnpj=v["cnpj"], porte=v["porte"], valor=float(v["final"]), qtd=None,
                               data=None, situacao="relatório da plataforma")]
    grupo_de = {}
    for n, g in conn.execute("SELECT numero, grupo FROM compra_itens WHERE compra_id=%s AND grupo IS NOT NULL", (cid,)).fetchall():
        grupo_de[n] = g
    linhas = []
    for n, desc, q, un, ve in itens:
        r = (res.get(n) or [None])[0]
        nosso = nossos.get(n)
        d = dict(numero=n, descricao=desc, qtd=float(q or 0), un=un, estimado=float(ve) if ve is not None else None,
                 vencedor=r, nosso=nosso, participantes=parts.get(n, []), grupo=grupo_de.get(n))
        if r and r["valor"] and d["estimado"]:
            d["desconto"] = 1 - r["valor"] / d["estimado"]
        if r and r["valor"] and nosso and nosso["conf"] != "baixa":
            final, margem = match.conta(nosso["custo"], r["valor"], cfg)
            d["nossa_margem"] = margem
            d["nosso_lucro"] = (r["valor"] - final) * d["qtd"]
            d["ganhariamos"] = nosso["pmin"] is not None and nosso["pmin"] <= r["valor"]
        linhas.append(d)
    com_res = [l for l in linhas if l["vencedor"]]
    nossos_l = [l for l in com_res if l["nosso"] and l["nosso"]["conf"] != "baixa"]
    venc = {}
    for l in com_res:
        v = l["vencedor"]
        k = v["cnpj"]
        x = venc.setdefault(k, dict(nome=v["fornecedor"], porte=v["porte"], itens=0, valor=0.0))
        x["itens"] += 1
        x["valor"] += (v["valor"] or 0) * l["qtd"]
    descontos = [l["desconto"] for l in com_res if l.get("desconto") is not None]
    resumo = dict(
        n_itens=len(linhas), n_res=len(com_res), n_nossos=len(nossos_l),
        n_ganhariamos=sum(1 for l in nossos_l if l.get("ganhariamos")),
        lucro_ganhariamos=sum(l["nosso_lucro"] for l in nossos_l if l.get("ganhariamos")),
        desconto_medio=sum(descontos) / len(descontos) if descontos else None,
        vencedores=sorted(venc.values(), key=lambda x: -x["valor"]),
        participantes=len({p["cnpj"] or p["nome"] for ps in parts.values() for p in ps}),
        mm=mm)
    notas = conn.execute("""SELECT item_numero, quando, autor, texto, fonte, lote FROM disputa_notas WHERE compra_id=%s
                            ORDER BY item_numero NULLS FIRST, quando NULLS LAST, id""", (cid,)).fetchall()
    notas = [dict(zip(["item", "quando", "autor", "texto", "fonte", "lote"], n)) for n in notas]
    resumo["lotes"] = lotes(conn, cid, linhas, cfg)
    return linhas, resumo, notas


def _curto(desc):
    d = re.split(r"\s+(?:material|composi|aspecto|caracter|tipo|modelo|cor|capacidade|dimens|formato|finalidade|apresenta)\w*\b|[:,(]",
                 desc or "", maxsplit=1, flags=re.I)[0]
    return d.strip()[:28]


def _chave_lote(l):
    m = re.search(r"\d+", l or "")
    return (int(m.group()) if m else 0, l or "")


def lotes(conn, cid, linhas, cfg):
    """Disputa por grupo: quem levou cada grupo, por quanto, quem ficou de fora e se nós cobriríamos o grupo inteiro."""
    rows = conn.execute("""SELECT lote, itens, estimado, situacao, vencedor, vencedor_cnpj, melhor_lance, propostas
                           FROM disputa_lotes WHERE compra_id=%s""", (cid,)).fetchall()
    por_item = {l["numero"]: l for l in linhas}
    out = []
    for lote, its, est, sit, venc, vcnpj, ml, props in sorted(rows, key=lambda r: _chave_lote(r[0])):
        its = its or [n for n, l in por_item.items() if l.get("grupo") == lote]
        props = props or []
        validas = sorted([p for p in props if p.get("ofertado") is not None and p.get("ofertado") < 1e6],
                         key=lambda p: p["ofertado"])
        fora = [p for p in props if p.get("situacao") in ("inabilitado", "desclassificada")]
        ls = [por_item[n] for n in its if n in por_item]
        com_preco = [l for l in ls if l["nosso"] and l["nosso"]["conf"] != "baixa" and l["nosso"]["pmin"]]
        nosso_min = sum(l["nosso"]["pmin"] * l["qtd"] for l in com_preco)
        nosso_custo = sum(l["nosso"]["custo"] * l["qtd"] for l in com_preco)
        completo = bool(ls) and len(com_preco) == len(ls)
        d = dict(lote=lote, itens=its, n_itens=len(its), estimado=float(est) if est is not None else None, situacao=sit,
                 vencedor=venc, vencedor_cnpj=vcnpj, melhor_lance=float(ml) if ml is not None else None,
                 propostas=validas, fora=fora, n_props=len(props), n_com_preco=len(com_preco), completo=completo,
                 nosso_min=nosso_min if com_preco else None, nosso_custo=nosso_custo if com_preco else None,
                 nomes=", ".join(dict.fromkeys(_curto(l["descricao"]) for l in ls)))
        if d["melhor_lance"] and d["estimado"]:
            d["desconto"] = 1 - d["melhor_lance"] / d["estimado"]
        if completo and d["melhor_lance"]:
            d["ganhariamos"] = nosso_min <= d["melhor_lance"]
        segundo = next((p for p in validas if p.get("cnpj") != vcnpj and p.get("situacao") not in ("inabilitado", "desclassificada")), None)
        d["segundo"] = segundo
        out.append(d)
    return out
