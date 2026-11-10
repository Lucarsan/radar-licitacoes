"""Casa itens das licitações com o catálogo e calcula margens."""
import re

from .normaliza import norm, tem, embalagem, cabeca

_UNIDADE_SIMPLES = re.compile(r"^(UN|UND|UNID|UNIDADE|PECA|PC|AVULSO)\b")


def carregar_catalogo(conn):
    itens = {}
    for r in conn.execute("""SELECT id, nome, termos, excluir, base_qtd, base_un, pack_exato, ref_preco
                             FROM itens_catalogo WHERE ativo""").fetchall():
        itens[r[0]] = dict(id=r[0], nome=r[1], termos=r[2] or [], excluir=r[3] or [], base_qtd=float(r[4] or 1),
                           base_un=r[5] or "UN", pack_exato=r[6], ref_preco=float(r[7]) if r[7] is not None else None, cot=[])
    for r in conn.execute("""SELECT id, item_id, custo_unit, atende, fornecedor_nome, obs FROM cotacoes
                             WHERE ativo AND item_id IS NOT NULL AND custo_unit IS NOT NULL AND coalesce(atende,'sim') <> 'nao'""").fetchall():
        if r[1] in itens:
            itens[r[1]]["cot"].append(dict(id=r[0], custo=float(r[2]), atende=r[3] or "sim", forn=r[4], obs=r[5]))
    return itens


def casar(texto_norm, itens, cab=None):
    """Itens do catálogo que casam com o texto (só os de maior pontuação).
    cab: começo da descrição; o nome do produto precisa aparecer ali (evita casar 'cadeira escolar ... lápis de cor')."""
    achados = []
    for it in itens.values():
        if any(tem(texto_norm, x) for x in it["excluir"]):
            continue
        melhor = 0
        for grupo in it["termos"]:
            if grupo and all(tem(texto_norm, w) for w in grupo) and (cab is None or any(tem(cab, w) for w in grupo)):
                melhor = max(melhor, sum(len(w) for w in grupo))
        if melhor:
            achados.append((melhor, it))
    if not achados:
        return []
    top = max(a[0] for a in achados)
    return [it for s, it in achados if s == top]


def avaliar(desc, unidade, valor_unit, qtd, it, cfg):
    """Melhor cotação e margens para um item da licitação. Retorna dict ou None."""
    if not it["cot"]:
        return None
    t = norm(f"{desc} {unidade or ''}")
    pack = embalagem(t, it["base_un"])
    if pack is None and it["base_un"] == "UN" and it["base_qtd"] == 1 and _UNIDADE_SIMPLES.match(norm(unidade or "")):
        pack = 1.0
    alertas = []
    if pack and it["pack_exato"] and abs(pack - it["base_qtd"]) > 1e-6:
        return None
    if pack:
        fator = pack / it["base_qtd"]
        if fator > 60 or fator < 1 / 60:
            fator, conf = 1.0, "baixa"
            alertas.append("embalagem do edital estranha; conferir")
        elif abs(fator - 1) < 1e-6:
            conf = "alta"
        else:
            conf = "media"
            alertas.append(f"custo convertido ×{fator:g} pela embalagem do edital")
    else:
        fator, conf = 1.0, "media"
        if it["base_qtd"] != 1 or it["base_un"] != "UN":
            alertas.append("embalagem não identificada no texto; conferir no termo de referência")

    melhor = min(it["cot"], key=lambda c: (c["custo"], c["atende"] != "sim"))
    custo = melhor["custo"] * fator
    if melhor["atende"] == "parcial":
        conf = {"alta": "media", "media": "baixa"}.get(conf, conf)
        alertas.append("cotação atende parcialmente" + (f": {melhor['obs']}" if melhor.get("obs") else ""))

    imp = cfg["imposto_pct"] / 100
    fre = cfg["frete_pct"] / 100
    mmin = cfg["margem_min_pct"] / 100
    liquido = 1 - imp - fre
    pv = float(valor_unit) if valor_unit else None
    margem = lucro = None
    if pv:
        margem = (pv * liquido - custo) / pv
        lucro = (pv * liquido - custo) * float(qtd or 0)
        if pv < custo * 0.35 or pv > custo * 8:
            conf = "baixa"
            alertas.append("preço do órgão muito diferente do custo; pode não ser o mesmo produto")
    preco_min = custo / (liquido - mmin) if liquido - mmin > 0 else None
    pref = mref = None
    if it["ref_preco"]:
        pref = it["ref_preco"] * fator
        mref = (pref * liquido - custo) / pref
    return dict(cotacao_id=melhor["id"], custo=custo, pv=pv, margem=margem, preco_min=preco_min, lucro=lucro,
                pref=pref, mref=mref, fator=fator, conf=conf, alerta="; ".join(alertas) or None)


def recalcular(conn, cfg, compra_ids=None):
    """Refaz os casamentos das licitações abertas (ou só das indicadas). Retorna nº de matches."""
    itens = carregar_catalogo(conn)
    if compra_ids is None:
        rows = conn.execute("""SELECT ci.compra_id, ci.numero, ci.descricao, ci.unidade, ci.valor_unit_est, ci.quantidade
                               FROM compra_itens ci JOIN compras c ON c.id = ci.compra_id
                               WHERE c.encerramento IS NULL OR c.encerramento >= (now() AT TIME ZONE 'America/Fortaleza') - interval '1 day'""").fetchall()
        conn.execute("""DELETE FROM matches m USING compras c WHERE c.id = m.compra_id
                        AND (c.encerramento IS NULL OR c.encerramento >= (now() AT TIME ZONE 'America/Fortaleza') - interval '1 day')""")
    else:
        rows = conn.execute("""SELECT compra_id, numero, descricao, unidade, valor_unit_est, quantidade
                               FROM compra_itens WHERE compra_id = ANY(%s)""", (list(compra_ids),)).fetchall()
        conn.execute("DELETE FROM matches WHERE compra_id = ANY(%s)", (list(compra_ids),))
    novos = []
    for cid, num, desc, un, vu, qtd in rows:
        t = norm(f"{desc} {un or ''}")
        for it in casar(t, itens, cabeca(norm(desc or ""))):
            a = avaliar(desc, un, vu, qtd, it, cfg)
            if a:
                novos.append((cid, num, it["id"], a["cotacao_id"], a["custo"], a["pv"], a["margem"], a["preco_min"],
                              a["lucro"], a["conf"], a["alerta"], a["pref"], a["mref"], a["fator"]))
    if novos:
        with conn.cursor() as cur:
            cur.executemany("""INSERT INTO matches(compra_id,item_numero,catalogo_id,cotacao_id,custo_unit,preco_venda,margem,
                               preco_minimo,lucro_total,confianca,alerta,preco_ref,margem_ref,fator)
                               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""", novos)
    return len(novos)
