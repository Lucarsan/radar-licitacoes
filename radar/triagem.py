"""Seções de Selecionadas (pedido do Lucas em 02/01/2027): "100% prontas pra participar", "Pendências" e "Descartar".

Quem lê o edital inteiro e grava a análise é a rotina do Claude, direto no banco. A seção não é gravada: sai da análise. Só fica
100% pronta a que não tem nenhuma pendência aberta, contando as que o radar descobre sozinho (certidão que vence antes da
disputa, publicação que o órgão mudou depois da análise). "Descartar" é recomendação: quem descarta é o Lucas.
"""
from psycopg.types.json import Jsonb

from . import db
from .normaliza import norm

MIGRACOES = [
    # pendencias: [{"texto", "tipo", "doc"?, "ate"?, "feita"?}]. doc = pedaço do nome no cofre de documentos: a pendência fecha
    # sozinha quando o arquivo entra lá, válido até "ate" (AAAA-MM-DD; sem ele, até o dia da disputa)
    """CREATE TABLE IF NOT EXISTS triagem (
         compra_id text PRIMARY KEY REFERENCES compras(id) ON DELETE CASCADE,
         descartar boolean NOT NULL DEFAULT false, resumo text NOT NULL DEFAULT '',
         pendencias jsonb NOT NULL DEFAULT '[]'::jsonb, conferido_em timestamptz NOT NULL DEFAULT now())""",
]
SECOES = [("analisar", "Falta analisar"), ("prontas", "100% prontas pra participar"), ("pendencias", "Pendências"), ("descartar", "Descartar")]
NOMES = dict(SECOES)
TIPOS = {"papel": "Papel", "cadastro": "Cadastro", "sistema": "Sistema", "edital": "Edital", "dinheiro": "Dinheiro", "parceiro": "Parceiro"}
SEM_ANALISE = dict(secao="analisar", resumo="", abertas=[], feitas=[], linha="O Claude ainda vai ler o edital inteiro.")


def _no_cofre(docs, pedaco, ate):
    """O cofre tem esse documento, com arquivo e válido até o dia? docs = [(nome, categoria, validade, tem arquivo)]"""
    return any(norm(pedaco) in norm(nome) and arquivo and (not val or not ate or val.isoformat() >= ate) for nome, _, val, arquivo in docs)


def montar(linha, docs, encerramento, atualizado):
    """dict(secao, resumo, abertas, feitas, linha) de uma licitação. linha = (descartar, resumo, pendencias, conferido_em) ou None."""
    if not linha:
        return dict(SEM_ANALISE)
    descartar, resumo, pendencias, conferido = linha
    dia = encerramento.date().isoformat() if encerramento else None
    abertas, feitas = [], []
    for p in pendencias or []:
        doc = p.get("doc")
        ok = _no_cofre(docs, doc, p.get("ate") or dia) if doc else bool(p.get("feita"))
        (feitas if ok else abertas).append(dict(texto=p["texto"], tipo=TIPOS.get(p.get("tipo"), ""), marca=not doc, cofre=bool(doc)))
    # certidão de regularidade toda licitação pede (Lei 14.133, art. 68)
    for nome, categoria, val, _ in docs:
        if "REGULARIDADE" in norm(categoria) and val and dia and val.isoformat() < dia:
            abertas.append(dict(texto=f"Renovar {nome[:1].lower() + nome[1:]} (vence em {val:%d/%m})", tipo="Papel", marca=False, cofre=True))
    if atualizado and conferido and atualizado > conferido.astimezone(db.TZ).replace(tzinfo=None):
        abertas.insert(0, dict(texto="Reler o edital, porque o órgão mexeu na publicação depois da análise", tipo="Edital", marca=False, cofre=False))
    secao = "descartar" if descartar else "pendencias" if abertas else "prontas"
    if secao == "pendencias":
        frase = f"Falta{'m' if len(abertas) > 1 else ''} {len(abertas)}: " + "; ".join(p["texto"].split(": ")[0] for p in abertas)   # o detalhe depois dos dois-pontos fica no quadro
    else:
        frase = resumo or ("Nada pendente." if secao == "prontas" else "")
    return dict(secao=secao, resumo=resumo, abertas=abertas, feitas=feitas, linha=frase)


def ler(conn, ids):
    """{id: montar(...)} de cada licitação pedida."""
    docs = conn.execute("SELECT nome, categoria, validade, arquivo IS NOT NULL FROM documentos").fetchall()
    return {r[0]: montar(r[3:] if r[3] is not None else None, docs, r[1], r[2]) for r in conn.execute("""
        SELECT c.id, c.encerramento, c.atualizado_pncp, t.descartar, t.resumo, t.pendencias, t.conferido_em
        FROM compras c LEFT JOIN triagem t ON t.compra_id = c.id WHERE c.id = ANY(%s)""", (list(ids),)).fetchall()}


def marcar(conn, cid, texto, feita):
    """Marca ou desmarca uma pendência como resolvida. Trava a linha para dois cliques seguidos não se apagarem."""
    r = conn.execute("SELECT pendencias FROM triagem WHERE compra_id = %s FOR UPDATE", (cid,)).fetchone()
    alvo = next((p for p in (r[0] if r else []) if p["texto"] == texto and not p.get("doc")), None)
    if alvo is None:
        return False
    alvo["feita"] = feita
    conn.execute("UPDATE triagem SET pendencias = %s WHERE compra_id = %s", (Jsonb(r[0]), cid))
    return True
