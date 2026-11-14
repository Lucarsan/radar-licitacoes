"""Junta itens, preços e tipo de disputa e diz se a licitação é uma oportunidade de verdade.

- Venda por item: cada item é disputado sozinho. Conta só os itens que dão a margem mínima.
- Por grupo/lote: quem entra num grupo precisa cotar todos os itens dele. A conta é do grupo inteiro:
  itens com prejuízo entram, itens sem preço deixam o grupo "a cotar".
- Global: a licitação inteira é um grupo só.
"""
from collections import OrderedDict

ITEM_COLS = ["c", "numero", "nome", "cat", "qtd", "un", "pv", "alvo", "fonte", "ref_n", "custo", "cfinal", "margem",
             "pmin", "lucro", "conf", "alerta", "forn", "produto", "cotacao_id"]
ITEM_SQL = """
    SELECT m.compra_id, ci.numero, ic.nome, ic.id, ci.quantidade, ci.unidade, m.preco_venda, m.preco_alvo, m.ref_fonte, m.ref_n,
           m.custo_unit, m.custo_final, m.margem_ref, m.preco_minimo, m.lucro_ref, m.confianca, m.alerta,
           co.fornecedor_nome, co.produto_cotado, m.cotacao_id
    FROM matches m JOIN compra_itens ci ON ci.compra_id=m.compra_id AND ci.numero=m.item_numero
    JOIN itens_catalogo ic ON ic.id=m.catalogo_id LEFT JOIN cotacoes co ON co.id=m.cotacao_id"""

COBERTURA_OK = 0.9    # grupo com preço para 90% do valor: dá para decidir
COBERTURA_MIN = 0.5   # entre 50% e 90%: "a cotar"; abaixo disso não vira alerta

STATUS = {
    "viavel": ("Dá para entrar", "b-ok"),
    "cotar": ("Dá margem, mas falta cotar itens", "b-warn"),
    "poucos": ("Faltam preços para a maior parte do grupo", "b-bad"),
    "inviavel": ("Não compensa", "b-bad"),
    "sem_preco": ("Sem preço", ""),
}


def _f(v):
    return float(v) if v is not None else None


def _usavel(m):
    return m is not None and m.get("conf") != "baixa" and m.get("lucro") is not None


def _resumo_grupo(nome, itens, mm):
    com = [i for i in itens if _usavel(i["m"])]
    valor = sum(_f(i["vt"]) or 0 for i in itens)
    valor_preco = sum(_f(i["vt"]) or 0 for i in com)
    receita = sum((_f(i["m"]["alvo"]) or 0) * (_f(i["qtd"]) or 0) for i in com)
    custo = sum((_f(i["m"]["cfinal"]) or 0) * (_f(i["qtd"]) or 0) for i in com)
    lucro = sum(_f(i["m"]["lucro"]) or 0 for i in com)
    margem = lucro / receita if receita else None
    cob = valor_preco / valor if valor else (1.0 if len(com) == len(itens) else 0.0)
    if not com:
        st = "sem_preco"
    elif margem is None or margem < mm:
        st = "inviavel"
    elif cob >= COBERTURA_OK:
        st = "viavel"
    elif cob >= COBERTURA_MIN:
        st = "cotar"
    else:
        st = "poucos"
    return dict(nome=nome, itens=itens, n=len(itens), n_preco=len(com), valor=valor, valor_preco=valor_preco,
                cobertura=cob, receita=receita, custo=custo, lucro=lucro, margem=margem, status=st,
                status_txt=STATUS[st][0], status_cls=STATUS[st][1],
                faltam=[i for i in itens if not _usavel(i["m"])],
                valor_faltam=sum(_f(i["vt"]) or 0 for i in itens if not _usavel(i["m"])),
                negativos=[i for i in com if (_f(i["m"]["lucro"]) or 0) < 0],
                bons=[i for i in com if (_f(i["m"]["margem"]) or -1) >= mm],
                tem_match=any(i["m"] for i in itens))


def _rotulo(a):
    modo, comp = a["modo"], a["composicao"]
    if modo == "item":
        return ("Venda por item", "b-ok", "Cada item é disputado sozinho: você pode entrar só nos itens que quiser.")
    if modo == "global":
        return ("Preço global", "b-bad", f"Ganha quem der o menor preço para tudo: precisa cotar os {a['n_itens']} itens.")
    if modo == "grupo" and comp:
        return ("Disputa por grupo", "b-warn",
                "Cada grupo é disputado inteiro: para entrar num grupo, precisa cotar e entregar todos os itens dele.")
    if modo == "grupo":
        return ("Disputa por lote", "b-warn",
                "É por lote, mas não achei a tabela dos lotes nos arquivos do PNCP. Anexe o TR ou o edital aqui embaixo "
                "(eu leio os lotes dele) ou informe os lotes à mão. Até lá, o lucro mostrado é só dos itens que você tem preço, e pode não se sustentar no lote.")
    if a["n_itens"] == 1 and not a.get("manual"):
        sub = a.get("n_sub") or 0
        extra = (f" No edital, esse item reúne {sub} produtos (lista abaixo): o lance é um preço só e precisa cotar todos."
                 if sub else "")
        return ("Item único", "b-warn", "A licitação tem um item só: não há divisão em itens ou lotes." + extra)
    if not a["lido"]:
        return ("Lendo o edital", "", "Ainda não li se a disputa é por item ou por lote.")
    motivo = (a.get("fonte") or "").strip()
    if motivo.startswith("não lido: "):
        motivo = "Não consegui ler o edital: " + motivo[len("não lido: "):] + "."
    elif motivo:
        motivo = motivo[0].upper() + motivo[1:] + "."
    else:
        motivo = "Não achei no edital se é por item ou por lote."
    return ("Tipo de disputa não identificado", "",
            f"{motivo} Confira no edital antes de contar com o lucro abaixo; dá para informar o tipo nesta página.")


def analisar(conn, cfg, ids):
    """{compra_id: análise} para as licitações indicadas."""
    ids = list(ids)
    if not ids:
        return {}
    mm = cfg["margem_min_pct"] / 100
    info = {r[0]: dict(modo=r[1], fonte=r[2], trecho=r[3], lido=r[4], manual=r[5], grupos_manual=r[6])
            for r in conn.execute("""SELECT id, julgamento, julgamento_fonte, julgamento_trecho, julgamento_ok,
                                     julgamento_manual, grupos_manual FROM compras WHERE id = ANY(%s)""", (ids,)).fetchall()}
    melhores = {}
    for r in conn.execute(ITEM_SQL + " WHERE m.compra_id = ANY(%s) ORDER BY m.lucro_ref DESC NULLS LAST", (ids,)).fetchall():
        d = dict(zip(ITEM_COLS, r))
        melhores.setdefault((d["c"], d["numero"]), d)
    n_sub = dict(conn.execute("SELECT compra_id, count(*) FROM compra_subitens WHERE compra_id = ANY(%s) GROUP BY 1",
                              (ids,)).fetchall())
    itens = {}
    for cid, n, desc, qtd, un, vu, vt, grupo, benef in conn.execute(
            """SELECT compra_id, numero, descricao, quantidade, unidade, valor_unit_est, valor_total, grupo, beneficio
               FROM compra_itens WHERE compra_id = ANY(%s) ORDER BY compra_id, numero""", (ids,)).fetchall():
        itens.setdefault(cid, []).append(dict(numero=n, descricao=desc, qtd=qtd, un=un, vu=vu, vt=vt, grupo=grupo,
                                              benef=benef, m=melhores.get((cid, n))))
    out = {}
    for cid in ids:
        a = dict(info.get(cid) or dict(modo=None, fonte=None, trecho=None, lido=False, manual=False, grupos_manual=None))
        its = itens.get(cid, [])
        a["n_itens"] = len(its)
        a["n_sub"] = n_sub.get(cid, 0)
        por_grupo = OrderedDict()
        for i in its:
            if i["grupo"]:
                por_grupo.setdefault(i["grupo"], []).append(i)
        a["composicao"] = bool(por_grupo) and a["modo"] in ("grupo", "global")
        grupos = [_resumo_grupo(nome, xs, mm) for nome, xs in por_grupo.items()] if a["composicao"] else []
        if "no PNCP cada lote aparece só" in (a.get("fonte") or ""):
            # o PNCP só tem o 1º item de cada lote: a conta do lote inteiro não dá para fazer com esses preços
            for g in grupos:
                if g["status"] in ("viavel", "cotar"):
                    g.update(status="poucos", status_txt="O lote no edital tem mais itens que os do PNCP: cote o lote inteiro",
                             status_cls="b-bad")
        soltos = [i for i in its if not (a["composicao"] and i["grupo"])]
        bons_soltos = [i for i in soltos if _usavel(i["m"]) and (_f(i["m"]["margem"]) or -1) >= mm]
        valem = [g for g in grupos if g["status"] in ("viavel", "cotar")]
        a.update(grupos=grupos, grupos_com_match=[g for g in grupos if g["tem_match"]], soltos=soltos,
                 bons_soltos=bons_soltos, grupos_valem=valem)
        a["lucro"] = sum(g["lucro"] for g in valem) + sum(_f(i["m"]["lucro"]) or 0 for i in bons_soltos)
        a["custo"] = sum(g["custo"] for g in valem) + sum((_f(i["m"]["cfinal"]) or 0) * (_f(i["qtd"]) or 0) for i in bons_soltos)
        a["n"] = len(valem) + len(bons_soltos)
        a["oportunidade"] = a["n"] > 0
        # confirmada = sabemos como é a disputa e a conta já está na forma certa (item a item, ou grupo inteiro)
        a["confirmada"] = a["modo"] == "item" or a["composicao"] or (a["n_itens"] == 1 and not a["manual"])
        a["rotulo"], a["classe"], a["explicacao"] = _rotulo(a)
        out[cid] = a
    return out


def resumo_texto(a):
    """Uma linha para listas: 'Grupo 2 e Grupo 4 dão margem' / '3 itens dão margem'."""
    partes = []
    if a["grupos_valem"]:
        nomes = [g["nome"].split(":")[0] for g in a["grupos_valem"]]
        partes.append((", ".join(nomes[:-1]) + " e " + nomes[-1] if len(nomes) > 1 else nomes[0])
                      + (" dão margem" if len(nomes) > 1 else " dá margem"))
    if a["bons_soltos"]:
        k = len(a["bons_soltos"])
        partes.append(f"{k} item{'s' if k > 1 else ''} {'dão' if k > 1 else 'dá'} margem")
    return "; ".join(partes)
