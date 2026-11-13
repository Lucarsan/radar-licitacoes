"""Casa itens das licitações com o catálogo e calcula custos e margens.

A conta (por unidade do edital):
  custo de compra   c  = preço do fornecedor convertido para a embalagem do edital
  custo entregue       = c × (1 + frete%)                       frete é % sobre a compra
  preço-alvo        p  = preço que costuma vencer (limitado ao valor do órgão);
                         sem histórico: valor do órgão − desconto típico de disputa
  impostos e taxas     = p × (imposto% + taxas%)                 incidem sobre a venda
  custo final          = custo entregue + impostos e taxas
  margem no preço vencedor = (p − custo final) ÷ p
  lance mínimo         = custo entregue ÷ (1 − imposto% − taxas% − margem mínima%)
"""
import re

from .normaliza import norm, tem, embalagem, cabeca
from .tabelas import estoques

_UNIDADE_SIMPLES = re.compile(r"^(UN|UND|UNID|UNIDADE|PECA|PC|AVULSO)\b")
_PACOTE = re.compile(r"^(PACOTE|PCT|PC?T\.?|CAIXA|CX|FARDO|FD|KIT|POTE|BLOCO|RESMA|ROLO|GALAO|DUZIA)\b")


MEDIDAS = ("ML", "G", "M")
POR_PECA = "edital vende por peça; custo dividido pelo pacote do catálogo"


def grupo_modalidade(mod_id):
    return "dispensa" if mod_id == 8 else "pregao"


def carregar_catalogo(conn):
    itens = {}
    for r in conn.execute("""SELECT id, nome, termos, excluir, base_qtd, base_un, pack_exato, ref_preco
                             FROM itens_catalogo WHERE ativo""").fetchall():
        itens[r[0]] = dict(id=r[0], nome=r[1], termos=r[2] or [], excluir=r[3] or [], base_qtd=float(r[4] or 1),
                           base_un=r[5] or "UN", pack_exato=r[6], ref_seed=float(r[7]) if r[7] is not None else None,
                           refs={}, cot=[])
    for cat, grupo, med, n, fonte in conn.execute("SELECT catalogo_id, grupo, mediana, n, fonte FROM refs").fetchall():
        if cat in itens and med is not None:
            itens[cat]["refs"][grupo] = dict(preco=float(med), n=n, fonte=fonte)
    est = estoques(conn)
    for r in conn.execute("""SELECT id, item_id, custo_unit, atende, fornecedor_nome, obs FROM cotacoes
                             WHERE ativo AND item_id IS NOT NULL AND custo_unit IS NOT NULL AND coalesce(atende,'sim') <> 'nao'""").fetchall():
        if r[1] in itens:
            e, mult = est.get(r[0], (None, None))
            itens[r[1]]["cot"].append(dict(id=r[0], custo=float(r[2]), atende=r[3] or "sim", forn=r[4], obs=r[5],
                                           estoque=e / mult if e is not None and mult else None))
    return itens


MIN_AMOSTRA_GRUPO = 15


def referencia(it, grupo):
    """Preço vencedor (na unidade do catálogo) para o tipo de licitação, com a fonte."""
    r = it["refs"].get(grupo)
    todos = it["refs"].get("todos")
    # amostra pequena do tipo (ex.: 9 pregões) é instável e costuma misturar produtos diferentes:
    # nesse caso vale a mediana de todas as licitações, que tem mais resultados
    if not r or (r.get("n") or 0) < MIN_AMOSTRA_GRUPO and todos and (todos.get("n") or 0) > (r.get("n") or 0):
        r = todos or r
    if r:
        return r["preco"], r["n"], r["fonte"]
    if it["ref_seed"]:
        return it["ref_seed"], None, "análise de dispensas do CE (jan–out/2026)"
    return None, None, None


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


def fator_embalagem(desc, unidade, it):
    """(fator, confiança, alertas): quantas unidades do catálogo cabem em 1 unidade do edital.
    fator None = embalagem incompatível (não casa)."""
    t = norm(f"{desc} {unidade or ''}")
    un = norm(unidade or "")
    pack = embalagem(t, it["base_un"])
    alertas = []
    if pack is None and it["base_un"] == "FOLHA" and it["base_qtd"] == 1 and (_UNIDADE_SIMPLES.match(un) or un.startswith("FOLHA")):
        pack = 1.0   # cartolina, papel cartão: vendidos por folha
    if pack is None and it["base_un"] == "UN" and _UNIDADE_SIMPLES.match(un):
        if it["base_qtd"] == 1:
            pack = 1.0
        else:  # catálogo em pacote (ex.: pano de chão c/3) e o edital vende a unidade: o preço é por peça
            return 1 / it["base_qtd"], "media", [POR_PECA + f" (catálogo em pacote de {it['base_qtd']:g})"]
    if pack is None and it["base_un"] == "ML" and re.search(r"(^|\s)(L|LT|LITRO|LITROS)$", un) and "GALAO" not in un:
        pack = 1000.0    # o edital vende por litro
    if pack and it["pack_exato"] and abs(pack - it["base_qtd"]) > 1e-6:
        return None, None, []
    if pack:
        fator = pack / it["base_qtd"]
        # líquidos, pesos e metragens: preço não é proporcional ao tamanho (o litro do galão sai bem mais barato que o
        # do frasco). Fora da faixa de 0,5× a 2× do catálogo, a conversão engana: não casa.
        if it["base_un"] in MEDIDAS and not (0.5 <= fator <= 2):
            return None, None, []
        if fator > 600 or fator < 1 / 600:
            return 1.0, "baixa", ["embalagem do edital estranha; conferir"]
        if abs(fator - 1) < 1e-6:
            return 1.0, "alta", []
        return fator, "media", [f"custo convertido ×{fator:g} pela embalagem do edital"]
    if it["base_un"] == "M" or (it["base_un"] == "FOLHA" and it["base_qtd"] > 1):
        # rolo sem metragem / pacote sem número de folhas: comparar com o pacote do catálogo daria preço errado
        return None, None, []
    if it["base_qtd"] != 1 or it["base_un"] != "UN":
        alertas.append("embalagem não identificada no texto; conferir no termo de referência")
    if _PACOTE.match(norm(unidade or "")) and it["base_qtd"] == 1:
        return 1.0, "baixa", ["o edital vende por pacote/caixa sem dizer quantas unidades vêm; conferir no termo de referência"]
    return 1.0, "media", alertas


def conta(custo, preco, cfg):
    """Custo final unitário e margem vendendo a 'preco'."""
    f = cfg["frete_pct"] / 100
    t = (cfg["imposto_pct"] + cfg.get("taxas_pct", 0)) / 100
    entregue = custo * (1 + f)
    final = entregue + t * preco
    return final, (preco - final) / preco if preco else None


def lance_minimo(custo, cfg):
    f = cfg["frete_pct"] / 100
    t = (cfg["imposto_pct"] + cfg.get("taxas_pct", 0)) / 100
    m = cfg["margem_min_pct"] / 100
    return custo * (1 + f) / (1 - t - m) if 1 - t - m > 0 else None


def avaliar(desc, unidade, valor_unit, qtd, it, cfg, grupo="dispensa"):
    """Melhor cotação, custos e margens para um item da licitação. Retorna dict ou None."""
    if not it["cot"]:
        return None
    fator, conf, alertas = fator_embalagem(desc, unidade, it)
    if fator is None:
        return None
    q = float(qtd or 0)
    precisa = q * fator  # em unidades do catálogo

    def falta_estoque(c):
        return c.get("estoque") is not None and c["estoque"] < precisa

    # cotação mais barata entre as que têm estoque para a quantidade (estoque desconhecido conta como tendo)
    # prefere a cotação que atende o edital; a parcial (produto parecido) só entra se não houver outra
    melhor = min(it["cot"], key=lambda c: (falta_estoque(c), c["atende"] != "sim", c["custo"]))
    custo = melhor["custo"] * fator
    pv0 = float(valor_unit) if valor_unit else None
    if alertas and alertas[0].startswith(POR_PECA) and pv0:
        # "unidade" às vezes é o pacote: fica com a leitura cujo custo está mais perto do valor do órgão
        import math
        if abs(math.log(pv0 / melhor["custo"])) < abs(math.log(pv0 / custo)):
            fator, custo = 1.0, melhor["custo"]
            alertas[0] = "edital diz unidade, mas o valor do órgão é de pacote; conferir no termo de referência"
    if falta_estoque(melhor):
        alertas.append(f"estoque de {melhor['forn']} cobre só {melhor['estoque']:.0f} de {precisa:.0f} (na embalagem do catálogo); "
                       f"nenhum fornecedor cotado tem o suficiente")
    if melhor["atende"] == "parcial":
        conf = {"alta": "media", "media": "baixa"}.get(conf, conf)
        alertas.append("cotação atende parcialmente" + (f": {melhor['obs']}" if melhor.get("obs") else ""))
    pv = float(valor_unit) if valor_unit else None
    if pv and (pv < custo * 0.35 or pv > custo * 8):
        conf = "baixa"
        alertas.append("preço do órgão muito diferente do custo; pode não ser o mesmo produto")

    ref, ref_n, fonte = referencia(it, grupo)
    geral = it["refs"].get("todos")
    if ref and not pv and geral and geral["preco"] < ref:
        # sem valor do órgão (orçamento sigiloso) não há teto: fica com a referência mais conservadora
        ref, ref_n, fonte = geral["preco"], geral["n"], geral["fonte"]
    pref = ref * fator if ref else None
    if pref:
        alvo = min(pref, pv) if pv else pref
        ref_fonte = "vencedor" if not pv or pref <= pv else "teto do órgão"
    elif pv:
        alvo = pv * (1 - cfg.get("desconto_sem_historico_pct", 20) / 100)
        ref_fonte = "estimado"
        alertas.append(f"sem histórico de preço vencedor; usando o valor do órgão −{cfg.get('desconto_sem_historico_pct', 20):g}%")
    else:
        alvo, ref_fonte = None, None

    final_alvo, margem_alvo = conta(custo, alvo, cfg) if alvo else (None, None)
    final_teto, margem_teto = conta(custo, pv, cfg) if pv else (None, None)
    return dict(cotacao_id=melhor["id"], custo=custo, pv=pv, fator=fator, conf=conf, alerta="; ".join(alertas) or None,
                pref=pref, alvo=alvo, ref_fonte=ref_fonte, ref_n=ref_n,
                custo_final=final_alvo, margem_ref=margem_alvo,
                lucro_ref=(alvo - final_alvo) * q if alvo else None,
                margem=margem_teto, lucro=(pv - final_teto) * q if pv else None,
                preco_min=lance_minimo(custo, cfg))


def recalcular(conn, cfg, compra_ids=None):
    """Refaz os casamentos das licitações abertas (ou só das indicadas). Retorna nº de matches."""
    itens = carregar_catalogo(conn)
    base = """SELECT ci.compra_id, ci.numero, ci.descricao, ci.unidade, ci.valor_unit_est, ci.quantidade, c.modalidade_id
              FROM compra_itens ci JOIN compras c ON c.id = ci.compra_id"""
    if compra_ids is None:
        rows = conn.execute(base + """ WHERE c.encerramento IS NULL
                               OR c.encerramento >= (now() AT TIME ZONE 'America/Fortaleza') - interval '1 day'""").fetchall()
        conn.execute("""DELETE FROM matches m USING compras c WHERE c.id = m.compra_id
                        AND (c.encerramento IS NULL OR c.encerramento >= (now() AT TIME ZONE 'America/Fortaleza') - interval '1 day')""")
    else:
        rows = conn.execute(base + " WHERE ci.compra_id = ANY(%s)", (list(compra_ids),)).fetchall()
        conn.execute("DELETE FROM matches WHERE compra_id = ANY(%s)", (list(compra_ids),))
    novos = []
    for cid, num, desc, un, vu, qtd, mod in rows:
        t = norm(f"{desc} {un or ''}")
        for it in casar(t, itens, cabeca(norm(desc or ""))):
            a = avaliar(desc, un, vu, qtd, it, cfg, grupo_modalidade(mod))
            if a:
                novos.append((cid, num, it["id"], a["cotacao_id"], a["custo"], a["pv"], a["margem"], a["preco_min"],
                              a["lucro"], a["conf"], a["alerta"], a["pref"], a["margem_ref"], a["fator"],
                              a["alvo"], a["custo_final"], a["lucro_ref"], a["ref_fonte"], a["ref_n"]))
    if novos:
        with conn.cursor() as cur:
            cur.executemany("""INSERT INTO matches(compra_id,item_numero,catalogo_id,cotacao_id,custo_unit,preco_venda,margem,
                               preco_minimo,lucro_total,confianca,alerta,preco_ref,margem_ref,fator,
                               preco_alvo,custo_final,lucro_ref,ref_fonte,ref_n)
                               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""", novos)
    return len(novos)
