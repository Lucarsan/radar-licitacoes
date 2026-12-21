"""Plano de ação: o passo a passo da empresa nas licitações, das certidões até os níveis de faturamento.

- Este repositório é público: o conteúdo do plano (fases, itens, metas) fica só no banco, na tabela plano_dados, e o
  original em plano/plano.json nos arquivos do projeto. Aqui fica a lógica. O banco guarda também o que foi marcado
  à mão (plano_itens) e os contratos ativos (contratos), de onde sai o faturamento mensal.
- Formato: {"niveis": [{meta, mistura: [dispensas, pregões], equipe}],
            "fases": [{id, titulo, sobre, nivel?, itens: [{id, texto, quem, auto, espera, link}]}]}
  auto = ["doc", regex do nome] | ["portal", começo do nome] | ["fase", "proposta" ou "homologada"] |
         ["contratos", n] | ["pregoes", n]
- Item com `auto` se marca sozinho pelo que já está no radar (cofre de documentos, portais, licitações acompanhadas,
  contratos) e volta a ficar aberto se uma certidão vencer. Os outros se marcam na página.
- Item com `espera` depende de terceiro: não entra como próximo passo.
"""
import math
import re

from . import db
from .normaliza import norm

MIGRACOES = [
    "CREATE TABLE IF NOT EXISTS plano_dados (id int PRIMARY KEY CHECK (id = 1), dados jsonb NOT NULL)",
    """CREATE TABLE IF NOT EXISTS plano_itens (
         item_id text PRIMARY KEY, feito boolean NOT NULL, feito_em date)""",
    """CREATE TABLE IF NOT EXISTS contratos (
         id serial PRIMARY KEY, cliente text NOT NULL, tipo text NOT NULL DEFAULT 'dispensa',
         valor_mensal numeric NOT NULL, inicio date NOT NULL, fim date, criado timestamptz NOT NULL DEFAULT now())""",
]

# Tamanho típico de um contrato: mediana homologada das licitações de sistemas do Ceará em 2026 (396 dispensas e
# 169 pregões, analises/sistemas_2026.csv), dividida por 12 porque o contrato comum é de um ano.
DISPENSA_ANO, PREGAO_ANO = 37200, 230580
DISPENSA_MES, PREGAO_MES = DISPENSA_ANO / 12, PREGAO_ANO / 12

TIPOS = [("dispensa", "Dispensa"), ("pregao", "Pregão"), ("privado", "Cliente privado")]
TIPO_NOME = dict(TIPOS)

# o que um item pode omitir no JSON
_ITEM = dict(quem="voce", auto=None, espera=None, link=None)
QUEM = {"voce": "Você", "claude": "Claude", "juntos": "Juntos"}


_GANHOU = ("homologada", "empenho", "entregue", "pago")
_ENVIOU = ("proposta", "sessao", "habilitacao", "perdida") + _GANHOU


def avaliar(auto, fatos):
    """(feito?, observação) de um item que se marca sozinho."""
    tipo, alvo = auto
    if tipo == "doc":
        achados = [d for d in fatos["docs"] if re.search(alvo, norm(d["nome"]))]
        for d in achados:
            tem = d["arquivo"] or d["validade"] or d["obs"]
            if (d["obs"] or "").strip().lower().startswith("falta") or not tem:
                continue
            if d["validade"] and d["validade"] < fatos["hoje"]:
                return False, f"venceu em {d['validade']:%d/%m/%Y}"
            return True, f"vale até {d['validade']:%d/%m/%Y}" if d["validade"] else ""
        return False, ""
    if tipo == "portal":
        return any(n.lower().startswith(alvo.lower()) and s == "pronto" for n, s in fatos["portais"]), ""
    if tipo == "fase":
        quer = _GANHOU if alvo == "homologada" else _ENVIOU
        return any(f in quer for f in fatos["fases"]), ""
    n = sum(1 for c in fatos["contratos"] if tipo == "contratos" or c["tipo"] == "pregao")
    return n >= alvo, f"{n} de {alvo}"


def ativos(contratos, hoje):
    return [c for c in contratos if c["inicio"] <= hoje and (c["fim"] is None or c["fim"] >= hoje)]


def montar(dados, fatos, marcados):
    """Tudo que a página mostra. dados: o plano (plano_dados). fatos: hoje, docs, portais, fases, contratos (só os ativos).
    marcados: {item_id: data em que foi feito}, só os marcados à mão."""
    fases = []
    for f in dados["fases"]:
        itens = []
        for i in f["itens"]:
            if i["auto"]:
                ok, obs = avaliar(i["auto"], fatos)
            else:
                ok, obs = i["id"] in marcados, ""
                if ok and marcados[i["id"]]:
                    obs = f"feito em {marcados[i['id']]:%d/%m/%Y}"
            itens.append(dict(i, ok=ok, obs=obs))
        fases.append(dict(f, itens=itens, feitos=sum(i["ok"] for i in itens), total=len(itens)))
    receita = float(sum(c["valor_mensal"] for c in fatos["contratos"]))
    niveis, piso = [], 0
    for k, n in enumerate(dados["niveis"], 1):
        niveis.append(dict(n, n=k, fase=f"nivel-{n['meta']}", ok=receita >= n["meta"],
                           pct=max(0, min(100, round((receita - piso) * 100 / (n["meta"] - piso))))))
        piso = n["meta"]
    prox = next((n for n in niveis if not n["ok"]), None)
    falta = None
    if prox:
        rs = prox["meta"] - receita
        falta = dict(valor=rs, dispensas=math.ceil(rs / DISPENSA_MES), pregoes=math.ceil(rs / PREGAO_MES))
    # o que trava o próximo nível: itens abertos da base e dos níveis até ele
    trava = []
    for f in fases:
        if prox is None or f.get("nivel", 0) <= prox["meta"]:
            abertos = [i for i in f["itens"] if not i["ok"]]
            if abertos:
                trava.append(dict(fase=f, abertos=abertos))
    abertos = [i for t in trava for i in t["abertos"]]
    passo = next((i for i in abertos if not i["espera"]), None)
    atual = trava[0]["fase"]["id"] if trava else None
    if passo:   # abre a fase do próximo passo, não a que só espera terceiro
        atual = next(t["fase"]["id"] for t in trava if passo in t["abertos"])
    return dict(fases=fases, niveis=niveis, receita=receita, prox=prox, falta=falta, trava=trava, passo=passo,
                atual=atual, esperando=[i for i in abertos if i["espera"]])


def contratos(conn):
    cols = ["id", "cliente", "tipo", "valor_mensal", "inicio", "fim"]
    return [dict(zip(cols, r)) for r in conn.execute(
        "SELECT id, cliente, tipo, valor_mensal, inicio, fim FROM contratos ORDER BY inicio, id").fetchall()]


def dados(conn):
    r = conn.execute("SELECT dados FROM plano_dados WHERE id = 1").fetchone()
    d = r[0] if r else {"fases": [], "niveis": []}
    for f in d["fases"]:
        f["itens"] = [dict(_ITEM, **i) for i in f["itens"]]
    return d


def ler(conn):
    hoje = db.agora().date()
    todos = contratos(conn)
    fatos = dict(
        hoje=hoje, contratos=ativos(todos, hoje),
        docs=[dict(nome=n, obs=o, validade=v, arquivo=a) for n, o, v, a in conn.execute(
            "SELECT nome, obs, validade, arquivo IS NOT NULL FROM documentos ORDER BY ordem, id").fetchall()],
        portais=conn.execute("SELECT nome, situacao FROM portais").fetchall(),
        fases=[r[0] for r in conn.execute("SELECT DISTINCT fase FROM acompanhamento").fetchall()])
    marcados = dict(conn.execute("SELECT item_id, feito_em FROM plano_itens WHERE feito").fetchall())
    return dict(montar(dados(conn), fatos, marcados), contratos=todos, ativos={c["id"] for c in fatos["contratos"]}, hoje=hoje)


def marcar(conn, item_id, feito):
    """Marca ou desmarca um item manual. Devolve False se o item não existe ou se marca sozinho."""
    item = next((i for f in dados(conn)["fases"] for i in f["itens"] if i["id"] == item_id), None)
    if not item or item["auto"]:
        return False
    conn.execute("""INSERT INTO plano_itens(item_id, feito, feito_em) VALUES (%s,%s,%s)
                    ON CONFLICT (item_id) DO UPDATE SET feito=EXCLUDED.feito, feito_em=EXCLUDED.feito_em""",
                 (item_id, feito, db.agora().date() if feito else None))
    return True
