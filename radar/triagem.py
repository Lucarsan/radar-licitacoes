"""Seções de Selecionadas (pedido do Lucas em 02/01/2027): "100% prontas pra participar", "Pendências" e "Descartar".

Quem lê o edital inteiro e grava a análise é a rotina do Claude, direto no banco. A seção não é gravada: sai da análise. Só fica
100% pronta a que não tem nenhuma pendência aberta, contando as que o radar descobre sozinho (certidão que vence antes da
disputa, publicação que o órgão mudou depois da análise). Papel com dia marcado para chegar ("dia") não conta como falta: aparece à
parte, e a licitação em que só falte isso é "Quase pronta". "Descartar" é recomendação: quem descarta é o Lucas.
"""
from datetime import date, datetime, timedelta, timezone

from psycopg.types.json import Jsonb

from . import db
from .normaliza import norm

MIGRACOES = [
    # pendencias: [{"texto", "tipo", "doc"?, "ate"?, "dia"?, "feita"?}]. doc = pedaço do nome no cofre de documentos: a pendência fecha
    # sozinha quando o arquivo entra lá, válido até "ate" (AAAA-MM-DD; sem ele, até o dia da disputa)
    # dia (AAAA-MM-DD) = quando o papel chega, se for até a disputa; passou o dia sem o arquivo entrar, volta a contar como falta
    """CREATE TABLE IF NOT EXISTS triagem (
         compra_id text PRIMARY KEY REFERENCES compras(id) ON DELETE CASCADE,
         descartar boolean NOT NULL DEFAULT false, resumo text NOT NULL DEFAULT '',
         pendencias jsonb NOT NULL DEFAULT '[]'::jsonb, conferido_em timestamptz NOT NULL DEFAULT now())""",
    # em que pé está a leitura e a construção. O Claude grava lendo/construindo; "pronta" não se grava: sai das pendências de
    # sistema todas feitas. visto_em = o Lucas já viu o aviso de pronta (volta a NULL quando começa outra construção)
    """CREATE TABLE IF NOT EXISTS construcao (
         compra_id text PRIMARY KEY REFERENCES compras(id) ON DELETE CASCADE,
         estado text NOT NULL CHECK (estado IN ('lendo', 'construindo', 'parada', 'feita')), nota text NOT NULL DEFAULT '',
         atualizado_em timestamptz NOT NULL DEFAULT now(), visto_em timestamptz)""",
]
LEITURA_MAX = timedelta(hours=3)   # lendo há mais tempo que isso = a leitura caiu: volta para a fila
SECOES = [("analisar", "Falta analisar"), ("prontas", "100% prontas pra participar"), ("pendencias", "Pendências"), ("descartar", "Descartar")]
NOMES = dict(SECOES)
TIPOS = {"papel": "Papel", "cadastro": "Cadastro", "sistema": "Sistema", "edital": "Edital", "dinheiro": "Dinheiro", "parceiro": "Parceiro"}
DIAS = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")
SEM_ANALISE = dict(secao="analisar", resumo="", abertas=[], esperando=[], chega="", feitas=[], linha="")


def _no_cofre(docs, pedaco, ate):
    """O cofre tem esse documento, com arquivo e válido até o dia? docs = [(nome, categoria, validade, tem arquivo)]"""
    return any(norm(pedaco) in norm(nome) and arquivo and (not val or not ate or val.isoformat() >= ate) for nome, _, val, arquivo in docs)


def _curto(p):
    """O texto até os dois-pontos: o detalhe fica no quadro."""
    return p["texto"].split(": ")[0]


def _chega(esperando):
    """ "Chega segunda, 04/01: certidão de falência e balanço registrado", um trecho por dia"""
    por = {}
    for p in esperando:
        t = _curto(p)
        por.setdefault(p["dia"], []).append(t[:1].lower() + t[1:])
    return ". ".join(f"Chega {DIAS[d.weekday()]}, {d:%d/%m}: " + " e ".join(filter(None, [", ".join(ts[:-1]), ts[-1]])) for d, ts in sorted(por.items()))


def montar(linha, docs, encerramento, atualizado, hoje=None):
    """dict(secao, resumo, abertas, esperando, chega, feitas, linha) de uma licitação. linha = (descartar, resumo, pendencias, conferido_em) ou None."""
    if not linha:
        return dict(SEM_ANALISE)
    descartar, resumo, pendencias, conferido = linha
    dia = encerramento.date().isoformat() if encerramento else None
    hoje = (hoje or db.agora().date()).isoformat()
    abertas, esperando, feitas = [], [], []
    for p in pendencias or []:
        doc = p.get("doc")
        ok = _no_cofre(docs, doc, p.get("ate") or dia) if doc else bool(p.get("feita"))
        item = dict(texto=p["texto"], tipo=TIPOS.get(p.get("tipo"), ""), marca=not doc, cofre=bool(doc))
        if ok:
            feitas.append(item)
        elif doc and p.get("dia") and hoje <= p["dia"] and (not dia or p["dia"] <= dia):
            esperando.append(dict(item, dia=date.fromisoformat(p["dia"])))
        else:
            abertas.append(item)
    # certidão de regularidade toda licitação pede (Lei 14.133, art. 68)
    for nome, categoria, val, _ in docs:
        if "REGULARIDADE" in norm(categoria) and val and dia and val.isoformat() < dia:
            abertas.append(dict(texto=f"Renovar {nome[:1].lower() + nome[1:]} (vence em {val:%d/%m})", tipo="Papel", marca=False, cofre=True))
    if atualizado and conferido and atualizado > conferido.astimezone(db.TZ).replace(tzinfo=None):
        abertas.insert(0, dict(texto="Reler o edital, porque o órgão mexeu na publicação depois da análise", tipo="Edital", marca=False, cofre=False, reler=True))
    secao = "descartar" if descartar else "pendencias" if abertas or esperando else "prontas"
    if secao == "pendencias":
        frase = f"Falta{'m' if len(abertas) > 1 else ''} {len(abertas)}: " + "; ".join(map(_curto, abertas)) if abertas else "Quase pronta"
    else:
        frase = resumo or ("Nada pendente." if secao == "prontas" else "")
    return dict(secao=secao, resumo=resumo, abertas=abertas, esperando=esperando, chega=_chega(esperando), feitas=feitas, linha=frase)


def obra(t, reg, agora):
    """(estado, frase) da leitura e da construção. t = montar(...); reg = (estado, nota, atualizado_em) ou None.

    Estados: fila, lendo, construindo, parada, falta, pronta, edital (não dá para saber ainda) e nada."""
    estado, nota, em = reg or (None, "", None)
    nota = f": {nota}" if nota else ""
    if estado == "lendo" and agora - em < LEITURA_MAX:
        return "lendo", "Lendo os documentos, item por item"
    if t["secao"] == "analisar":
        return "fila", "Na fila: o Claude começa a ler em até 1 hora, das 7h às 23h"
    if t["secao"] == "descartar":
        return "nada", ""
    if any(p.get("reler") for p in t["abertas"]):
        return "fila", "Na fila para reler: o órgão mexeu na publicação"
    abertas, feitas = ([p for p in t[k] if p["tipo"] == TIPOS["sistema"]] for k in ("abertas", "feitas"))
    if abertas:
        if estado == "construindo":
            return "construindo", "Construindo" + nota
        return ("parada", "Construção parada" + nota) if estado == "parada" else ("falta", "Construção ainda não começou")
    if feitas:
        return "pronta", "Construção pronta"
    if any(p["tipo"] == TIPOS["edital"] for p in t["abertas"]):
        return "edital", "Falta o edital completo para saber o que construir"
    return "nada", "Nada a construir"


def ler(conn, ids):
    """{id: montar(...)} de cada licitação pedida."""
    docs = conn.execute("SELECT nome, categoria, validade, arquivo IS NOT NULL FROM documentos").fetchall()
    agora, out = datetime.now(timezone.utc), {}
    for r in conn.execute("""
            SELECT c.id, c.encerramento, c.atualizado_pncp, t.descartar, t.resumo, t.pendencias, t.conferido_em,
                   o.estado, o.nota, o.atualizado_em, o.visto_em
            FROM compras c LEFT JOIN triagem t ON t.compra_id = c.id LEFT JOIN construcao o ON o.compra_id = c.id
            WHERE c.id = ANY(%s)""", (list(ids),)).fetchall():
        t = montar(r[3:7] if r[3] is not None else None, docs, r[1], r[2])
        t["obra"], t["obra_txt"] = obra(t, r[7:10] if r[7] else None, agora)
        t["avisar"] = t["obra"] == "pronta" and not r[10]
        out[r[0]] = t
    return out


def vista(conn, cid):
    """O Lucas viu o aviso de construção pronta."""
    conn.execute("""INSERT INTO construcao(compra_id, estado, visto_em) VALUES (%s, 'feita', now())
                    ON CONFLICT (compra_id) DO UPDATE SET visto_em = now()""", (cid,))


def marcar(conn, cid, texto, feita):
    """Marca ou desmarca uma pendência como resolvida. Trava a linha para dois cliques seguidos não se apagarem."""
    r = conn.execute("SELECT pendencias FROM triagem WHERE compra_id = %s FOR UPDATE", (cid,)).fetchone()
    alvo = next((p for p in (r[0] if r else []) if p["texto"] == texto and not p.get("doc")), None)
    if alvo is None:
        return False
    alvo["feita"] = feita
    conn.execute("UPDATE triagem SET pendencias = %s WHERE compra_id = %s", (Jsonb(r[0]), cid))
    return True
