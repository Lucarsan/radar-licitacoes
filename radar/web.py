"""Painel web do radar (FastAPI)."""
import json
import mimetypes
import os
import threading
import re
import secrets
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import calendario, db, documentos, duplicadas, estados, etapas, portais, encerradas, equipe, exigencias, ganhas, grupos as assuntos, habilitacao, julgamento, match, mensal, modulos, oportunidade, papelada, plano, pncp, portal_ce, proposta, rotulos, servicos, tabelas, triagem, valor_edital, vencer, respostas
from .fmt import brl, dt, falta, num, pct
from .normaliza import cabeca, norm

AQUI = Path(__file__).resolve().parent
app = FastAPI(title="Radar de Licitações", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=AQUI / "static"), name="static")
app.add_middleware(GZipMiddleware, minimum_size=1000)

# O portal agora é só de licitações de sistemas (software, plataformas, licenças). A parte de produtos (radar com margem,
# catálogo, fornecedores e tabelas de preço) fica desligada: as páginas redirecionam para as oportunidades e a página
# da licitação não procura mais produto parecido nas tabelas (era o que mais pesava). Para religar, troque para True.
PRODUTOS_LIGADO = servicos.PRODUTOS_LIGADO
_SO_PRODUTOS = ("/produtos", "/catalogo", "/fornecedores", "/tabelas", "/cotacao", "/orcamento", "/fornecedor/")


@app.middleware("http")
async def _produtos_desligados(req: Request, call_next):
    if not PRODUTOS_LIGADO and req.method == "GET" and req.url.path.startswith(_SO_PRODUTOS):
        return RedirectResponse("/", status_code=303)
    return await call_next(req)


tpl = Jinja2Templates(directory=AQUI / "templates")
tpl.env.globals["servico_modulos"] = modulos.SERVICO
tpl.env.globals.update(produtos=PRODUTOS_LIGADO, brl=brl, pct=pct, dt=dt, num=num, falta=falta, link_pncp=pncp.link_pncp)
seguranca = HTTPBasic(realm="Radar de Licitacoes")

FASES = [("interesse", "Interesse"), ("proposta", "Proposta enviada"), ("sessao", "Em disputa / sessão"),
         ("habilitacao", "Habilitação"), ("homologada", "Ganhou (homologada)"), ("empenho", "Empenho recebido"),
         ("entregue", "Entregue"), ("pago", "Pago"), ("perdida", "Perdida"), ("desistiu", "Desistiu")]
FASE_NOME = dict(FASES)
CHECKLIST_PADRAO = [
    "Ler o termo de referência e conferir embalagem, medidas e marca de cada item",
    "Confirmar preço, estoque e prazo de entrega com o fornecedor",
    "Perguntar ao fornecedor se há tabela de preço base para frete até o município",
    "Conferir se a LK está cadastrada e habilitada na plataforma da disputa",
    "Separar certidões válidas (federal, FGTS, trabalhista, estadual, municipal)",
    "Preparar a proposta e as declarações pedidas no edital",
    "Ficar de olho no chat do pregoeiro durante a sessão",
]

# Checklist de licitação de sistemas (o portal agora é só de sistemas).
CHECKLIST_SISTEMAS = [
    "Ler o termo de referência e marcar cada requisito: o sistema já cumpre, falta fazer ou não dá",
    "Conferir se os módulos pedidos estão prontos (página Módulos) e o prazo de implantação",
    "Conferir o atestado de capacidade técnica pedido e separar o que temos",
    "Separar certidões válidas (federal, FGTS, trabalhista, estadual, municipal e falência)",
    "Conferir se a empresa está cadastrada e habilitada na plataforma da disputa",
    "Montar a proposta (implantação, mensalidade, treinamento) e as declarações pedidas",
    "Preparar a demonstração / prova de conceito, se o edital pedir",
    "Ficar de olho no chat do pregoeiro durante a sessão",
]


def usuario(cred: HTTPBasicCredentials = Depends(seguranca)):
    senha = os.environ.get("PAINEL_SENHA")
    if not senha:
        raise HTTPException(503, "Configure a variável PAINEL_SENHA no Render para liberar o painel.")
    if not secrets.compare_digest(cred.password.encode(), senha.encode()):
        raise HTTPException(401, "Senha incorreta", headers={"WWW-Authenticate": 'Basic realm="Radar de Licitacoes"'})
    return cred.username


def conexao():
    """Conexão do pool (reaproveitada entre páginas: abrir uma nova no Neon custava a ida e volta do TLS a cada clique)."""
    with db.pool().connection() as conn:
        yield conn


TAREFA = {"nome": None, "inicio": None, "fim": None, "erro": None, "saida": ""}


def _em_segundo_plano(nome, fn):
    """Roda fn numa thread; só uma tarefa por vez."""
    if TAREFA["nome"] and not TAREFA["fim"]:
        return False
    TAREFA.update(nome=nome, inicio=db.agora(), fim=None, erro=None, saida="")

    def run():
        import contextlib
        import io
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                fn()
        except Exception as ex:  # noqa: BLE001
            TAREFA["erro"] = repr(ex)
        TAREFA["saida"] = buf.getvalue()[-3000:]
        TAREFA["fim"] = db.agora()

    threading.Thread(target=run, daemon=True).start()
    return True


def _recalcular():
    c = db.conectar()
    try:
        match.recalcular(c, db.cfg(c))
        c.commit()
    finally:
        c.close()



# Valor da licitação para as listas. O PNCP às vezes manda o valor total zerado e o preço de cada item preenchido
# (ex.: persianas do órgão 00394429000100, 002972/2026): aí o valor é a soma dos itens. A coluna valor_estimado fica
# como veio (0 = sigiloso para as duplicatas).
VALOR_SQL = """CASE WHEN coalesce(c.valor_estimado, 0) = 0 THEN coalesce((SELECT nullif(sum(coalesce(nullif(x.valor_total, 0),
                    x.quantidade * x.valor_unit_est)), 0) FROM compra_itens x WHERE x.compra_id = c.id), c.valor_estimado)
               ELSE c.valor_estimado END"""

def _checklist_sistemas(c):
    """Troca o checklist de produto pelo de sistemas nas licitações de sistemas ainda sem tarefa marcada."""
    for cid, lista in c.execute("""SELECT a.compra_id, a.checklist FROM acompanhamento a JOIN compras c ON c.id=a.compra_id
                                  WHERE c.eh_sistema IS NOT FALSE""").fetchall():
        lista = list(lista or [])
        if any(x.get("ok") for x in lista) or any(x.get("t") not in CHECKLIST_PADRAO for x in lista):
            continue
        c.execute("UPDATE acompanhamento SET checklist=%s::jsonb WHERE compra_id=%s",
                  (json.dumps([{"t": t, "ok": False} for t in CHECKLIST_SISTEMAS], ensure_ascii=False), cid))
    c.commit()


@app.on_event("startup")
def _preparar():
    if os.environ.get("DATABASE_URL"):
        c = db.conectar()
        db.preparar(c)
        encerradas.preparar(c)
        habilitacao.preparar(c)
        exigencias.preparar(c)
        papelada.preparar(c)
        vencer.preparar(c)
        proposta.preparar(c)
        respostas.preparar(c)
        if not PRODUTOS_LIGADO:
            _checklist_sistemas(c)
        try:
            duplicadas.marcar(c)
        except Exception as ex:  # noqa: BLE001
            c.rollback()
            print("duplicadas falhou:", ex, flush=True)
        c.close()
        if PRODUTOS_LIGADO:  # margens dos produtos: pesava no arranque do servidor e não serve para sistemas
            _em_segundo_plano("Recalcular margens", _recalcular)
    if os.environ.get("GITHUB_TOKEN") and os.environ.get("DATABASE_URL"):
        threading.Thread(target=_relogio_coleta, daemon=True).start()
    # diagnóstico no log: este servidor alcança o portal de compras do Estado?
    threading.Thread(target=lambda: print("portal CE alcançável a partir do painel:", portal_ce.alcancavel(), flush=True),
                     daemon=True).start()


def render(req, nome, **ctx):
    return tpl.TemplateResponse(req, nome, ctx)


def voltar(req, padrao="/"):
    return RedirectResponse(req.headers.get("referer") or padrao, status_code=303)


@app.get("/saude", response_class=PlainTextResponse)
def saude():
    return "ok"


@app.get("/saude/portal-ce", response_class=PlainTextResponse)
def saude_portal_ce():
    """Diagnóstico: o servidor do painel alcança o Licitaweb (portal de compras do Estado)?"""
    return portal_ce.alcancavel()


# ------------------------------------------------------------------ radar
ITEM_COLS = oportunidade.ITEM_COLS
ITEM_SQL = oportunidade.ITEM_SQL


ORDENS = [("lucro", "Maior lucro"), ("perto", "Mais próximas primeiro"), ("prazo", "Prazo mais curto"),
          ("margem", "Maior margem"), ("custo", "Menor custo final"), ("novas", "Publicadas por último")]
FILTROS = ("ordem", "itens", "tipo", "srp", "raio", "q", "todas", "baixa")  # o que fica lembrado


@app.get("/produtos", response_class=HTMLResponse)
def radar(req: Request, raio: str = "", tipo: str = "", srp: str = "", q: str = "", itens: str = "margem", todas: int = 0,
          baixa: int = 0, ordem: str = "lucro", limpar: int = 0, u=Depends(usuario), conn=Depends(conexao)):
    # Lembra os últimos filtros: sem filtros na URL, reaplica os salvos no navegador.
    from urllib.parse import urlencode
    qp = {k: v for k, v in req.query_params.items() if k in FILTROS}
    if limpar:
        r = RedirectResponse("/produtos?ordem=lucro", status_code=303)
        r.delete_cookie("filtros")
        return r
    if not qp and req.cookies.get("filtros"):
        extra = f"&sync={req.query_params['sync']}" if req.query_params.get("sync") else ""
        return RedirectResponse("/produtos?" + req.cookies["filtros"] + extra, status_code=303)
    cfg = db.cfg(conn)
    agora = db.agora()
    dist = db.distancias(conn, cfg.get("cidade_base_ibge") or "2304400")
    raio_km = float(raio) if raio else (float(cfg["raio_km"]) if cfg.get("raio_km") else None)
    mods = {"dispensa": [8], "pregao": [6, 7]}.get(tipo) or cfg.get("modalidades") or [8, 6, 7]
    mm = cfg["margem_min_pct"] / 100
    conf = "" if baixa else "AND m.confianca <> 'baixa'"
    cond = f"m.margem_ref >= %(mm)s {conf}" if itens == "margem" else f"m.catalogo_id IS NOT NULL {conf}"
    rows = conn.execute(f"""
        SELECT c.id, c.orgao, c.unidade, c.municipio, c.ibge, c.modalidade, c.disputa, c.encerramento, c.abertura,
               c.link_origem, c.plataforma, c.cnpj, c.ano, c.seq, c.objeto, {VALOR_SQL} valor_estimado, c.srp,
               coalesce(sum(m.lucro_ref) FILTER (WHERE m.margem_ref >= %(mm)s {conf}), 0) lucro,
               coalesce(sum(m.custo_final * ci.quantidade) FILTER (WHERE m.margem_ref >= %(mm)s {conf}), 0) custo,
               count(m.*) FILTER (WHERE m.margem_ref >= %(mm)s {conf}) n_bons,
               count(m.*) FILTER (WHERE {cond}) n_show, a.fase,
               (SELECT count(*) FROM participacao p WHERE p.compra_id=c.id) n_part,
               max(m.margem_ref) FILTER (WHERE {cond}) margem_max, c.publicado
        FROM compras c
        LEFT JOIN matches m ON m.compra_id=c.id
        LEFT JOIN compra_itens ci ON ci.compra_id=m.compra_id AND ci.numero=m.item_numero
        LEFT JOIN acompanhamento a ON a.compra_id=c.id
        WHERE c.encerramento > %(agora)s AND NOT c.descartada AND c.duplicata_de IS NULL AND c.modalidade_id = ANY(%(mods)s)
          AND (%(srp)s = '' OR (%(srp)s = 'sim' AND c.srp) OR (%(srp)s = 'nao' AND NOT coalesce(c.srp, false)))
          AND (%(q)s = '' OR c.objeto ILIKE %(ql)s OR c.municipio ILIKE %(ql)s OR c.orgao ILIKE %(ql)s)
        GROUP BY c.id, a.fase
        HAVING %(todas)s = 1 OR count(m.*) FILTER (WHERE m.catalogo_id IS NOT NULL {conf}) > 0
        ORDER BY lucro DESC, c.encerramento LIMIT 300""",
        dict(mm=mm, agora=agora, mods=mods, srp=srp, q=q, ql=f"%{q}%", todas=todas)).fetchall()
    cols = ["id", "orgao", "unidade", "municipio", "ibge", "modalidade", "disputa", "encerramento", "abertura", "link",
            "plataforma", "cnpj", "ano", "seq", "objeto", "valor", "srp", "lucro", "custo", "n_bons", "n_show", "fase", "n_part",
            "margem_max", "publicado"]
    ops = []
    for r in rows:
        o = dict(zip(cols, r))
        o["km"] = dist.get(o["ibge"])
        if raio_km and o["km"] is not None and o["km"] > raio_km:
            continue
        ops.append(o)
    an = oportunidade.analisar(conn, cfg, [o["id"] for o in ops])
    filtrados = []
    for o in ops:
        a = o["a"] = an[o["id"]]
        if itens == "margem" and not todas and not a["oportunidade"]:
            continue
        o["lucro"], o["custo"] = a["lucro"], a["custo"]
        filtrados.append(o)
    chave = {
        "perto": lambda o: (o["km"] if o["km"] is not None else 9999, o["encerramento"]),
        "prazo": lambda o: (o["encerramento"],),
        "margem": lambda o: (-((o["lucro"] or 0) / ((o["lucro"] or 0) + (o["custo"] or 0)) if (o["lucro"] or 0) + (o["custo"] or 0) else -9),),
        "custo": lambda o: ((o["custo"] or 9e12),),
        "novas": lambda o: (-(o["publicado"].timestamp() if o["publicado"] else 0),),
    }.get(ordem) or (lambda o: (-(o["lucro"] or 0), o["encerramento"]))
    # As de conta confirmada vêm primeiro; dentro de cada bloco, a ordem escolhida.
    ops = sorted(filtrados, key=lambda o: (not o["a"]["confirmada"],) + tuple(chave(o)))
    ids = [o["id"] for o in ops[:80]]
    lista = {}
    if ids:
        filtro = f"AND m.margem_ref >= %(mm)s {conf}" if itens == "margem" else conf
        for r in conn.execute(ITEM_SQL + f" WHERE m.compra_id = ANY(%(ids)s) {filtro} ORDER BY m.lucro_ref DESC NULLS LAST",
                              dict(mm=mm, ids=ids)).fetchall():
            lista.setdefault(r[0], []).append(dict(zip(ITEM_COLS, r)))
    ultima, abertas = _ultima_busca(conn, agora)
    semana = sum(1 for o in ops if (o["encerramento"] - agora).total_seconds() < 7 * 86400)
    n_serv = None
    resp = render(req, "radar.html", ops=ops, lista=lista, cfg=cfg, agora=agora, raio=raio, tipo=tipo, srp=srp, q=q,
                  itens=itens, todas=todas, baixa=baixa, ultima=ultima, abertas=abertas, mm=mm, fase_nome=FASE_NOME,
                  ordem=ordem, ordens=ORDENS, tarefa=TAREFA, sync=req.query_params.get("sync"), semana=semana,
                  n_serv=n_serv)
    if qp:
        resp.set_cookie("filtros", urlencode(qp), max_age=60 * 60 * 24 * 180, samesite="lax")
    return resp


def _ultima_busca(conn, agora):
    ult = conn.execute("SELECT fim, novas, erro FROM coletas WHERE fim IS NOT NULL ORDER BY id DESC LIMIT 1").fetchone()
    abertas = conn.execute("SELECT count(*) FROM compras WHERE encerramento > %s", (agora,)).fetchone()[0]
    return (ult[0].astimezone(db.TZ).replace(tzinfo=None) if ult else None), abertas


# ------------------------------------------------------------------ serviços
_CLASSE = {}  # (id, atualizado_pncp) -> categorias; a classificação só muda quando o edital muda


def _cats_salvas(req):
    v = req.cookies.get("servicos")
    if not v:
        return []
    from urllib.parse import unquote
    return [c for c in unquote(v).split("|") if c in servicos.CATEGORIAS]


def acesso(disputa):
    """Como dá para entrar na licitação, pelo modo de disputa do PNCP. Só entram no portal as que estão com prazo de
    proposta aberto, então contratação direta (inexigibilidade, dispensa sem aviso) nunca aparece aqui."""
    d = (disputa or "").lower()
    if "aberto" in d or "com disputa" in d:
        return "lances", "Disputa com lances"
    if d == "fechado":
        return "fechada", "Proposta fechada (sem lances)"
    return "aviso", "Aviso público: manda proposta"


def _marcar_lcc(conn, lista):
    """Em cada licitação: a LCC entrava com os documentos de hoje? E o sistema pedido já está pronto?"""
    habilitacao.marcar(conn, lista)
    est = modulos.estados(conn)
    ids = [o["id"] for o in lista]
    itens = dict(conn.execute("""SELECT compra_id, left(string_agg(descricao, ' | ' ORDER BY numero), 4000) FROM compra_itens
                                 WHERE compra_id = ANY(%s) GROUP BY 1""", (ids,)).fetchall())
    manual = dict(conn.execute("SELECT compra_id, modulos FROM sis_compra_modulos WHERE compra_id = ANY(%s)", (ids,)).fetchall())
    for o in lista:
        pedidos = manual.get(o["id"]) or modulos.modulos_pedidos(o["objeto"], itens.get(o["id"]))
        sit, faltam = modulos.situacao(pedidos, est)
        o["lcc"].update(sistema=sit, modulos_faltam=faltam, modulos=[m for m in pedidos if m != modulos.FORA])
        o["grupo"] = assuntos.grupo(o["objeto"], pedidos, itens.get(o["id"]))
        o["titulo"] = rotulos.compra(o["objeto"], o["lcc"]["modulos"])
        o["quem"] = rotulos.orgao(o["orgao"], o.get("unidade"), o["municipio"], o.get("uf"))


def _resumo_lcc(lista):
    """[(grupo, nome, quantas, quantas com o sistema já pronto)] na ordem do mais perto ao mais longe."""
    out = []
    for g, nome in habilitacao.GRUPOS:
        do_grupo = [o for o in lista if o["lcc"]["grupo"] == g]
        if do_grupo:
            out.append((g, nome, len(do_grupo), sum(1 for o in do_grupo if o["lcc"]["sistema"] == "pode")))
    return out


def _servicos(conn, cfg, agora, cats, q="", raio="", tipo=""):
    """Licitações abertas de serviço, já com as categorias. cats vazio = todas as categorias. Traz também as descartadas
    (o["lugar"] diz onde cada uma aparece). A que você selecionou ou descartou continua na tela até o prazo acabar, mesmo que mude
    o filtro ou o estado marcado; a selecionada, mesmo que o órgão revogue. Suspensa e selecionada fica mesmo depois do prazo antigo."""
    mods = {"dispensa": [8], "pregao": [6, 7], "concorrencia": [4]}.get(tipo) \
        or list(cfg.get("modalidades") or [8, 6, 7]) + servicos.MODALIDADES_EXTRAS
    rows = conn.execute("""
        SELECT c.id, c.atualizado_pncp, c.objeto,
               (SELECT left(string_agg(ci.descricao, ' | ' ORDER BY ci.numero), 4000) FROM compra_itens ci
                WHERE ci.compra_id = c.id) itens,
               c.orgao, c.unidade, c.municipio, c.ibge, c.modalidade, c.disputa, c.encerramento, c.link_origem,
               c.plataforma, c.cnpj, c.ano, c.seq, """ + VALOR_SQL + """ valor_estimado, c.srp, a.fase,
               c.valor_edital, c.valor_edital_tipo, c.valor_edital_meses, c.uf,
               c.visto_em, CASE WHEN c.descartada THEN 'descartadas' WHEN c.selecionada THEN 'selecionadas' ELSE 'radar' END, c.situacao,
               c.motivo_descarte
        FROM compras c LEFT JOIN acompanhamento a ON a.compra_id = c.id
        WHERE """ + db.ABERTA_SQL + """ AND c.duplicata_de IS NULL AND c.modalidade_id = ANY(%(mods)s)
          AND (%(q)s = '' OR c.objeto ILIKE %(ql)s OR c.municipio ILIKE %(ql)s OR c.orgao ILIKE %(ql)s)
          AND ((c.selecionada AND NOT c.descartada) OR ((c.descartada OR coalesce(c.uf, 'CE') = ANY(%(ufs)s)) AND """ + db.VIVA_SQL + """))""",
        dict(agora=agora, mods=mods, q=q, ql=f"%{q}%", ufs=estados.marcados(cfg))).fetchall()
    dist = _distancias(conn, cfg)
    raio_km = float(raio) if raio else (float(cfg["raio_km"]) if cfg.get("raio_km") else None)
    alvo = set(cats)
    out = []
    for r in rows:
        chave = (r[0], r[1])
        if chave not in _CLASSE:
            _CLASSE[chave] = servicos.classificar(r[2], r[3])
        cs = _CLASSE[chave]
        fica = r[-3] != "radar"
        if not fica and (not cs or (alvo and not alvo & set(cs))):
            continue
        o = dict(zip(["id", "objeto", "orgao", "unidade", "municipio", "ibge", "modalidade", "disputa", "encerramento",
                      "link", "plataforma", "cnpj", "ano", "seq", "valor", "srp", "fase", "valor_edital", "valor_edital_tipo",
                      "valor_edital_meses", "uf", "visto_em", "lugar", "situacao", "motivo"], (r[0], r[2]) + tuple(r[4:])))
        o["valor_pncp"] = o["valor"]
        o["valor"] = valor_edital.melhor(o["valor_pncp"], o["valor_edital"], o["valor_edital_tipo"])
        o["km"] = dist.get(o["ibge"])
        if raio_km and raio_km > 0 and o["km"] is not None and o["km"] > raio_km and not fica:
            continue
        o["categorias"] = [c for c in cs if not alvo or c in alvo] + [c for c in cs if alvo and c not in alvo]
        o["acesso"], o["acesso_nome"] = acesso(o["disputa"])
        o["terceiro"] = modulos.e_terceiro(o["objeto"], r[3])
        if o["terceiro"] and not PRODUTOS_LIGADO and not fica:  # revenda de licença de outra empresa: não é com a gente
            continue
        out.append(o)
    return out


_DIST = {}


def _distancias(conn, cfg):
    """Distâncias até a cidade-base: os municípios não mudam, então calcula uma vez por processo."""
    base = cfg.get("cidade_base_ibge") or "2304400"
    if base not in _DIST:
        _DIST[base] = db.distancias(conn, base)
    return _DIST[base]


# (valor, nome, aparece no menu). O "-" é o sentido contrário: vem do segundo clique no título da coluna
ORDENS_SERV = [("prazo", "Prazo mais curto", 1), ("-prazo", "Prazo mais longo", 0), ("presencial", "O que dá para entrar primeiro", 1),
               ("-presencial", "O que impede primeiro", 0), ("valor", "Maior valor", 1), ("-valor", "Menor valor", 0),
               ("mensal", "Maior valor por mês", 1), ("-mensal", "Menor valor por mês", 0), ("perto", "Mais perto", 1),
               ("-perto", "Mais longe", 0), ("titulo", "Licitação, A a Z", 0), ("-titulo", "Licitação, Z a A", 0),
               ("orgao", "Órgão, A a Z", 0), ("-orgao", "Órgão, Z a A", 0), ("tipo", "Tipo, A a Z", 0), ("-tipo", "Tipo, Z a A", 0)]
tpl.env.globals["acesso"] = acesso
tpl.env.globals["frase"] = rotulos.frase
tpl.env.globals["portal"] = rotulos.portal
tpl.env.filters["modalidade"] = lambda m: (m or "").replace(" - E", " e")   # "Pregão - Eletrônico" -> "Pregão eletrônico"
ACESSOS = [("", "Todas"), ("lances", "Só com lances"), ("aviso", "Só aviso público (proposta)"), ("fechada", "Só proposta fechada")]
TIPOS = [("", "Todas"), ("dispensa", "Dispensas"), ("pregao", "Pregões"), ("concorrencia", "Concorrências")]


def tipo_compra(modalidade):
    """'Pregão - Eletrônico' -> 'pregao': o filtro que fica em cima do mapa."""
    m = norm(modalidade or "")
    return "dispensa" if "DISPENSA" in m else "pregao" if "PREGAO" in m else "concorrencia" if "CONCORRENCIA" in m else "outra"


def _no_mapa(conn, lista):
    """{ibge: (lat, lon)} dos municípios da lista."""
    return {i: (float(la), float(lo)) for i, la, lo in conn.execute(
        "SELECT ibge, lat, lon FROM municipios WHERE ibge = ANY(%s) AND lat IS NOT NULL AND lon IS NOT NULL",
        (list({o["ibge"] for o in lista if o["ibge"]}),)).fetchall()}


@app.get("/", response_class=HTMLResponse)
def oportunidades(req: Request, q: str = "", raio: str = "", tipo: str = "", ordem: str = "prazo", modo: str = "",
                  lcc: str = "", c: str = "", u=Depends(usuario), conn=Depends(conexao)):
    """Oportunidades: licitações abertas de sistemas nos estados marcados, no mapa e na lista. A página recebe todas; quem filtra é o
    navegador (static/mapa.js), e o endereço guarda os filtros."""
    cfg = db.cfg(conn)
    agora = db.agora()
    lista = _servicos(conn, cfg, agora, [servicos.SISTEMAS], raio="0")
    _marcar_lcc(conn, lista)
    mensal.marcar(conn, lista)
    lista.sort(key=lambda o: (bool(db.parada(o["situacao"])), o["encerramento"] or agora))
    ontem = (agora - timedelta(days=1)).date()
    onde = _no_mapa(conn, lista)
    lidas = {r[0]: r[1:] for r in conn.execute("""SELECT compra_id, dados->'presenca', dados->'lida' = 'true'::jsonb, dados->'poc', dados->'equipe' FROM exigencias_lidas
                                                  WHERE compra_id = ANY(%s)""", ([o["id"] for o in lista],)).fetchall()}
    analise = triagem.ler(conn, [o["id"] for o in lista])
    for o in lista:
        o["triagem"] = analise[o["id"]]
        presenca, lida, poc, equipe = lidas.get(o["id"], (None, False, None, None))
        o["entrada"] = exigencias.para_entrar(presenca, lida, o["modalidade"], o["objeto"], poc, equipe, o["km"])
        o["impede"] = ". ".join(x["frase"] for x in o["entrada"]["impede"])
        o["tipo"] = tipo_compra(o["modalidade"])
        o["nova"] = bool(o["visto_em"]) and o["visto_em"].astimezone(db.TZ).date() >= ontem   # chegou ao radar hoje ou ontem
        o["parada"] = db.parada(o["situacao"])
        # parada não tem prazo: vai para o fim da ordem e não conta como urgente
        o["segundos"] = 10 ** 9 if o["parada"] else (o["encerramento"] - agora).total_seconds()
        o["prazo"] = o["parada"] or falta(o["encerramento"], agora)
        o["lat"], o["lon"] = onde.get(o["ibge"], (None, None))
        o["busca"] = norm(" ".join(str(o.get(k) or "") for k in ("titulo", "objeto", "quem", "orgao", "unidade", "municipio",
                                                                  "plataforma"))).lower()
    ultima, abertas = _ultima_busca(conn, agora)
    return render(req, "servicos.html", lista=lista, q=q, raio=raio or str(int(cfg.get("raio_km") or 0)), tipo=tipo,
                  ordem=ordem, ordens=ORDENS_SERV, tipos=TIPOS, modo=modo, acessos=ACESSOS, lcc=lcc, resumo_lcc=_resumo_lcc([o for o in lista if o["lugar"] == "radar"]),
                  sel=c, secoes=triagem.SECOES, motivos=_motivos(conn), agora=agora, ultima=ultima, abertas=abertas, tarefa=TAREFA, sync=req.query_params.get("sync"), **_estados_tela(conn, cfg))


def _estados_tela(conn, cfg):
    """O que a tela precisa para o botão de estados, o mapa e a distância."""
    ufs = estados.marcados(cfg)
    base = conn.execute("SELECT nome FROM municipios WHERE ibge = %s", (cfg.get("cidade_base_ibge") or "2304400",)).fetchone()
    return dict(ufs=ufs, ufs_nome=estados.resumo(ufs), ufs_extenso=estados.extenso(ufs), regioes=estados.REGIOES,
                nomes_uf=estados.NOMES, atalhos=estados.ATALHOS, base_nome=base[0] if base else "Fortaleza",
                buscando=[estados.NOMES[u] for u in ufs if u != estados.BASE and u not in (cfg.get("ufs_buscadas") or {})])


@app.post("/estados")
async def estados_salvar(req: Request, u=Depends(usuario), conn=Depends(conexao)):
    """Troca os estados que o radar olha. Estado novo já dispara uma busca, sem esperar a próxima rodada."""
    ufs = estados.limpar((await req.form()).getlist("uf"))
    antes = estados.de_fora(db.cfg(conn))
    db.set_cfg(conn, "ufs", ufs)
    agora = estados.de_fora(db.cfg(conn))
    # quem saiu perde a marca de "já buscado": se voltar, a tela avisa que está buscando de novo
    conn.execute("UPDATE config SET valor = valor - %s::text[] WHERE chave = 'ufs_buscadas'", ([x for x in antes if x not in agora],))
    conn.commit()
    if set(agora) - set(antes):
        _disparar("licitacoes")
    return RedirectResponse("/", status_code=303)


@app.get("/ficha", response_class=HTMLResponse)
def ficha(req: Request, c: str, u=Depends(usuario), conn=Depends(conexao)):
    """O quadro que abre ao clicar numa licitação do mapa ou da lista."""
    o = _compra(conn, c)
    cfg = db.cfg(conn)
    o["km"] = _distancias(conn, cfg).get(o["ibge"])
    o["valor_pncp"] = o["valor"]
    o["valor"] = valor_edital.melhor(o["valor_pncp"], o["valor_edital"], o["valor_edital_tipo"])
    _marcar_lcc(conn, [o])
    mensal.marcar(conn, [o])
    itens = conn.execute("""SELECT numero, descricao, quantidade, unidade, valor_unit_est, valor_total FROM compra_itens
                            WHERE compra_id=%s ORDER BY numero""", (c,)).fetchall()
    arqs = conn.execute("SELECT seq, titulo, tipo, url FROM compra_arquivos WHERE compra_id=%s ORDER BY seq", (c,)).fetchall()
    ac = conn.execute("SELECT fase FROM acompanhamento WHERE compra_id=%s", (c,)).fetchone()
    return render(req, "_ficha.html", c=o, itens=itens, arqs=arqs, fase=FASE_NOME.get(ac[0], ac[0]) if ac else None,
                  agora=db.agora(), como=acesso(o["disputa"])[1], ex=exigencias.resumo(conn, [c]).get(c), tr=triagem.ler(conn, [c])[c], secoes=triagem.NOMES, cadastro=portais.cadastro(conn, rotulos.portal(o["plataforma"], o["link"])))


@app.get("/servicos")
def servicos_antigo(req: Request):
    """Endereço antigo da lista de serviços: agora as oportunidades de sistemas ficam na página inicial."""
    return RedirectResponse("/" + (f"?sync={req.query_params['sync']}" if req.query_params.get("sync") else ""),
                            status_code=303)


# ------------------------------------------------------------------ encerradas
def _resultado_sql():
    """Vencedores (1º de cada item, sem os cancelados) de cada licitação."""
    return """FROM compra_resultados r WHERE r.compra_id = c.id AND coalesce(r.ordem, 1) = 1
              AND coalesce(r.situacao, '') NOT ILIKE 'cancel%%'"""


MODOS_ENC = [("disputaveis", "Só as que dava para disputar"), ("", "Todas")] + \
            [(k, v) for k, v in encerradas.ACESSO_NOME.items()]
PERIODOS = [("90", "Últimos 90 dias"), ("180", "Últimos 6 meses"), ("365", "Últimos 12 meses"), ("", "Tudo")]


@app.get("/encerradas", response_class=HTMLResponse)
def encerradas_lista(req: Request, q: str = "", tipo: str = "", periodo: str = "365", res: str = "",
                     modo: str = "disputaveis", sis: str = "entregavel", lcc: str = "",
                     u=Depends(usuario), conn=Depends(conexao)):
    """Licitações de sistemas que já fecharam: quem ganhou, por quanto e o desconto sobre o estimado."""
    agora = db.agora()
    mods = {"dispensa": [8], "pregao": [6, 7], "concorrencia": [4]}.get(tipo) or [4, 6, 7, 8]
    desde = agora - timedelta(days=int(periodo)) if periodo.isdigit() else datetime(2000, 1, 1)
    rows = conn.execute(f"""
        SELECT c.id, CASE WHEN coalesce(c.uf, 'CE') = 'CE' THEN c.municipio ELSE c.municipio || '/' || c.uf END municipio,
               c.orgao, c.modalidade, c.disputa, coalesce(c.encerramento, c.publicado) quando,
               c.objeto, {VALOR_SQL} estimado, c.situacao, c.resultado_ok, c.plataforma,
               (SELECT string_agg(DISTINCT r.fornecedor, ' | ') {_resultado_sql()}) vencedores,
               (SELECT sum(r.valor_total) {_resultado_sql()}) total_venc,
               (SELECT count(DISTINCT r.item) {_resultado_sql()}) itens_venc,
               (SELECT count(*) FROM compra_itens ci WHERE ci.compra_id = c.id) n_itens,
               (SELECT sum(coalesce(nullif(ci.valor_total, 0), ci.quantidade * ci.valor_unit_est)) FROM compra_itens ci
                WHERE ci.compra_id = c.id AND EXISTS (SELECT 1 FROM compra_resultados r WHERE r.compra_id = c.id
                  AND (r.item = ci.numero OR r.item = 0) AND coalesce(r.ordem, 1) = 1 AND coalesce(r.situacao, '') NOT ILIKE 'cancel%%')) est_venc,
               (SELECT count(DISTINCT r.cnpj_forn) FROM compra_resultados r WHERE r.compra_id = c.id) n_forn,
               {encerradas.ACESSO_SQL} acesso
        FROM compras c {encerradas.ACESSO_JOIN}
        WHERE c.eh_sistema AND c.duplicata_de IS NULL AND coalesce(c.encerramento, c.publicado) < %(agora)s
          AND coalesce(c.encerramento, c.publicado) >= %(desde)s AND c.modalidade_id = ANY(%(mods)s)
          AND coalesce(c.uf, 'CE') = ANY(%(ufs)s)
          AND (%(q)s = '' OR c.objeto ILIKE %(ql)s OR c.municipio ILIKE %(ql)s OR c.orgao ILIKE %(ql)s
               OR EXISTS (SELECT 1 FROM compra_resultados r WHERE r.compra_id = c.id AND r.fornecedor ILIKE %(ql)s))
        ORDER BY quando DESC""", dict(agora=agora, desde=desde, mods=mods, q=q, ql=f"%{q}%",
                                              ufs=estados.marcados(db.cfg(conn)))).fetchall()
    cols = ["id", "municipio", "orgao", "modalidade", "disputa", "quando", "objeto", "estimado", "situacao", "resultado_ok",
            "plataforma", "vencedores", "total_venc", "itens_venc", "n_itens", "est_venc", "n_forn", "acesso"]
    lista = []
    cont_modo = {}  # quantas em cada modo de acesso (dentro do filtro de tipo de sistema), para o seletor
    for r in rows:
        o = dict(zip(cols, r))
        o["acesso_nome"] = encerradas.ACESSO_NOME.get(o["acesso"], o["acesso"])
        o["terceiro"] = modulos.e_terceiro(o["objeto"])
        o["disputavel"] = o["acesso"] in encerradas.DISPUTAVEIS
        if o["terceiro"]:  # revenda de licença de outra empresa nunca aparece
            continue
        cont_modo[""] = cont_modo.get("", 0) + 1
        cont_modo[o["acesso"]] = cont_modo.get(o["acesso"], 0) + 1
        if o["disputavel"]:
            cont_modo["disputaveis"] = cont_modo.get("disputaveis", 0) + 1
        if modo == "disputaveis" and not o["disputavel"] or modo not in ("", "disputaveis") and o["acesso"] != modo:
            continue
        sit = (o["situacao"] or "").lower()
        o["caiu"] = sit.startswith(("revogada", "anulada", "suspensa"))
        o["completo"] = bool(o["itens_venc"]) and o["itens_venc"] >= (o["n_itens"] or 0)
        # desconto sobre o estimado só dos itens que têm vencedor (item deserto não puxa a conta)
        o["desconto"] = (1 - float(o["total_venc"]) / float(o["est_venc"])) if o["total_venc"] and o["est_venc"] else None
        if res == "com" and not o["vencedores"] or res == "sem" and o["vencedores"]:
            continue
        lista.append(o)
    _marcar_lcc(conn, lista)
    resumo_lcc = _resumo_lcc(lista)
    if lcc:
        lista = [o for o in lista if o["lcc"]["grupo"] == lcc]
    descontos = [o["desconto"] for o in lista if o["desconto"] is not None and -0.5 < o["desconto"] < 0.95]
    ranking = {}
    for o in lista:
        for v in (o["vencedores"] or "").split(" | "):
            if v:
                ranking.setdefault(v, [0, 0.0])[0] += 1
    for r in conn.execute(f"""SELECT r.fornecedor, sum(r.valor_total) FROM compras c JOIN compra_resultados r ON r.compra_id = c.id
                              WHERE c.id = ANY(%s) AND coalesce(r.ordem, 1) = 1 AND coalesce(r.situacao, '') NOT ILIKE 'cancel%%'
                              GROUP BY 1""", ([o["id"] for o in lista],)).fetchall():
        if r[0] in ranking:
            ranking[r[0]][1] = float(r[1] or 0)
    import statistics
    top = sorted(ranking.items(), key=lambda kv: (-kv[1][0], -kv[1][1]))[:12]
    return render(req, "encerradas.html", lista=lista[:400], total=len(lista), q=q, tipo=tipo, periodo=periodo, res=res,
                  modo=modo, sis=sis, lcc=lcc, resumo_lcc=resumo_lcc, cont_modo=cont_modo, modos=MODOS_ENC,
                  periodos=PERIODOS, top=top, agora=agora,
                  com_venc=sum(1 for o in lista if o["vencedores"]), n_empresas=len(ranking),
                  desc_med=statistics.median(descontos) if descontos else None, n_desc=len(descontos))


def _resultado_compra(conn, cid):
    """Resultado item a item (vencedor, valor, desconto e demais classificados) para a página da licitação."""
    rows = conn.execute("""
        SELECT ci.numero, ci.descricao, ci.quantidade, ci.valor_total, ci.valor_unit_est, ci.situacao,
               r.fornecedor, r.cnpj_forn, r.porte, r.valor_unit, r.valor_total, r.ordem, r.situacao, r.data
        FROM compra_itens ci LEFT JOIN compra_resultados r ON r.compra_id = ci.compra_id AND r.item = ci.numero
        WHERE ci.compra_id = %s ORDER BY ci.numero, coalesce(r.ordem, 1), r.seq""", (cid,)).fetchall()
    if not any(r[6] for r in rows):
        # sem resultado por item: o vencedor pode ter vindo do contrato assinado (item 0 = contrato inteiro)
        cts = conn.execute("""SELECT fornecedor, cnpj_forn, valor_total, data FROM compra_resultados
                              WHERE compra_id = %s AND item = 0 ORDER BY seq""", (cid,)).fetchall()
        if not cts:
            return None
        est = sum(float(r[3] or ((r[2] or 0) * (r[4] or 0)) or 0) for r in rows)
        forn = [dict(nome=f, cnpj=cn, porte=None, unit=None, total=v, ordem=None, cancelado=False, data=d)
                for f, cn, v, d in cts]
        tot = sum(float(f["total"] or 0) for f in forn)
        it = dict(numero="", descricao=f"Contrato assinado (todos os {len(rows)} itens), publicado no PNCP",
                  qtd=None, estimado=est, situacao=None, forn=forn, venc=forn[0],
                  desconto=(1 - tot / est) if est and tot else None)
        if len(forn) > 1:  # mais de um contrato (ex.: um por lote): soma no primeiro, os outros aparecem ao lado
            it["venc"] = dict(forn[0], total=tot)
        return dict(itens=[it], total_est=est, total_venc=tot, desconto=it["desconto"],
                    empresas=sorted({f["nome"] for f in forn}))
    itens = {}
    for r in rows:
        i = itens.setdefault(r[0], dict(numero=r[0], descricao=r[1], qtd=r[2], estimado=r[3] or ((r[2] or 0) * (r[4] or 0)),
                                        situacao=r[5], forn=[]))
        if r[6]:
            i["forn"].append(dict(nome=r[6], cnpj=r[7], porte=r[8], unit=r[9], total=r[10], ordem=r[11],
                                  cancelado=(r[12] or "").lower().startswith("cancel"), data=r[13]))
    for i in itens.values():
        v = next((f for f in i["forn"] if not f["cancelado"]), None)
        i["venc"] = v
        i["desconto"] = (1 - float(v["total"]) / float(i["estimado"])) if v and v["total"] and i["estimado"] else None
    total_est = sum(float(i["estimado"] or 0) for i in itens.values() if i["venc"])
    total_venc = sum(float(i["venc"]["total"] or 0) for i in itens.values() if i["venc"])
    return dict(itens=list(itens.values()), total_est=total_est, total_venc=total_venc,
                desconto=(1 - total_venc / total_est) if total_est else None,
                empresas=sorted({f["nome"] for i in itens.values() for f in i["forn"]}))


# ------------------------------------------------------------------ módulos do sistema de governo
def _volta_mod(destino, padrao):
    """Volta para a página de módulos de onde veio o formulário (só caminhos internos de /modulos)."""
    return destino if destino.startswith("/modulos") else padrao


SIT_GRUPOS = [("pode", "Pode disputar"), ("quase", "Quase (falta 1 módulo)"), ("demais", "Demais")]


@app.get("/modulos", response_class=HTMLResponse)
def modulos_painel(req: Request, ver: str = "pode", cat: str = "", u=Depends(usuario), conn=Depends(conexao)):
    cfg = db.cfg(conn)
    agora = db.agora()
    mods = modulos.lista(conn)
    lics = habilitacao.marcar(conn, modulos.abertas(conn, cfg, agora))
    por_sit = {"pode": [], "quase": [], "demais": []}
    for o in lics:
        por_sit[o["situacao"] if o["situacao"] in ("pode", "quase") else "demais"].append(o)
    abertas_mod = {}
    for o in lics:
        if o["situacao"] in ("terceiro", "fora"):
            continue
        for m in o["modulos"]:
            abertas_mod[m] = abertas_mod.get(m, 0) + 1
    # o que destrava mais: módulo que falta sozinho nas "quase"
    destrava = {}
    for o in por_sit["quase"]:
        d = destrava.setdefault(o["faltam"][0], {"n": 0, "valor": 0.0})
        d["n"] += 1
        d["valor"] += float(o["valor"] or 0)
    destrava = sorted(destrava.items(), key=lambda kv: (-kv[1]["n"], -kv[1]["valor"]))
    categorias = {}  # categoria na ordem do módulo mais pedido; dentro dela, do mais pedido ao menos
    for m in mods:
        categorias.setdefault(m["categoria"], []).append(m)
    categorias = list(categorias.items())
    cont_estado = {k: sum(1 for m in mods if m["estado"] == k and m["nome"] != modulos.GERAL) for k, _ in modulos.ESTADOS}
    ver = ver if ver in por_sit else "pode"
    return render(req, "modulos.html", categorias=categorias, mods=mods, estados=modulos.ESTADOS,
                  estado_nome=modulos.ESTADO_NOME, estado_por_nome={m["nome"]: m["estado"] for m in mods}, cont_estado=cont_estado, abertas_mod=abertas_mod, por_sit=por_sit,
                  sit_grupos=SIT_GRUPOS, sit_nome=modulos.SITUACAO_NOME, texto_juntar=habilitacao.texto_juntar, ver=ver, lista=por_sit[ver], destrava=destrava,
                  agora=agora, fase_nome=FASE_NOME, nomes_mod=[m["nome"] for m in mods if m["nome"] != modulos.GERAL],
                  fora=modulos.FORA, geral=modulos.GERAL, salvo=req.query_params.get("salvo"),
                  manifesto=cfg.get("manifesto") or {}, manifesto_url=modulos.manifesto_url(cfg),
                  url_por_env=bool(os.environ.get("MANIFESTO_URL")))


@app.post("/modulos/sincronizar")
def modulos_sincronizar(req: Request, url: str | None = Form(None), u=Depends(usuario), conn=Depends(conexao)):
    """Lê agora o manifesto do sistema (e grava o endereço, se veio do formulário)."""
    if url is not None:
        db.set_cfg(conn, "manifesto_url", url.strip())
        conn.commit()
    modulos.sincronizar(conn)
    return RedirectResponse("/modulos#manifesto", status_code=303)


@app.post("/modulos/{mid}/cliente")
def modulo_cliente(req: Request, mid: int, cliente: str = Form(""), notas: str | None = Form(None), volta: str = Form(""),
                   u=Depends(usuario), conn=Depends(conexao)):
    """Único dado marcado à mão: se há cliente usando o módulo de verdade (é o que gera atestado). O resto vem do sistema."""
    if notas is not None:
        conn.execute("UPDATE sis_modulos SET notas=%s WHERE id=%s", (notas.strip(), mid))
    if cliente:
        conn.execute("UPDATE sis_modulos SET estado='cliente', atualizado=now() WHERE id=%s", (mid,))
    else:
        conn.execute("UPDATE sis_modulos SET estado='nao_iniciado', atualizado=now() WHERE id=%s AND estado='cliente'", (mid,))
    conn.commit()
    if not cliente:
        modulos.sincronizar(conn)  # devolve o estado que o sistema informa
    return RedirectResponse(_volta_mod(volta, f"/modulos/{mid}"), status_code=303)


@app.get("/modulos/{mid}", response_class=HTMLResponse)
def modulo_ver(req: Request, mid: int, todos: int = 0, q: str = "", u=Depends(usuario), conn=Depends(conexao)):
    m = next((x for x in modulos.lista(conn) if x["id"] == mid), None)
    if not m:
        raise HTTPException(404, "Módulo não encontrado")
    reqs = conn.execute("""SELECT id, texto, trs, pct, meses, prioridade, exemplo, feito FROM sis_requisitos
                           WHERE modulo_id=%s AND (%s OR prioridade IN ('Alta', 'Média'))
                             AND (%s = '' OR texto ILIKE %s)
                           ORDER BY trs DESC, id""", (mid, bool(todos) or bool(q), q, f"%{q}%")).fetchall()
    reqs = [dict(zip(["id", "texto", "trs", "pct", "meses", "prioridade", "exemplo", "feito"], r)) for r in reqs]
    cfg = db.cfg(conn)
    lics = [o for o in modulos.abertas(conn, cfg) if m["nome"] in o["modulos"]]
    return render(req, "modulo.html", m=m, reqs=reqs, todos=todos, q=q, estado_nome=modulos.ESTADO_NOME, lics=lics,
                  sit_nome=modulos.SITUACAO_NOME, agora=db.agora(), salvo=req.query_params.get("salvo"))


@app.post("/compra/{cid:path}/modulos")
async def compra_modulos(req: Request, cid: str, u=Depends(usuario), conn=Depends(conexao)):
    form = await req.form()
    if form.get("automatico"):
        conn.execute("DELETE FROM sis_compra_modulos WHERE compra_id=%s", (cid,))
    else:
        nomes = set(modulos.estados(conn))
        escolhidos = [x for x in form.getlist("modulo") if x in nomes]
        if form.get("fora"):
            escolhidos = [modulos.FORA]
        conn.execute("""INSERT INTO sis_compra_modulos(compra_id, modulos) VALUES (%s, %s::jsonb)
                        ON CONFLICT (compra_id) DO UPDATE SET modulos=excluded.modulos, atualizado=now()""",
                     (cid, json.dumps(escolhidos, ensure_ascii=False)))
    conn.commit()
    return RedirectResponse(_volta_mod(str(form.get("volta") or ""), "/modulos"), status_code=303)


# ------------------------------------------------------------------ licitação
def _compra(conn, cid):
    r = conn.execute(f"""SELECT c.id, c.orgao, c.unidade, c.municipio, c.ibge, c.modalidade, c.disputa, c.encerramento,
                        c.abertura, c.link_origem, c.plataforma, c.cnpj, c.ano, c.seq, c.objeto, c.valor_estimado, c.srp, c.numero,
                        c.situacao, c.descartada, c.motivo_descarte, c.processo, c.modalidade_id, c.valor_edital, c.valor_edital_tipo,
                        c.valor_edital_meses, c.valor_edital_trecho, c.valor_edital_fonte, c.valor_edital_ok, c.duplicata_de,
                        c.subitens_ok, {encerradas.ACESSO_SQL}, p.prazo, p.trecho_prazo, p.fonte, c.uf, c.selecionada
                        FROM compras c {encerradas.ACESSO_JOIN} WHERE c.id=%s""", (cid,)).fetchone()
    if not r:
        raise HTTPException(404, "Licitação não encontrada")
    c = dict(zip(["id", "orgao", "unidade", "municipio", "ibge", "modalidade", "disputa", "encerramento", "abertura",
                  "link", "plataforma", "cnpj", "ano", "seq", "objeto", "valor", "srp", "numero", "situacao",
                  "descartada", "motivo_descarte", "processo", "modalidade_id", "valor_edital", "valor_edital_tipo", "valor_edital_meses",
                  "valor_edital_trecho", "valor_edital_fonte", "valor_edital_ok", "duplicata_de", "subitens_ok",
                  "acesso", "acesso_prazo", "acesso_trecho", "acesso_fonte", "uf", "selecionada"], r))
    c["parada"] = db.parada(c["situacao"])
    c["prazo_antigo"] = c["encerramento"]
    if c["situacao"] == db.SUSPENSA:   # o prazo do PNCP não vale mais: nenhuma conta da página pode usar
        c["encerramento"] = None
    c["acesso_nome"] = encerradas.ACESSO_NOME.get(c["acesso"], c["acesso"])
    c["disputavel"] = c["acesso"] in encerradas.DISPUTAVEIS
    return c


def _sem_prazo_velho(c, prazos, titulo):
    """Tira o fim do envio copiado do PNCP quando o órgão parou a licitação. Os prazos que você criou ficam."""
    return [p for p in prazos if not c["parada"] or titulo(p) != calendario.FIM_ENVIO]


def _itens_casados(conn, cid):
    """{numero: melhor match} da licitação."""
    out = {}
    for r in conn.execute(ITEM_SQL + " WHERE m.compra_id=%s ORDER BY m.lucro_ref DESC NULLS LAST", (cid,)).fetchall():
        d = dict(zip(ITEM_COLS, r))
        out.setdefault(d["numero"], d)
    return out


def _participacao(conn, cid):
    cols = ["numero", "catalogo_id", "cotacao_id", "preco_inicial", "lance_minimo", "preco_final", "marca", "modelo",
            "fornecedor_id", "obs", "descricao", "qtd", "un", "pv", "forn_nome", "forn_tel", "produto"]
    rows = conn.execute("""
        SELECT p.item_numero, p.catalogo_id, p.cotacao_id, p.preco_inicial, p.lance_minimo, p.preco_final, p.marca, p.modelo,
               p.fornecedor_id, p.obs, ci.descricao, ci.quantidade, ci.unidade, ci.valor_unit_est,
               coalesce(f.nome, co.fornecedor_nome), f.telefone, co.produto_cotado
        FROM participacao p JOIN compra_itens ci ON ci.compra_id=p.compra_id AND ci.numero=p.item_numero
        LEFT JOIN cotacoes co ON co.id=p.cotacao_id LEFT JOIN fornecedores f ON f.id=coalesce(p.fornecedor_id, co.fornecedor_id)
        WHERE p.compra_id=%s ORDER BY p.item_numero""", (cid,)).fetchall()
    return [dict(zip(cols, r)) for r in rows]


def _situacao_docs(conn, ate):
    rows = conn.execute("SELECT nome, validade, arquivo IS NOT NULL FROM documentos ORDER BY ordem, id").fetchall()
    sem = [n for n, v, a in rows if not a]
    vencidos = [n for n, v, a in rows if a and v and v < ate.date()]
    return dict(total=len(rows), com_arquivo=len(rows) - len(sem), sem=sem, vencidos=vencidos)


def _mensagem_fornecedor(c, itens, forn):
    linhas = [f"Olá! Aqui é o Lucas, da LK Infortech. Estou montando uma proposta para {c['orgao'].title()} ({c['municipio']}) "
              f"e preciso confirmar preço, estoque e prazo de entrega destes itens:"]
    for p in itens:
        linhas.append(f"- {p['produto'] or p['descricao'][:80]}: {num(p['qtd'])} {(p['un'] or '').lower()}")
    linhas += ["", f"A entrega seria em {c['municipio']}/CE. Vocês têm uma tabela de preço base para frete até lá?",
               "Qual o prazo de pagamento e o pedido mínimo? Obrigado!"]
    return "\n".join(linhas)


@app.get("/portal-ce/{seq}")
def portal_ce_arquivo(seq: int, c: str, u=Depends(usuario), conn=Depends(conexao)):
    """Anexo de cotação do Estado guardado pelo robô (o Licitaweb não tem link direto para os arquivos)."""
    r = conn.execute("SELECT nome, dados, tamanho FROM portal_arquivos WHERE compra_id=%s AND seq=%s", (c, seq)).fetchone()
    if not r:
        raise HTTPException(404)
    nome, dados, tam = r
    if dados is None and tam != -1:
        return PlainTextResponse("Este arquivo ainda está sendo baixado do portal do Estado. Volte à página da licitação "
                                 "e tente de novo em alguns segundos.", status_code=202)
    if dados is None:  # grande demais para guardar: tenta baixar agora, direto do portal
        num_ = conn.execute("SELECT numero FROM compras WHERE id=%s", (c,)).fetchone()
        try:
            cot = portal_ce.Cotacao(portal_ce.coep(num_[0]))
            cot.abrir()
            nome, dados = cot.baixar(seq)
        except Exception:
            dados = None
        if dados is None:
            return PlainTextResponse("Este arquivo é grande demais para o painel e o portal do Estado não respondeu agora. "
                                     "Baixe em s2gpr.sefaz.ce.gov.br/licita-web (Publicações, pesquise a CoEP "
                                     f"{portal_ce.coep(num_[0]) if num_ else ''}).", status_code=502)
    mime = "application/pdf" if (nome or "").lower().endswith(".pdf") else "application/octet-stream"
    nome_seguro = re.sub(r'[^\w.\- ()]+', "_", nome or "anexo")
    return Response(bytes(dados), media_type=mime, headers={"Content-Disposition": f'inline; filename="{nome_seguro}"'})


@app.get("/arquivo/{seq}")
def arquivo_pncp(seq: int, c: str, u=Depends(usuario), conn=Depends(conexao)):
    """Arquivo do edital baixado pelo painel e entregue com nome e tipo certos (o link direto da API do PNCP
    às vezes não abre no navegador: vem como 'octet-stream', com nome estranho, ou a API demora e o navegador desiste)."""
    r = conn.execute("SELECT titulo, url FROM compra_arquivos WHERE compra_id=%s AND seq=%s", (c, seq)).fetchone()
    if not r or not r[1]:
        raise HTTPException(404)
    titulo, url = r
    if not url.startswith("http"):
        return RedirectResponse(url, status_code=303)
    conn.commit()
    import requests
    try:
        resp = requests.get(url, headers={"User-Agent": pncp.UA}, stream=True, timeout=(15, 120))
        resp.raise_for_status()
    except Exception:
        return RedirectResponse(url, status_code=303)   # o painel não alcançou o PNCP: tenta o link direto
    nome = ""
    m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', resp.headers.get("Content-Disposition") or "")
    if m:
        from urllib.parse import unquote_plus
        nome = unquote_plus(m.group(1))
    pedacos = resp.iter_content(65536)
    primeiro = next(pedacos, b"")
    ext = ("pdf" if primeiro.startswith(b"%PDF") else "zip" if primeiro.startswith(b"PK")
           else (nome.rsplit(".", 1)[-1].lower() if "." in nome else "pdf"))
    base = re.sub(r"[^\w.\- ()]+", "_", titulo or nome or f"arquivo_{seq}").strip("_ ")[:120]
    if not base.lower().endswith("." + ext):
        base = f"{base}.{ext}"
    mime = {"pdf": "application/pdf", "zip": "application/zip"}.get(ext) or mimetypes.guess_type(base)[0] or "application/octet-stream"
    disp = "inline" if ext == "pdf" else "attachment"

    def corpo():
        try:
            yield primeiro
            yield from pedacos
        finally:
            resp.close()

    from urllib.parse import quote
    return StreamingResponse(corpo(), media_type=mime, headers={
        "Content-Disposition": f"{disp}; filename=\"{base.encode('ascii', 'replace').decode()}\"; filename*=UTF-8''{quote(base)}"})


PORTAL_BUSCAS = {}   # cid -> {"status": buscando|ok|robo|falhou, "total": n, "baixados": n, "inicio": datetime}


def _buscar_portal_fundo(cid, numero):
    st = PORTAL_BUSCAS[cid]

    def prog(total, baixados):
        st.update(total=total, baixados=baixados)

    conn = db.conectar()
    try:
        portal_ce.buscar(conn, cid, numero, progresso=prog)
        st["status"] = "ok"
    except Exception as ex:
        try:
            conn.rollback()
        except Exception:
            pass
        print("portal CE (painel):", ex, flush=True)
        st["erro"] = str(ex)[:200]
        try:  # o painel não conseguiu: o pedido fica marcado para o robô do GitHub, e ele é chamado agora
            conn.execute("UPDATE compras SET portal_em='epoch' WHERE id=%s", (cid,))
            conn.commit()
        except Exception:
            pass
        st["status"] = "robo" if _disparar_github("coletor") else "falhou"
    finally:
        conn.close()


@app.post("/portal-ce/buscar")
def portal_ce_buscar(c: str, u=Depends(usuario), conn=Depends(conexao)):
    """Busca os anexos no portal do Estado em segundo plano; a página da licitação mostra o andamento."""
    num_ = conn.execute("SELECT numero FROM compras WHERE id=%s", (c,)).fetchone()
    if not num_:
        raise HTTPException(404)
    st = PORTAL_BUSCAS.get(c)
    if not st or st["status"] != "buscando" or (datetime.now() - st["inicio"]).total_seconds() > 600:
        PORTAL_BUSCAS[c] = dict(status="buscando", total=None, baixados=0, inicio=datetime.now())
        threading.Thread(target=_buscar_portal_fundo, args=(c, num_[0]), daemon=True).start()
    return RedirectResponse(f"/compra/{c}#arquivos", status_code=303)


@app.get("/compra/{cid:path}", response_class=HTMLResponse)
def compra(req: Request, cid: str, u=Depends(usuario), conn=Depends(conexao)):
    c = _compra(conn, cid)
    cfg = db.cfg(conn)
    dist = _distancias(conn, cfg)
    c["km"] = dist.get(c["ibge"])
    itens = conn.execute("""SELECT numero, descricao, quantidade, unidade, valor_unit_est, valor_total, beneficio
                            FROM compra_itens WHERE compra_id=%s ORDER BY numero""", (cid,)).fetchall()
    casados = _itens_casados(conn, cid)
    part = _participacao(conn, cid)
    sel = {p["numero"]: p for p in part}
    arqs = conn.execute("SELECT seq, titulo, tipo, url FROM compra_arquivos WHERE compra_id=%s ORDER BY seq", (cid,)).fetchall()
    if not arqs and c["cnpj"]:  # o robô ainda não listou os arquivos: busca no PNCP sem segurar a página (o PNCP às vezes leva minutos)
        _buscar_arquivos_fundo(cid, c["cnpj"], c["ano"], c["seq"])
    if arqs and (not c["valor_edital_ok"] or (not c["subitens_ok"] and len(itens) <= 5)):
        _ler_valor_fundo(cid)
    subs = _subitens(conn, cid, cfg, c["modalidade_id"])
    ac = conn.execute("SELECT fase, notas, checklist, valor_proposta FROM acompanhamento WHERE compra_id=%s", (cid,)).fetchone()
    prazos = conn.execute("SELECT id, titulo, quando, feito FROM prazos WHERE compra_id=%s ORDER BY quando", (cid,)).fetchall()
    temas = ["geral"] + [f"item:{m['cat']}" for m in casados.values()] + [f"orgao:{c['orgao']}"]
    notas = conn.execute("SELECT tema, texto, fonte FROM conhecimento WHERE tema = ANY(%s) AND tema <> 'geral' ORDER BY id",
                         (temas,)).fetchall()
    mm = cfg["margem_min_pct"] / 100
    por_forn = {}
    for p in part:
        por_forn.setdefault((p["forn_nome"] or "Sem fornecedor", p["forn_tel"]), []).append(p)
    msgs = [dict(nome=k[0], tel=k[1], texto=_mensagem_fornecedor(c, v, k[0])) for k, v in por_forn.items()]
    total_part = sum(float(p["preco_final"] or p["preco_inicial"] or 0) * float(p["qtd"] or 0) for p in part)
    empresa = cfg.get("empresa") or {}
    falta_empresa = [k for k in ("razao_social", "cnpj", "endereco", "representante", "banco") if not empresa.get(k)]
    a = oportunidade.analisar(conn, cfg, [cid])[cid]
    sugestoes = {}
    for n, desc, *_ in [i for i in itens if i[0] not in casados][:40] if PRODUTOS_LIGADO else []:
        achados = tabelas.buscar(conn, desc)
        if achados:
            sugestoes[n] = achados
    lista = sorted(casados.values(), key=lambda m: m["numero"])
    lida, exige = habilitacao.lidas(conn, [cid]).get(cid, (None, {}))
    hab = habilitacao.situacao(lida, exige, c.get("valor"), habilitacao.empresa(conn))
    mensal.marcar(conn, [c])
    _marcar_lcc(conn, [c])   # título curto, órgão e módulos pedidos, para o cabeçalho
    cats_serv = [] if lista else servicos.classificar(c["objeto"], " | ".join(i[1] or "" for i in itens))
    if a["composicao"]:
        soltos = {i["numero"] for i in a["soltos"]}
        lista = [m for m in lista if m["numero"] in soltos]
    ex = exigencias.resumo(conn, [cid]).get(cid)
    aberta = c["encerramento"] and c["encerramento"] > db.agora() and not c["parada"]
    prazos = _sem_prazo_velho(c, prazos, lambda p: p[1])
    papeis = papelada.montar(ex["papelada"], exige, papelada.dados(conn), c["encerramento"], db.agora()) if ex and ex.get("papelada") else []
    ven = vencer.montar(conn, c, cfg, " | ".join(i[1] or "" for i in itens), hab, ex, c["lcc"]["modulos"]) if aberta else None
    return render(req, "compra.html", motivos=_motivos(conn), ven=ven, c=c, a=a, itens=itens, casados=casados, lista=lista,
                  sel=sel, part=part, msgs=msgs, total_part=total_part, arqs=arqs, ac=ac, prazos=prazos, notas=notas,
                  sugestoes=sugestoes, cats_serv=cats_serv,
                  fases=FASES, fase_nome=FASE_NOME, agora=db.agora(), cfg=cfg, mm=mm,
                  lucro=a["lucro"], custo=a["custo"],
                  docs=_situacao_docs(conn, c["encerramento"] or db.agora()), falta_empresa=falta_empresa,
                  fechada=any(x in (c["disputa"] or "").lower() for x in ("sem disputa", "fechado")),
                  observada=bool(conn.execute("SELECT 1 FROM observadas WHERE compra_id=%s", (cid,)).fetchone()),
                  anexos=conn.execute("SELECT nome, criado_em FROM compra_anexos WHERE compra_id=%s ORDER BY id",
                                      (cid,)).fetchall(),
                  anexo_msg=req.query_params.get("anexo"),
                  portal_ce=c["plataforma"] == portal_ce.PLATAFORMA and c["modalidade_id"] == 8,
                  portal_tem=any((a[2] or "").startswith("Portal de Compras CE") for a in arqs),
                  portal_coep=portal_ce.coep(c["numero"]), portal_st=PORTAL_BUSCAS.get(cid),
                  cadastro=portais.cadastro(conn, rotulos.portal(c["plataforma"], c["link"])), resultado=_resultado_compra(conn, cid), lendo_valor=cid in VALOR_LENDO, subs=subs, hab=hab, ex=ex, papeis=papeis, papeis_nome=papelada.SITUACAO, hab_exige=exige, hab_nomes=habilitacao.EXIGENCIAS, buscando_arqs=cid in ARQ_BUSCANDO,
                  lendo_subitens=bool(arqs) and not c["subitens_ok"] and len(itens) <= 5)


@app.post("/consultas")
def consulta_marcar(compra: str = Form(""), cadastro: str = Form(...), alvo: str = Form(...), consta: str = Form(...), u=Depends(usuario), conn=Depends(conexao)):
    """Você conferiu no site oficial. Vale para todas as licitações por 30 dias."""
    if cadastro not in papelada.CADASTROS or alvo not in ("empresa", "socio") or consta not in ("sim", "nao"):
        raise HTTPException(400)
    papelada.anotar(conn, cadastro, alvo, consta == "sim", "você")
    conn.commit()
    return RedirectResponse(f"/compra/{compra}#habilitacao" if compra else "/documentos", status_code=303)


VALOR_LENDO = set()
ARQ_BUSCANDO = set()


def _buscar_arquivos_fundo(cid, cnpj, ano, seq):
    if cid in ARQ_BUSCANDO:
        return
    ARQ_BUSCANDO.add(cid)

    def fn():
        try:
            arqs = pncp.get(f"{pncp.BASE}/pncp/v1/orgaos/{cnpj}/compras/{ano}/{seq}/arquivos", tentativas=2) or []
            with db.pool().connection() as c:
                for a in arqs:
                    c.execute("INSERT INTO compra_arquivos VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                              (cid, a.get("sequencialDocumento"), a.get("titulo"), a.get("tipoDocumentoNome"), a.get("url")))
        except Exception as ex:  # noqa: BLE001
            print("arquivos do PNCP falharam", cid, ex, flush=True)
        finally:
            ARQ_BUSCANDO.discard(cid)

    threading.Thread(target=fn, daemon=True).start()


def _subitens(conn, cid, cfg, modalidade_id):
    """Itens do termo de referência (quando o PNCP tem só um item genérico), com o custo do catálogo quando casa
    e, sem catálogo, o produto parecido das tabelas dos fornecedores."""
    rows = conn.execute("""SELECT numero, descricao, unidade, quantidade, fonte FROM compra_subitens
                           WHERE compra_id=%s ORDER BY numero""", (cid,)).fetchall()
    if not rows:
        return None
    cat = match.carregar_catalogo(conn)
    grupo = match.grupo_modalidade(modalidade_id)
    linhas, custo_total, n_custo = [], 0.0, 0
    for n, desc, un, q, _ in rows:
        d = dict(numero=n, descricao=desc, un=un, qtd=q, cat=None, custo=None, alvo=None, sug=[])
        for it in match.casar(norm(f"{desc} {un or ''}"), cat, cabeca(norm(desc or ""))):
            a = match.avaliar(desc, un, None, q, it, cfg, grupo)
            if a and (d["custo"] is None or a["custo"] < d["custo"]):
                d.update(cat=it["nome"], custo=a["custo"], alvo=a["alvo"], cfinal=a["custo_final"])
        if d["custo"] is None and PRODUTOS_LIGADO:
            try:
                d["sug"] = tabelas.buscar(conn, desc, limite=1)
            except Exception:
                conn.rollback()
        else:
            custo_total += d["custo"] * float(q or 0)
            n_custo += 1
        linhas.append(d)
    return dict(linhas=linhas, fonte=rows[0][4], n=len(rows), n_custo=n_custo, custo_total=custo_total)


def _ler_valor_fundo(cid):
    """Lê o valor total no edital/TR sem segurar a página (o robô também lê, mas pode demorar uma rodada)."""
    if cid in VALOR_LENDO:
        return
    VALOR_LENDO.add(cid)

    def fn():
        c = db.conectar()
        try:
            c = valor_edital.ler(c, cid) or c
        except Exception as ex:  # noqa: BLE001
            print("valor do edital falhou", cid, ex, flush=True)
        finally:
            VALOR_LENDO.discard(cid)
            try:
                c.close()
            except Exception:
                pass

    threading.Thread(target=fn, daemon=True).start()


@app.post("/compra/{cid:path}/valor-edital")
def valor_edital_reler(req: Request, cid: str, u=Depends(usuario), conn=Depends(conexao)):
    conn.execute("UPDATE compras SET valor_edital_ok=false, subitens_ok=false WHERE id=%s", (cid,))
    conn.commit()
    _ler_valor_fundo(cid)
    return RedirectResponse(f"/compra/{cid}#valor", status_code=303)


def _garantir_acompanhamento(conn, c, extra=()):
    r = conn.execute("SELECT checklist FROM acompanhamento WHERE compra_id=%s", (c["id"],)).fetchone()
    lista = list(r[0] or []) if r else [{"t": t, "ok": False} for t in (CHECKLIST_PADRAO if PRODUTOS_LIGADO else CHECKLIST_SISTEMAS)]
    ja = {x["t"] for x in lista}
    lista += [{"t": t, "ok": False} for t in extra if t not in ja]
    conn.execute("""INSERT INTO acompanhamento(compra_id, checklist) VALUES (%s, %s::jsonb)
                    ON CONFLICT (compra_id) DO UPDATE SET checklist=excluded.checklist, atualizado=now()""",
                 (c["id"], json.dumps(lista, ensure_ascii=False)))
    if c["encerramento"] and not conn.execute("SELECT 1 FROM prazos WHERE compra_id=%s AND titulo=%s",
                                              (c["id"], "Fim do envio de propostas")).fetchone():
        conn.execute("INSERT INTO prazos(compra_id, titulo, quando) VALUES (%s, %s, %s)",
                     (c["id"], "Fim do envio de propostas", c["encerramento"]))


@app.post("/compra/{cid:path}/julgamento")
def julgamento_salvar(req: Request, cid: str, modo: str = Form(""), grupos: str = Form(""),
                      u=Depends(usuario), conn=Depends(conexao)):
    _compra(conn, cid)
    modo = modo if modo in ("", "item", "grupo", "global") else ""
    julgamento.aplicar_manual(conn, cid, modo, grupos)
    if not modo:  # volta para a leitura automática agora mesmo
        c = conn.execute("SELECT link_origem, plataforma FROM compras WHERE id=%s", (cid,)).fetchone()
        try:
            julgamento.classificar(conn, cid, c[0], c[1])
        except Exception as ex:
            print("julgamento falhou", cid, ex)
    conn.commit()
    return RedirectResponse(f"/compra/{cid}#disputa", status_code=303)


@app.post("/compra/{cid:path}/anexo")
async def compra_anexo(req: Request, cid: str, arquivo: UploadFile = File(...), u=Depends(usuario), conn=Depends(conexao)):
    """O usuário anexa o TR/edital que tem a tabela dos lotes. Lê na hora; se for escaneado, o robô lê por OCR."""
    c = _compra(conn, cid)
    dados = await arquivo.read()
    if not dados or not (dados.startswith(b"%PDF") or dados.startswith(b"PK")):
        return RedirectResponse(f"/compra/{cid}?anexo=formato#disputa", status_code=303)
    conn.execute("INSERT INTO compra_anexos(compra_id, nome, dados) VALUES (%s,%s,%s)",
                 (cid, arquivo.filename or "arquivo.pdf", dados))
    conn.commit()
    manual = conn.execute("SELECT julgamento_manual FROM compras WHERE id=%s", (cid,)).fetchone()[0]
    if not manual:
        try:
            julgamento.classificar(conn, cid, c.get("link"), c.get("plataforma"))
        except Exception as ex:
            print("julgamento falhou", cid, ex)
            conn.rollback()
        conn.commit()
    lidos = conn.execute("SELECT count(*) FROM compra_itens WHERE compra_id=%s AND grupo IS NOT NULL", (cid,)).fetchone()[0]
    return RedirectResponse(f"/compra/{cid}?anexo={'ok' if lidos else 'ocr'}#disputa", status_code=303)


@app.post("/compra/{cid:path}/acompanhar")
def acompanhar(req: Request, cid: str, u=Depends(usuario), conn=Depends(conexao)):
    _garantir_acompanhamento(conn, _compra(conn, cid))
    # o que eu acompanho entra no raio-X: depois da disputa, o robô traz quem ganhou e por quanto
    conn.execute("INSERT INTO observadas(compra_id, motivo) VALUES (%s, 'acompanhando') ON CONFLICT DO NOTHING", (cid,))
    conn.commit()
    _ler_edital_agora(conn, cid)
    return voltar(req, f"/compra/{cid}")


@app.post("/compra/{cid:path}/participar")
async def participar(req: Request, cid: str, u=Depends(usuario), conn=Depends(conexao)):
    form = await req.form()
    escolhidos = sorted({int(x) for x in form.getlist("item") if str(x).isdigit()})
    if form.get("adicionar"):
        escolhidos = sorted(set(escolhidos) | {r[0] for r in conn.execute(
            "SELECT item_numero FROM participacao WHERE compra_id=%s", (cid,)).fetchall()})
    c = _compra(conn, cid)
    casados = _itens_casados(conn, cid)
    fechada = any(x in (c["disputa"] or "").lower() for x in ("sem disputa", "fechado"))
    conn.execute("DELETE FROM participacao WHERE compra_id=%s AND NOT (item_numero = ANY(%s))", (cid, escolhidos))
    for n in escolhidos:
        m = casados.get(n)
        ci = conn.execute("SELECT valor_unit_est FROM compra_itens WHERE compra_id=%s AND numero=%s", (cid, n)).fetchone()
        pv = float(ci[0]) if ci and ci[0] else None
        if m:
            # Disputa aberta: proposta inicial no teto e briga nos lances até o lance mínimo.
            # Sem disputa / fechada: a proposta já é o preço final, então vai no preço vencedor.
            ini = (m["alvo"] if fechada else pv) or pv
            ini = max(float(ini), float(m["pmin"] or 0)) if ini else None
            conn.execute("""INSERT INTO participacao(compra_id,item_numero,catalogo_id,cotacao_id,preco_inicial,lance_minimo,obs)
                            VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                         (cid, n, m["cat"], m["cotacao_id"], round(ini, 2) if ini else None,
                          round(float(m["pmin"]), 2) if m["pmin"] else None, m["produto"]))
        else:
            conn.execute("""INSERT INTO participacao(compra_id,item_numero,preco_inicial) VALUES (%s,%s,%s)
                            ON CONFLICT DO NOTHING""", (cid, n, round(pv, 2) if pv else None))
    if escolhidos:
        forns = conn.execute("""SELECT DISTINCT coalesce(f.nome, co.fornecedor_nome) FROM participacao p
                                LEFT JOIN cotacoes co ON co.id=p.cotacao_id LEFT JOIN fornecedores f ON f.id=co.fornecedor_id
                                WHERE p.compra_id=%s AND co.id IS NOT NULL""", (cid,)).fetchall()
        extra = [f"Confirmar preço, estoque e prazo com {f[0]} (mensagem pronta abaixo)" for f in forns if f[0]]
        extra += [f"Perguntar a tabela de frete até {c['municipio']}",
                  f"Conferir cadastro da LK na plataforma {c['plataforma']}",
                  "Preencher marca e modelo de cada item",
                  "Conferir no termo de referência a embalagem e a especificação de cada item escolhido",
                  "Cadastrar a proposta inicial na plataforma",
                  "Na disputa, não descer abaixo do lance mínimo de cada item",
                  "Se ganhar: preencher o preço final e enviar a proposta ajustada e os documentos pedidos pelo pregoeiro"]
        _garantir_acompanhamento(conn, c, extra)
    conn.commit()
    return RedirectResponse(f"/compra/{cid}#participacao", status_code=303)


def _valor(s):
    s = (s or "").strip().replace("R$", "").strip()
    if not s:
        return None
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


@app.post("/compra/{cid:path}/participacao")
async def participacao_salvar(req: Request, cid: str, u=Depends(usuario), conn=Depends(conexao)):
    form = await req.form()
    campos = {"ini": ("preco_inicial", _valor), "min": ("lance_minimo", _valor), "fin": ("preco_final", _valor),
              "marca": ("marca", lambda v: (v or "").strip() or None), "modelo": ("modelo", lambda v: (v or "").strip() or None)}
    for (n,) in conn.execute("SELECT item_numero FROM participacao WHERE compra_id=%s", (cid,)).fetchall():
        for k, (col, conv) in campos.items():
            if f"{k}_{n}" in form:
                conn.execute(f"UPDATE participacao SET {col}=%s WHERE compra_id=%s AND item_numero=%s",
                             (conv(form.get(f"{k}_{n}")), cid, n))
    conn.commit()
    return RedirectResponse(f"/compra/{cid}#participacao", status_code=303)


def _numero(s):
    """'1.500', '1.500,50', '1500.5' e 'R$ 300' viram número; vazio ou texto viram None."""
    s = re.sub(r"[R$%\s]", "", s or "")
    if "," in s or re.fullmatch(r"\d{1,3}(\.\d{3})+", s):
        s = s.replace(".", "").replace(",", ".")
    return float(s) if re.fullmatch(r"\d+(\.\d+)?", s) else None


@app.post("/compra/{cid:path}/conta")
async def conta_salvar(req: Request, cid: str, u=Depends(usuario), conn=Depends(conexao)):
    """As premissas do preço mínimo desta licitação (quadro "Como vencer")."""
    _compra(conn, cid)
    form = await req.form()
    valores = {} if form.get("voltar") else {k: _numero(form.get(k)) for k in [x[0] for x in vencer.CAMPOS] + ["teto"]}
    vencer.salvar(conn, cid, valores, padrao=bool(form.get("padrao")) and not form.get("voltar"))
    conn.commit()
    return RedirectResponse(f"/compra/{cid}#vencer", status_code=303)


@app.post("/compra/{cid:path}/perguntei")
def perguntei(cid: str, desfazer: str = Form(""), u=Depends(usuario), conn=Depends(conexao)):
    _compra(conn, cid)
    vencer.perguntei(conn, cid, not desfazer)
    conn.commit()
    return RedirectResponse(f"/compra/{cid}#perguntar", status_code=303)


@app.post("/compra/{cid:path}/resposta-vista")
def resposta_vista(cid: str, u=Depends(usuario), conn=Depends(conexao)):
    _compra(conn, cid)
    respostas.visto(conn, cid)
    conn.commit()
    return RedirectResponse(f"/compra/{cid}#perguntar", status_code=303)


@app.post("/compra/{cid:path}/desacompanhar")
def desacompanhar(req: Request, cid: str, u=Depends(usuario), conn=Depends(conexao)):
    """Tira a licitação das Etapas (o contrário de Acompanhar): some a fase, o checklist e os prazos dela,
    e ela volta a aparecer no radar com o botão Acompanhar."""
    if etapas.contrato_de(conn, cid):
        raise HTTPException(409, "Esta licitação tem contrato registrado: apague o contrato antes")
    conn.execute("DELETE FROM prazos WHERE compra_id=%s", (cid,))
    conn.execute("DELETE FROM acompanhamento WHERE compra_id=%s", (cid,))
    conn.execute("DELETE FROM observadas WHERE compra_id=%s AND motivo='acompanhando' AND status='aguardando'", (cid,))
    conn.commit()
    return RedirectResponse("/etapas", status_code=303)


def _de_volta(destino, padrao):
    """Volta para as Etapas quando a ação veio de lá; senão, para a página da licitação."""
    return RedirectResponse(destino if destino.startswith("/etapas") else padrao, status_code=303)


@app.post("/compra/{cid:path}/salvar")
def salvar_acomp(req: Request, cid: str, fase: str = Form(...), notas: str = Form(""), valor_proposta: str | None = Form(None),
                 volta: str = Form(""), u=Depends(usuario), conn=Depends(conexao)):
    conn.execute("UPDATE acompanhamento SET fase=%s, notas=%s, atualizado=now() WHERE compra_id=%s", (fase, notas, cid))
    if valor_proposta is not None:
        conn.execute("UPDATE acompanhamento SET valor_proposta=%s WHERE compra_id=%s", (_valor(valor_proposta), cid))
    conn.commit()
    return _de_volta(volta, f"/compra/{cid}")


@app.post("/compra/{cid:path}/fase")
def mudar_fase(req: Request, cid: str, fase: str = Form(...), volta: str = Form(""), u=Depends(usuario), conn=Depends(conexao)):
    if fase in FASE_NOME:
        conn.execute("UPDATE acompanhamento SET fase=%s, atualizado=now() WHERE compra_id=%s", (fase, cid))
        conn.commit()
    return _de_volta(volta, f"/compra/{cid}")


@app.post("/compra/{cid:path}/checklist")
def checklist(req: Request, cid: str, i: int = Form(-1), novo: str = Form(""), remover: int = Form(-1),
              volta: str = Form(""), u=Depends(usuario), conn=Depends(conexao)):
    r = conn.execute("SELECT checklist FROM acompanhamento WHERE compra_id=%s", (cid,)).fetchone()
    lista = list(r[0] or []) if r else []
    if 0 <= i < len(lista):
        lista[i]["ok"] = not lista[i].get("ok")
    if 0 <= remover < len(lista):
        lista.pop(remover)
    if novo.strip():
        lista.append({"t": novo.strip(), "ok": False})
    conn.execute("UPDATE acompanhamento SET checklist=%s::jsonb, atualizado=now() WHERE compra_id=%s",
                 (json.dumps(lista, ensure_ascii=False), cid))
    conn.commit()
    return _de_volta(volta, f"/compra/{cid}#checklist")


@app.post("/compra/{cid:path}/prazo")
def novo_prazo(req: Request, cid: str, titulo: str = Form(...), quando: str = Form(...), volta: str = Form(""),
               u=Depends(usuario), conn=Depends(conexao)):
    conn.execute("INSERT INTO prazos(compra_id, titulo, quando) VALUES (%s,%s,%s)",
                 (cid, titulo.strip(), datetime.fromisoformat(quando)))
    conn.commit()
    return _de_volta(volta, f"/compra/{cid}#prazos")


@app.post("/prazo/{pid}/feito")
def prazo_feito(req: Request, pid: int, u=Depends(usuario), conn=Depends(conexao)):
    conn.execute("UPDATE prazos SET feito = NOT feito WHERE id=%s", (pid,))
    conn.commit()
    return voltar(req)


@app.post("/compra/{cid:path}/descartar")
def descartar(req: Request, cid: str, motivo: str = Form(""), outro: str = Form(""), u=Depends(usuario), conn=Depends(conexao)):
    """Descartar (com o motivo) / voltar ao radar, na página da licitação."""
    _por_no_lugar(conn, cid, "radar" if _compra(conn, cid)["descartada"] else "descartadas", outro.strip() or motivo)
    return voltar(req)


@app.post("/compra/{cid:path}/selecionar")
def selecionar(req: Request, cid: str, u=Depends(usuario), conn=Depends(conexao)):
    """Selecionar / tirar das selecionadas, na página da licitação: o mesmo que a caixinha da lista."""
    c = _compra(conn, cid)
    principal = c["duplicata_de"] or cid   # a lista só mostra a principal; as cópias vão junto
    lugar = "radar" if c["selecionada"] else "selecionadas"
    _por_no_lugar(conn, principal, lugar)
    if lugar == "selecionadas":
        _ler_edital_agora(conn, principal)
    return voltar(req, f"/compra/{cid}")


LUGARES = ("radar", "selecionadas", "descartadas")
MOTIVO_INICIAL = "Exige presença física"   # os outros aparecem conforme ele usa


def _motivos(conn):
    """[(motivo, vezes)] de descarte já usados, do mais usado para o menos; viram botões prontos no X."""
    usados = conn.execute("""SELECT motivo_descarte, count(*) FROM compras WHERE descartada AND duplicata_de IS NULL
                             AND motivo_descarte IS NOT NULL GROUP BY 1 ORDER BY 2 DESC, 1""").fetchall()
    return usados + ([] if any(norm(m) == norm(MOTIVO_INICIAL) for m, _ in usados) else [(MOTIVO_INICIAL, 0)])


def _motivo_igual(texto, usados):
    """"presenca fisica" e "Presença física" são o mesmo motivo: fica a escrita que já existe."""
    texto = re.sub(r"\s+", " ", texto or "").strip()[:80]
    return next((m for m, _ in usados if norm(m) == norm(texto)), texto[:1].upper() + texto[1:]) or None


def _ler_edital_agora(conn, cid):
    """Selecionou uma que ainda não foi lida: o robô do GitHub lê só ela já, sem esperar a rodada do coletor."""
    if conn.execute("SELECT 1 FROM exigencias_lidas WHERE compra_id=%s", (cid,)).fetchone():
        return
    threading.Thread(target=_pedir_ao_github, args=("exigencias.yml", {"id": cid}), daemon=True).start()


def _por_no_lugar(conn, cid, lugar, motivo=""):
    """Onde a licitação aparece: na primeira visão, em Selecionadas ou no fim da lista (descartada). Vale para as cópias dela no PNCP."""
    conn.execute("UPDATE compras SET descartada=%s, selecionada=%s, motivo_descarte=%s WHERE id=%s OR duplicata_de=%s",
                 (lugar == "descartadas", lugar == "selecionadas",
                  _motivo_igual(motivo, _motivos(conn)) if lugar == "descartadas" else None, cid, cid))
    conn.commit()


@app.post("/compra/{cid:path}/lugar")
def mudar_lugar(cid: str, lugar: str = Form(...), motivo: str = Form(""), u=Depends(usuario), conn=Depends(conexao)):
    """Caixinha e X das Oportunidades (static/mapa.js)."""
    if lugar not in LUGARES:
        raise HTTPException(400, "Lugar desconhecido")
    _compra(conn, cid)
    _por_no_lugar(conn, cid, lugar, motivo)
    if lugar == "selecionadas":
        _ler_edital_agora(conn, cid)
    return Response(status_code=204)


@app.post("/compra/{cid:path}/pendencia")
def marcar_pendencia(cid: str, texto: str = Form(...), feita: str = Form(""), u=Depends(usuario), conn=Depends(conexao)):
    """Caixinha de cada pendência no quadro da direita. Devolve a seção em que a licitação ficou."""
    if not triagem.marcar(conn, cid, texto, feita == "sim"):
        raise HTTPException(404, "Pendência não encontrada")
    conn.commit()
    t = triagem.ler(conn, [cid])[cid]
    return dict(secao=t["secao"], linha=t["linha"], obra=t["obra"], obra_txt=t["obra_txt"])


@app.post("/compra/{cid:path}/obra-vista")
def obra_vista(cid: str, u=Depends(usuario), conn=Depends(conexao)):
    """ "Ok, vi" no aviso de construção pronta."""
    _compra(conn, cid)
    triagem.vista(conn, cid)
    conn.commit()
    return RedirectResponse("/", status_code=303)


@app.post("/compra/{cid:path}/nota")
def nota_orgao(req: Request, cid: str, texto: str = Form(...), u=Depends(usuario), conn=Depends(conexao)):
    c = _compra(conn, cid)
    conn.execute("INSERT INTO conhecimento(tema, texto, fonte) VALUES (%s,%s,%s)",
                 (f"orgao:{c['orgao']}", texto.strip(), f"licitação {c['numero'] or ''} ({c['municipio']})"))
    conn.commit()
    return RedirectResponse(f"/compra/{cid}#notas", status_code=303)


# ------------------------------------------------------------------ arquivos gerados
def _dados_doc(conn, cid):
    c = _compra(conn, cid)
    part = _participacao(conn, cid)
    if not part:
        raise HTTPException(400, "Escolha os itens antes de gerar a proposta.")
    return c, part, db.cfg(conn)


def _nome_arq(c, tipo, ext):
    base = re.sub(r"[^A-Za-z0-9]+", "_", f"{tipo}_{c['municipio']}_{c['numero'] or c['seq']}_{c['ano']}")
    return f"{base}.{ext}"


def _baixar(conteudo, nome, mime):
    return Response(conteudo, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{nome}"'})


DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@app.get("/gerar/proposta")
def gerar_proposta(c: str, u=Depends(usuario), conn=Depends(conexao)):
    compra_, part, cfg = _dados_doc(conn, c)
    return _baixar(documentos.proposta(compra_, part, cfg), _nome_arq(compra_, "Proposta_LCC", "docx"), DOCX)


@app.get("/gerar/declaracoes")
def gerar_declaracoes(c: str, u=Depends(usuario), conn=Depends(conexao)):
    compra_, part, cfg = _dados_doc(conn, c)
    return _baixar(documentos.declaracoes(compra_, cfg), _nome_arq(compra_, "Declaracoes_LCC", "docx"), DOCX)


@app.get("/gerar/pacote")
def gerar_pacote(c: str, u=Depends(usuario), conn=Depends(conexao)):
    compra_, part, cfg = _dados_doc(conn, c)
    docs = conn.execute("SELECT nome, validade, arquivo, arquivo_nome FROM documentos WHERE arquivo IS NOT NULL ORDER BY ordem, id").fetchall()
    z = documentos.pacote(compra_, part, cfg, docs, (compra_["encerramento"] or db.agora()).date(),
                          _nome_arq(compra_, "Proposta_LCC", "docx"), _nome_arq(compra_, "Declaracoes_LCC", "docx"))
    return _baixar(z, _nome_arq(compra_, "Pacote_LCC", "zip"), "application/zip")


# ------------------------------------------------------------------ proposta: montar, conferir, aprovar e enviar
def _proposta(conn, cid):
    """(licitação, itens, config, proposta.montar) da página da proposta."""
    c, cfg = _compra(conn, cid), db.cfg(conn)
    itens = conn.execute("""SELECT numero, descricao, quantidade, unidade, valor_unit_est, valor_total FROM compra_itens
                            WHERE compra_id=%s ORDER BY numero""", (cid,)).fetchall()
    if not itens:
        raise HTTPException(409, "O PNCP ainda não mandou os itens desta licitação.")
    lida, exige = habilitacao.lidas(conn, [cid]).get(cid, (None, {}))
    hab = habilitacao.situacao(lida, exige, c.get("valor"), habilitacao.empresa(conn))
    _marcar_lcc(conn, [c])
    ex = exigencias.resumo(conn, [cid]).get(cid)
    ven = vencer.montar(conn, c, cfg, " | ".join(i[1] or "" for i in itens), hab, ex, c["lcc"]["modulos"])
    return c, itens, cfg, proposta.montar(conn, c, cfg, itens, ven, hab, ex), ex


def _na_proposta(cid, aviso="", parte=""):
    return RedirectResponse(f"/proposta?c={cid}" + (f"&aviso={aviso}" if aviso else "") + (f"#{parte}" if parte else ""), status_code=303)


@app.get("/proposta", response_class=HTMLResponse)
def proposta_pagina(req: Request, c: str, aviso: str = "", u=Depends(usuario), conn=Depends(conexao)):
    compra_, itens, cfg, p, ex = _proposta(conn, c)
    arqs = proposta.arquivos(compra_, itens, p["lista_precos"], p["d"], cfg, p["canal"]) if p["total"] else []
    return render(req, "proposta.html", c=compra_, itens=itens, pr=p, ex=ex, arqs=arqs, impede=proposta.impede(p), aviso=aviso, agora=db.agora(),
                  assinados=proposta.assinados(conn, c, p["marca"]), email_ligado=proposta.email_ligado())


@app.post("/proposta/salvar")
async def proposta_salvar(req: Request, c: str, u=Depends(usuario), conn=Depends(conexao)):
    """Guarda os preços e o que foi conferido. Com o botão Aprovar, aprova se nada impedir."""
    form = await req.form()
    _, itens, _, antes, _ = _proposta(conn, c)
    if antes["g"]["enviada_em"]:
        raise HTTPException(409, "Esta proposta já foi enviada.")
    precos = [dict(n=i[0], ini=_numero(form.get(f"ini_{i[0]}")), min=_numero(form.get(f"min_{i[0]}"))) for i in itens]
    proposta.salvar(conn, c, precos, set(form.getlist("ok")), (form.get("para") or "").strip().lower(), bool(form.get("hab_ok")))
    aviso = "salva"
    if form.get("aprovar"):
        p = _proposta(conn, c)[3]
        # o que você viu na tela tem de ser o que está sendo aprovado: preço e e-mail você acabou de mandar, o resto vem do edital
        mudou = form.get("edital") != p["edital"]
        if mudou or proposta.impede(p):
            aviso = "mudou" if mudou else "falta"
        else:
            proposta.aprovar(conn, c, p)
            aviso = "aprovada"
    conn.commit()
    return _na_proposta(c, aviso, "aprovar" if aviso in ("falta", "mudou") else "enviar" if aviso == "aprovada" else "precos")


@app.get("/proposta/arquivo")
def proposta_arquivo(c: str, chave: str, tipo: str = "pdf", u=Depends(usuario), conn=Depends(conexao)):
    compra_, itens, cfg, p, _ = _proposta(conn, c)
    if chave in (ass := proposta.assinados(conn, c, p["marca"])) and tipo == "pdf":
        return _baixar(ass[chave], _nome_arq(compra_, "Assinado_" + chave, "pdf"), "application/pdf")
    a = next((a for a in proposta.arquivos(compra_, itens, p["lista_precos"], p["d"], cfg, p["canal"]) if a["chave"] == chave), None)
    if not a:
        raise HTTPException(404)
    nome = norm(a["nome"]).title().replace(" ", "_")[:50] + "_LCC"
    return _baixar(proposta.pdf(a["docx"]), _nome_arq(compra_, nome, "pdf"), "application/pdf") if tipo == "pdf" else _baixar(a["docx"], _nome_arq(compra_, nome, "docx"), DOCX)


@app.post("/proposta/assinado")
async def proposta_assinado(req: Request, c: str, u=Depends(usuario), conn=Depends(conexao)):
    """O PDF assinado no gov.br entra no lugar do gerado, só para a versão aprovada."""
    form = await req.form()
    _, _, _, p, _ = _proposta(conn, c)
    if not p["aprovada"] or p["g"]["enviada_em"]:
        raise HTTPException(409, "Só dá para trocar os arquivos de uma proposta aprovada e ainda não enviada.")
    arq = form.get("arquivo")
    dados = await arq.read() if arq is not None and getattr(arq, "filename", "") else b""
    if not dados.startswith(b"%PDF") or len(dados) > MAX_ARQ:
        raise HTTPException(400, "Envie um PDF de até 8 MB.")
    conn.execute("""INSERT INTO proposta_assinados (compra_id, chave, marca, dados) VALUES (%s,%s,%s,%s)
                    ON CONFLICT (compra_id, chave) DO UPDATE SET marca=excluded.marca, dados=excluded.dados, criado=now()""",
                 (c, str(form.get("chave") or ""), p["marca"], dados))
    conn.commit()
    return _na_proposta(c, "", "enviar")


def _proposta_enviada(conn, cid, total):
    """A licitação passa para "proposta enviada" nas Etapas."""
    _garantir_acompanhamento(conn, _compra(conn, cid))
    conn.execute("INSERT INTO observadas(compra_id, motivo) VALUES (%s, 'acompanhando') ON CONFLICT DO NOTHING", (cid,))
    conn.execute("UPDATE acompanhamento SET fase='proposta', valor_proposta=%s, atualizado=now() WHERE compra_id=%s", (total, cid))
    conn.execute("UPDATE prazos SET feito=true WHERE compra_id=%s AND titulo='Fim do envio de propostas'", (cid,))


def _pode_enviar(p, marca):
    if p["g"]["enviada_em"]:
        raise HTTPException(409, "Esta proposta já foi enviada.")
    if not p["aprovada"] or marca != p["marca"]:
        raise HTTPException(409, "Alguma coisa mudou depois da aprovação. Confira e aprove de novo.")
    if (porque := proposta.impede(p)):   # certidão que venceu ou prazo que acabou depois da aprovação
        raise HTTPException(409, ". ".join(porque) + ".")


@app.post("/proposta/email")
def proposta_email(c: str, marca: str = Form(...), u=Depends(usuario), conn=Depends(conexao)):
    """Manda a proposta aprovada para o e-mail do órgão. Uma vez só."""
    compra_, itens, cfg, p, _ = _proposta(conn, c)
    _pode_enviar(p, marca)
    if p["canal"] != "email" or not proposta.email_ligado():
        raise HTTPException(409, "O envio por e-mail não está ligado para esta licitação.")
    ass, anexos = proposta.assinados(conn, c, p["marca"]), []
    for a in proposta.arquivos(compra_, itens, p["lista_precos"], p["d"], cfg, p["canal"]):
        if a["faltas"] and a["chave"] not in ass:
            raise HTTPException(409, f"{a['nome']}: falta preencher {', '.join(a['faltas'])}.")
        anexos.append((a["nome"] + ".pdf", ass.get(a["chave"]) or proposta.pdf(a["docx"])))
    if p["d"].get("docs_junto"):
        for nome, validade, dados, arq in conn.execute("SELECT nome, validade, arquivo, arquivo_nome FROM documentos WHERE arquivo IS NOT NULL ORDER BY ordem, id").fetchall():
            if not validade or validade >= (compra_["encerramento"] or db.agora()).date():
                anexos.append((re.sub(r"[/\\]", "-", nome) + "." + (arq or "x.pdf").rsplit(".", 1)[-1], bytes(dados)))
    if sum(len(b) for _, b in anexos) > 17 * 1024 * 1024:
        raise HTTPException(409, "Os anexos passam de 17 MB, o limite do e-mail.")
    msg = proposta.mensagem(compra_, p, cfg.get("empresa") or {}, anexos, os.environ["EMAIL_USUARIO"])
    if not proposta.reservar(conn, c, p["marca"], "email", p["total"], f"Para {p['para']}, mensagem {msg['Message-ID']}"):
        raise HTTPException(409, "Esta proposta já foi enviada.")
    conn.commit()
    try:
        proposta.despachar(msg)
    except Exception as ex:  # noqa: BLE001
        print("envio da proposta falhou", c, repr(ex), flush=True)
        proposta.soltar(conn, c)
        conn.commit()
        return _na_proposta(c, "falhou", "enviar")
    _proposta_enviada(conn, c, p["total"])
    conn.commit()
    return _na_proposta(c, "enviada", "enviar")


@app.post("/proposta/enviei")
def proposta_enviei(c: str, marca: str = Form(...), comprovante: str = Form(""), u=Depends(usuario), conn=Depends(conexao)):
    """Você enviou no portal (ou pelo seu e-mail) a proposta aprovada."""
    _, _, _, p, _ = _proposta(conn, c)
    _pode_enviar(p, marca)
    if proposta.reservar(conn, c, p["marca"], "portal" if p["canal"] == "portal" else "fora", p["total"], comprovante.strip()[:300] or None):
        _proposta_enviada(conn, c, p["total"])
    conn.commit()
    return _na_proposta(c, "enviada", "enviar")


@app.post("/proposta/nao-enviei")
def proposta_nao_enviei(c: str, u=Depends(usuario), conn=Depends(conexao)):
    """Clicou em "já enviei" por engano. O e-mail que saiu daqui não volta."""
    _, _, _, p, _ = _proposta(conn, c)
    if p["g"]["enviada_como"] == "email":
        raise HTTPException(409, "Esta proposta saiu por e-mail: não dá para desfazer.")
    proposta.soltar(conn, c)
    conn.execute("UPDATE acompanhamento SET fase='interesse', atualizado=now() WHERE compra_id=%s AND fase='proposta'", (c,))
    conn.execute("UPDATE prazos SET feito=false WHERE compra_id=%s AND titulo='Fim do envio de propostas'", (c,))
    conn.commit()
    return _na_proposta(c, "", "enviar")


# ------------------------------------------------------------------ acompanhamento
@app.get("/acompanhamento")
def acompanhamento_antigo(id: str = "", u=Depends(usuario)):
    from urllib.parse import quote
    return RedirectResponse("/etapas" + (f"?id={quote(id, safe='')}" if id else ""), status_code=303)


@app.get("/etapas", response_class=HTMLResponse)
def etapas_pagina(req: Request, e: str = "", id: str = "", u=Depends(usuario), conn=Depends(conexao)):
    """As nove etapas, do rastrear ao receber, com quantas licitações estão em cada uma e o que depende de você."""
    agora, cfg = db.agora(), db.cfg(conn)
    todas = etapas.ler(conn, agora)
    if etapas.registrar(conn, todas, agora):
        etapas.fechar_pagas(conn, todas)
        conn.commit()
    por = {k: [x for x in todas if x["etapa"] == k] for k in etapas.NOME}
    vivas = [x for x in todas if x["etapa"] in etapas.ORDEM]
    e = e if e in etapas.NOME and e not in ("rastrear", "filtrar") else ""
    lista = por[e] if e else vivas
    sel = next((x for x in todas if x["id"] == id), None) or (lista[0] if lista else None)
    no_radar = sum(1 for o in _servicos(conn, cfg, agora, [servicos.SISTEMAS], raio="0") if o["lugar"] == "radar" and not o["fase"])
    rastreadas = conn.execute("""SELECT count(*) FROM compras c WHERE c.encerramento > %s AND c.duplicata_de IS NULL
                                 AND coalesce(c.uf, 'CE') = ANY(%s)""", (agora, estados.marcados(cfg))).fetchone()[0]
    if sel:
        sel.update(_detalhe_etapa(conn, sel["id"], cfg))
    receber = sum(float(n["valor"]) for x in todas for n in x["notas"] if not n["recebida_em"])
    recebido = sum(float(n["valor"]) for x in todas for n in x["notas"] if n["recebida_em"])
    return render(req, "etapas.html", etapas=etapas.ETAPAS, fim=etapas.FIM, nomes=etapas.NOME, por=por, vivas=vivas, lista=lista,
                  sel=sel, e=e, agora=agora, hoje=agora.date(), rastreadas=rastreadas, no_radar=no_radar, coleta=_saude_cache(),
                  n_voce=sum(1 for x in vivas if x["voce"]), receber=receber, recebido=recebido, na_disputa=etapas._NA_DISPUTA,
                  ganhou=etapas._GANHOU)


def _detalhe_etapa(conn, cid, cfg):
    """O que só o quadro da licitação aberta mostra: tarefas, prazos, anotações e a sugestão de contrato."""
    a = conn.execute("SELECT checklist, notas, valor_proposta FROM acompanhamento WHERE compra_id=%s", (cid,)).fetchone()
    prazos = [dict(id=i, titulo=t, quando=q, feito=f) for i, t, q, f in conn.execute(
        "SELECT id, titulo, quando, feito FROM prazos WHERE compra_id=%s ORDER BY quando", (cid,)).fetchall()]
    c = _compra(conn, cid)
    prazos = _sem_prazo_velho(c, prazos, lambda p: p["titulo"])
    cnpj = re.sub(r"\D", "", (cfg.get("empresa") or {}).get("cnpj") or "")
    ganho = conn.execute("""SELECT sum(valor_unit * quantidade) FROM resultados_item WHERE compra_id=%s
                            AND regexp_replace(cnpj, '\D', '', 'g') = %s AND coalesce(situacao, '') NOT ILIKE 'cancel%%'""",
                         (cid, cnpj)).fetchone()[0] if cnpj else None
    return dict(km=_distancias(conn, cfg).get(c["ibge"]), checklist=list(a[0] or []) if a else [], anotacoes=a[1] if a else None, proposta=a[2] if a else None, prazos=prazos,
                link=c["link"], total=ganho or (a[2] if a else None), meses=c["valor_edital_meses"] or 12)


@app.get("/equipe", response_class=HTMLResponse)
def equipe_pagina(req: Request, u=Depends(usuario), conn=Depends(conexao)):
    """Os agentes por área, com qual deles está cada licitação e a fila única do que depende de você."""
    return render(req, "equipe.html", d=equipe.ler(conn, db.agora(), (_saude_cache() or {}).get("nivel")), estados=equipe.ESTADOS)


@app.get("/ganhas", response_class=HTMLResponse)
def ganhas_pagina(req: Request, de: str = "", u=Depends(usuario), conn=Depends(conexao)):
    """Os contratos que a LCC ganhou: previsto e recebido mês a mês, nota e pagamento de cada um."""
    try:
        ini = date.fromisoformat(de + "-01")
        if not 2020 <= ini.year <= 2100:
            raise ValueError
    except ValueError:
        ini = None
    d = ganhas.ler(conn, ini)
    ini, prox = d["linhas"][0]["mes"], etapas.soma_meses(d["linhas"][0]["mes"], ganhas.JANELA)
    return render(req, "ganhas.html", d=d, antes=etapas.soma_meses(ini, -ganhas.JANELA) if d["primeiro"] < ini else None,
                  depois=prox if d["ultimo"] >= prox else None)


@app.get("/calendario", response_class=HTMLResponse)
def calendario_pagina(req: Request, m: str = "", u=Depends(usuario), conn=Depends(conexao)):
    """Os prazos das licitações acompanhadas e a validade das certidões, no mês e em lista."""
    agora = db.agora()
    hoje = agora.date()
    com, sem, lista = calendario.ler(conn, agora)
    evs = sorted(com + calendario.certidoes(conn, hoje), key=lambda v: v["quando"])
    for v in evs:
        v["falta"] = calendario.quando_txt(v, agora)
    pend = [v for v in evs if not v["feito"] and (v["cobra"] or not v["passou"])]
    try:
        ini = date.fromisoformat(m + "-01")
        if not 2000 <= ini.year <= 2100:
            raise ValueError
    except ValueError:   # sem mês escolhido: o do próximo prazo, para não abrir uma folha vazia
        prox = next((v["quando"].date() for v in pend if v["quando"].date() >= hoje), hoje)
        ini = prox.replace(day=1)
    passaram = [v for v in evs if v["passou"] and not v["feito"] and not v["cobra"] and not v["se_ganhar"]]
    feitos = [v for v in evs if v["feito"]]
    perto = [v for v in pend if (v["quando"].date() - hoje).days <= 30]
    decididas = {x["id"] for x in lista if x["fase"]}
    sem = [dict(titulo=x["titulo"], quem=x["quem"], id=x["id"], evs=[v for v in sem if v["compra_id"] == x["id"]]) for x in lista if x["id"] in decididas]
    return render(req, "calendario.html", semanas=calendario.mes(ini.year, ini.month, evs, hoje), nomes_dia=calendario.SEMANA,
                  mes=f"{calendario.MESES[ini.month - 1]} de {ini.year}", antes=etapas.soma_meses(ini, -1), depois=etapas.soma_meses(ini, 1),
                  neste=hoje.replace(day=1) == ini, perto=perto, depois_30=[v for v in pend if v not in perto], sem=[g for g in sem if g["evs"]], passaram=passaram, feitos=feitos,
                  vazio=not lista, hoje=hoje, agora=agora, meses3=[x[:3] for x in calendario.MESES])


@app.post("/calendario/feito")
def calendario_feito(compra_id: str = Form(""), chave: str = Form(...), dia: date = Form(...), feito: str = Form(""),
                     u=Depends(usuario), conn=Depends(conexao)):
    """O check de um item do calendário. Grava onde aquilo já é guardado, para as Etapas acompanharem."""
    agora, sim = db.agora(), feito == "sim"
    evs = calendario.ler(conn, agora)[0] if compra_id else calendario.certidoes(conn, agora.date())
    v = next((v for v in evs if (v["compra_id"] or "") == compra_id and v["chave"] == chave and v["quando"].date() == dia), None)
    if not v or not v["marca"]:
        raise HTTPException(409, "Este item mudou. Atualize a página.")
    if v["feito"] != sim:
        if v["marca"] == "proposta":
            etapa_mudar(compra_id, "proposta" if sim else "voltar", "", u, conn)
        elif v["marca"] == "receber":
            etapa_nota_mudar(compra_id, int(chave.split(":")[1]), "recebida" if sim else "aberta", "", u, conn)
        elif v["marca"] == "manual":
            conn.execute("UPDATE prazos SET feito=%s WHERE id=%s", (sim, v["prazo_id"]))
        elif v["marca"] == "marco":
            conn.execute("UPDATE calendario_marcos SET feito=%s WHERE compra_id=%s AND chave=%s", (sim, compra_id, chave))
        else:
            calendario.marcar(conn, v, sim)
        conn.commit()
    return Response(status_code=204)


@app.post("/compra/{cid:path}/marco")
def calendario_marco(cid: str, chave: str = Form(...), quando: str = Form(""), acao: str = Form("chamado"),
                     u=Depends(usuario), conn=Depends(conexao)):
    """O dia em que o órgão chamou (o prazo passa a ter data), feito, ou desfazer."""
    _compra(conn, cid)
    if chave not in calendario.CHAMADOS or acao not in ("chamado", "feito", "desfazer"):
        raise HTTPException(400, "Prazo desconhecido")
    if acao == "desfazer":
        conn.execute("DELETE FROM calendario_marcos WHERE compra_id=%s AND chave=%s", (cid, chave))
    elif acao == "feito":
        conn.execute("UPDATE calendario_marcos SET feito=true WHERE compra_id=%s AND chave=%s", (cid, chave))
    else:
        try:
            q = datetime.fromisoformat(quando).replace(tzinfo=None)
        except ValueError:
            raise HTTPException(422, "Data inválida")
        if q > db.agora():
            raise HTTPException(422, "Informe quando o órgão chamou, não uma data futura")
        conn.execute("""INSERT INTO calendario_marcos(compra_id, chave, quando) VALUES (%s,%s,%s)
                        ON CONFLICT (compra_id, chave) DO UPDATE SET quando=excluded.quando, feito=false""", (cid, chave, q))
    conn.commit()
    return RedirectResponse("/calendario", status_code=303)


def _nas_etapas(cid):
    from urllib.parse import quote
    return RedirectResponse(f"/etapas?id={quote(cid, safe='')}#sel", status_code=303)


# botão da tela -> fase guardada
_ACOES = {"proposta": "proposta", "ganhei": "homologada", "perdi": "perdida", "desistir": "desistiu", "voltar": "interesse"}


@app.post("/compra/{cid:path}/etapa")
def etapa_mudar(cid: str, acao: str = Form(...), valor: str = Form(""), u=Depends(usuario), conn=Depends(conexao)):
    if acao not in _ACOES:
        raise HTTPException(400, "Ação desconhecida")
    if etapas.contrato_de(conn, cid):
        raise HTTPException(409, "Já existe contrato registrado para esta licitação. Apague o contrato antes de voltar atrás.")
    _garantir_acompanhamento(conn, _compra(conn, cid))
    conn.execute("INSERT INTO observadas(compra_id, motivo) VALUES (%s, 'acompanhando') ON CONFLICT DO NOTHING", (cid,))
    conn.execute("UPDATE acompanhamento SET fase=%s, valor_proposta=coalesce(%s, valor_proposta), atualizado=now() WHERE compra_id=%s",
                 (_ACOES[acao], _reais(valor), cid))
    if acao == "proposta":   # proposta mandada: o alerta do fim do envio não faz mais sentido
        conn.execute("UPDATE prazos SET feito=true WHERE compra_id=%s AND titulo='Fim do envio de propostas'", (cid,))
    elif acao == "voltar":
        conn.execute("""UPDATE propostas SET enviada_em=NULL, enviada_como=NULL, total_enviado=NULL, comprovante=NULL
                        WHERE compra_id=%s AND enviada_como <> 'email'""", (cid,))
        conn.execute("UPDATE prazos SET feito=false WHERE compra_id=%s AND titulo='Fim do envio de propostas'", (cid,))
    conn.commit()
    return _nas_etapas(cid)


def _reais(s):
    """'3.100' e '3.100,00' = 3100."""
    s = (s or "").strip()
    return _valor(s.replace(".", "") if re.search(r"\.\d{3}$", s) else s)


@app.post("/compra/{cid:path}/contrato")
def etapa_contrato(cid: str, valor: str = Form(...), cobranca: str = Form("mensal"), inicio: date = Form(...),
                   meses: int = Form(12), dias: int = Form(30), u=Depends(usuario), conn=Depends(conexao)):
    v = _reais(valor)
    if not v or v <= 0 or cobranca not in ("mensal", "unica") or not 1 <= meses <= 120 or not 0 <= dias <= 365:
        raise HTTPException(422, "Confira o valor, os meses e os dias para pagar")
    if etapas.contrato_de(conn, cid):
        raise HTTPException(409, "Esta licitação já tem contrato registrado")
    c = _compra(conn, cid)
    fase = conn.execute("SELECT fase FROM acompanhamento WHERE compra_id=%s", (cid,)).fetchone()
    if not fase or fase[0] not in etapas._GANHOU:
        raise HTTPException(409, "Marque primeiro que você ganhou esta licitação")
    conn.execute("""INSERT INTO contratos(cliente, tipo, valor_mensal, inicio, fim, compra_id, cobranca, valor_nota, dias_pagamento)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                 (rotulos.orgao(c["orgao"], c["unidade"], c["municipio"], c["uf"]),
                  "dispensa" if tipo_compra(c["modalidade"]) == "dispensa" else "pregao",
                  round(v / meses, 2) if cobranca == "unica" else v, inicio,
                  etapas.soma_meses(inicio, meses) - timedelta(days=1), cid, cobranca, v, dias))
    conn.execute("UPDATE acompanhamento SET fase='empenho', atualizado=now() WHERE compra_id=%s", (cid,))
    conn.commit()
    return _nas_etapas(cid)


@app.post("/compra/{cid:path}/entregue")
def etapa_entregue(cid: str, quando: str = Form(""), u=Depends(usuario), conn=Depends(conexao)):
    """Com data: o sistema foi entregue e as notas passam a contar daí. Sem data: desfaz."""
    c = etapas.contrato_de(conn, cid)
    if not c:
        raise HTTPException(409, "Registre o contrato antes de marcar a entrega")
    try:
        dia = date.fromisoformat(quando) if quando else None
    except ValueError:
        raise HTTPException(422, "Data inválida")
    if dia and dia > db.agora().date():
        raise HTTPException(422, "A entrega não pode ser em data futura")
    if conn.execute("SELECT 1 FROM notas_fiscais WHERE contrato_id=%s", (c["id"],)).fetchone():
        raise HTTPException(409, "Já existe nota emitida: apague a nota antes de mudar a entrega")
    conn.execute("UPDATE contratos SET entregue_em=%s WHERE id=%s", (dia, c["id"]))
    conn.execute("UPDATE acompanhamento SET fase=%s, atualizado=now() WHERE compra_id=%s", ("entregue" if dia else "empenho", cid))
    conn.commit()
    return _nas_etapas(cid)


@app.post("/compra/{cid:path}/nota-fiscal")
def etapa_nota(cid: str, periodo: date = Form(...), numero: str = Form(...), valor: str = Form(...), emitida: date = Form(...),
               u=Depends(usuario), conn=Depends(conexao)):
    c, v = etapas.contrato_de(conn, cid), _reais(valor)
    if not c or not v or v <= 0 or not numero.strip():
        raise HTTPException(422, "Confira o número e o valor da nota")
    if periodo not in {p for p, _ in etapas.periodos(c, db.agora().date())}:
        raise HTTPException(422, "Período fora do contrato")
    conn.execute("""INSERT INTO notas_fiscais(contrato_id, periodo, numero, valor, emitida_em, vence_em) VALUES (%s,%s,%s,%s,%s,%s)
                    ON CONFLICT (contrato_id, periodo) DO NOTHING""",
                 (c["id"], periodo, numero.strip(), v, emitida, emitida + timedelta(days=c["dias_pagamento"])))
    conn.commit()
    return _nas_etapas(cid)


@app.post("/compra/{cid:path}/nota-fiscal/{nid}/{acao}")
def etapa_nota_mudar(cid: str, nid: int, acao: str, quando: str = Form(""), u=Depends(usuario), conn=Depends(conexao)):
    c = etapas.contrato_de(conn, cid)
    if not c or acao not in ("recebida", "aberta", "apagar"):
        raise HTTPException(404, "Nota não encontrada")
    if acao == "apagar":
        conn.execute("DELETE FROM notas_fiscais WHERE id=%s AND contrato_id=%s", (nid, c["id"]))
    else:
        try:
            dia = (date.fromisoformat(quando) if quando else db.agora().date()) if acao == "recebida" else None
        except ValueError:
            raise HTTPException(422, "Data inválida")
        conn.execute("UPDATE notas_fiscais SET recebida_em=%s WHERE id=%s AND contrato_id=%s", (dia, nid, c["id"]))
    # a conta reabriu: volta de "pago" para "entregue" (fechar_pagas marca de novo quando tudo for recebido)
    conn.execute("UPDATE acompanhamento SET fase='entregue', atualizado=now() WHERE compra_id=%s AND fase='pago'", (cid,))
    conn.commit()
    return _nas_etapas(cid)


# ------------------------------------------------------------------ catálogo
@app.get("/catalogo", response_class=HTMLResponse)
def catalogo(req: Request, q: str = "", u=Depends(usuario), conn=Depends(conexao)):
    from .normaliza import norm
    cfg = db.cfg(conn)
    termos = norm(q).split()
    itens = conn.execute("""
        SELECT ic.id, ic.nome, ic.grupo, ic.unidade, ic.ref_preco, ic.volume_mes, ic.ativo,
               (SELECT min(custo_unit) FROM cotacoes co WHERE co.item_id=ic.id AND co.ativo AND coalesce(co.atende,'sim')<>'nao') melhor,
               (SELECT count(*) FROM cotacoes co WHERE co.item_id=ic.id AND co.ativo) ncot,
               (SELECT count(DISTINCT m.compra_id) FROM matches m JOIN compras c ON c.id=m.compra_id
                 WHERE m.catalogo_id=ic.id AND c.encerramento > now() AT TIME ZONE 'America/Fortaleza') abertas
        FROM itens_catalogo ic ORDER BY ic.grupo, ic.nome""").fetchall()
    refs = {r[0]: (float(r[1]), r[2]) for r in conn.execute(
        "SELECT catalogo_id, mediana, n FROM refs WHERE grupo='todos' AND mediana IS NOT NULL").fetchall()}
    grupos = {}
    for r in itens:
        d = dict(zip(["id", "nome", "grupo", "unidade", "ref", "vol", "ativo", "melhor", "ncot", "abertas"], r))
        if d["id"] in refs:
            d["ref"], d["ref_n"] = refs[d["id"]]
        d["margem"] = match.conta(float(d["melhor"]), float(d["ref"]), cfg)[1] if d["ref"] and d["melhor"] is not None else None
        d["busca"] = norm(d["nome"])
        if termos and not all(t in d["busca"] for t in termos):
            continue
        grupos.setdefault(d["grupo"] or "Outros", []).append(d)
    orcs = conn.execute("SELECT id, fornecedor_nome, numero, data, validade, pagamento, obs, frete_tabela FROM orcamentos ORDER BY data DESC NULLS LAST").fetchall()
    return render(req, "catalogo.html", grupos=grupos, orcs=orcs, cfg=cfg, q=q,
                  n_itens=sum(len(v) for v in grupos.values()))


@app.get("/catalogo/item/{iid}", response_class=HTMLResponse)
def item(req: Request, iid: str, u=Depends(usuario), conn=Depends(conexao)):
    r = conn.execute("""SELECT id, nome, grupo, spec, unidade, ref_preco, ref_p25, ref_estimado, volume_mes, termos, excluir,
                        base_qtd, base_un, pack_exato, ativo FROM itens_catalogo WHERE id=%s""", (iid,)).fetchone()
    if not r:
        raise HTTPException(404)
    it = dict(zip(["id", "nome", "grupo", "spec", "unidade", "ref", "p25", "est", "vol", "termos", "excluir", "base_qtd",
                   "base_un", "pack_exato", "ativo"], r))
    est = tabelas.estoques(conn)
    cots = [r + ((est[r[0]][0] / est[r[0]][1]) if r[0] in est and est[r[0]][1] else None,)
            for r in conn.execute("""SELECT id, fornecedor_nome, data, produto_cotado, preco_cotado_txt, custo_unit, atende, obs, ativo,
                                     link, cod_fornecedor FROM cotacoes WHERE item_id=%s ORDER BY ativo DESC, custo_unit""",
                                  (iid,)).fetchall()]
    abertas = conn.execute("""SELECT c.id, c.municipio, c.orgao, c.encerramento, ci.descricao, ci.quantidade, ci.unidade,
                              m.preco_alvo, m.margem_ref, m.confianca FROM matches m
                              JOIN compras c ON c.id=m.compra_id JOIN compra_itens ci ON ci.compra_id=m.compra_id AND ci.numero=m.item_numero
                              WHERE m.catalogo_id=%s AND c.encerramento > %s ORDER BY m.margem_ref DESC NULLS LAST LIMIT 40""",
                           (iid, db.agora())).fetchall()
    notas = conn.execute("SELECT texto, fonte FROM conhecimento WHERE tema=%s ORDER BY id", (f"item:{iid}",)).fetchall()
    refs = conn.execute("SELECT grupo, mediana, p25, p75, n, fonte, atualizado FROM refs WHERE catalogo_id=%s ORDER BY grupo",
                        (iid,)).fetchall()
    geral = next((r for r in refs if r[0] == "todos"), None)
    if geral:  # o topo mostra a mesma mediana das licitações homologadas (não o valor inicial do catálogo)
        it["ref"], it["p25"] = geral[1], geral[2]
    venc = conn.execute("""SELECT data, municipio, orgao, descricao, unidade, quantidade, valor_unit, valor_base, valor_estimado, fornecedor
                           FROM precos_vencedores WHERE catalogo_id=%s ORDER BY data DESC NULLS LAST LIMIT 25""", (iid,)).fetchall()
    forns = conn.execute("SELECT id, nome FROM fornecedores ORDER BY nome").fetchall()
    orcs = conn.execute("SELECT id, fornecedor_nome, numero FROM orcamentos ORDER BY data DESC NULLS LAST").fetchall()
    return render(req, "item.html", it=it, cots=cots, abertas=abertas, notas=notas, forns=forns, orcs=orcs, refs=refs, venc=venc,
                  agora=db.agora(), termos_txt="\n".join(", ".join(g) for g in it["termos"]),
                  excluir_txt=", ".join(it["excluir"]))


def _lista(txt):
    return [w.strip().upper() for w in re.split(r"[,;]", txt) if w.strip()]


@app.post("/catalogo/item/{iid}/salvar")
def item_salvar(req: Request, iid: str, nome: str = Form(...), grupo: str = Form(""), spec: str = Form(""),
                unidade: str = Form(""), termos: str = Form(""), excluir: str = Form(""), base_qtd: str = Form("1"),
                base_un: str = Form("UN"), pack_exato: str = Form(""), ativo: str = Form(""), ref_preco: str = Form(""),
                u=Depends(usuario), conn=Depends(conexao)):
    grupos = [_lista(l) for l in termos.splitlines() if _lista(l)]
    conn.execute("""INSERT INTO itens_catalogo(id, nome, grupo, spec, unidade, termos, excluir, base_qtd, base_un, pack_exato, ativo, ref_preco)
                    VALUES (%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s,%s,%s,%s,%s)
                    ON CONFLICT (id) DO UPDATE SET nome=excluded.nome, grupo=excluded.grupo, spec=excluded.spec,
                      unidade=excluded.unidade, termos=excluded.termos, excluir=excluded.excluir, base_qtd=excluded.base_qtd,
                      base_un=excluded.base_un, pack_exato=excluded.pack_exato, ativo=excluded.ativo,
                      ref_preco=coalesce(excluded.ref_preco, itens_catalogo.ref_preco), atualizado=now()""",
                 (iid, nome.strip(), grupo.strip() or None, spec.strip() or None, unidade.strip() or None,
                  json.dumps(grupos, ensure_ascii=False), json.dumps(_lista(excluir), ensure_ascii=False),
                  float(base_qtd.replace(",", ".") or 1), base_un, bool(pack_exato), bool(ativo),
                  float(ref_preco.replace(",", ".")) if ref_preco.strip() else None))
    match.recalcular(conn, db.cfg(conn))
    conn.commit()
    return RedirectResponse(f"/catalogo/item/{iid}", status_code=303)


@app.post("/catalogo/novo")
def item_novo(req: Request, nome: str = Form(...), u=Depends(usuario), conn=Depends(conexao)):
    from .normaliza import norm
    iid = re.sub(r"[^a-z0-9]+", "-", norm(nome).lower()).strip("-")[:60] or "item"
    palavras = [w for w in norm(nome).split() if len(w) > 2][:3]
    conn.execute("""INSERT INTO itens_catalogo(id, nome, termos) VALUES (%s, %s, %s::jsonb) ON CONFLICT DO NOTHING""",
                 (iid, nome.strip(), json.dumps([palavras])))
    conn.commit()
    return RedirectResponse(f"/catalogo/item/{iid}", status_code=303)


@app.post("/cotacao/nova")
def cotacao_nova(req: Request, item_id: str = Form(...), fornecedor_id: str = Form(""), fornecedor_nome: str = Form(""),
                 orcamento_id: str = Form(""), produto: str = Form(...), preco_txt: str = Form(""), custo: str = Form(...),
                 atende: str = Form("sim"), obs: str = Form(""), link: str = Form(""), frete: str = Form(""),
                 cod_fornecedor: str = Form(""), mult_tabela: str = Form(""),
                 u=Depends(usuario), conn=Depends(conexao)):
    if fornecedor_id and not fornecedor_nome:
        r = conn.execute("SELECT nome FROM fornecedores WHERE id=%s", (fornecedor_id,)).fetchone()
        fornecedor_nome = r[0] if r else fornecedor_id
    cid = f"{(fornecedor_id or 'forn')}-{item_id}-{datetime.now().strftime('%Y%m%d%H%M%S')}"
    conn.execute("""INSERT INTO cotacoes(id,item_id,fornecedor_id,fornecedor_nome,orcamento_id,data,produto_cotado,preco_cotado_txt,
                    custo_unit,atende,obs,link,cod_fornecedor,mult_tabela) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                 (cid, item_id, fornecedor_id or None, fornecedor_nome or None, orcamento_id or None, db.agora().date(),
                  produto.strip(), preco_txt.strip() or None, float(custo.replace(",", ".")), atende, obs.strip() or None,
                  link.strip() or None, cod_fornecedor.strip() or None,
                  float(mult_tabela.replace(",", ".")) if cod_fornecedor.strip() and mult_tabela.strip() else None))
    if cod_fornecedor.strip() and fornecedor_id:
        tabelas.atualizar_cotacoes(conn, fornecedor_id)
    if frete.strip() and fornecedor_id:
        conn.execute("UPDATE fornecedores SET frete=%s, atualizado=now() WHERE id=%s", (frete.strip(), fornecedor_id))
    match.recalcular(conn, db.cfg(conn))
    conn.commit()
    return RedirectResponse(f"/catalogo/item/{item_id}", status_code=303)


@app.post("/cotacao/{cid}/alternar")
def cotacao_alternar(req: Request, cid: str, u=Depends(usuario), conn=Depends(conexao)):
    conn.execute("UPDATE cotacoes SET ativo = NOT ativo WHERE id=%s", (cid,))
    match.recalcular(conn, db.cfg(conn))
    conn.commit()
    return voltar(req, "/catalogo")


# ------------------------------------------------------------------ fornecedores
STATUS = [("", "Não liguei"), ("call", "Liguei, sem retorno"), ("wait", "Aguardando cotação"), ("ok", "Cotação recebida"), ("no", "Descartado")]


@app.get("/fornecedores", response_class=HTMLResponse)
def fornecedores(req: Request, q: str = "", u=Depends(usuario), conn=Depends(conexao)):
    from .normaliza import norm
    rows = conn.execute("""SELECT f.id, f.nome, f.grupo, f.local, f.telefone, f.contato,
                           (SELECT count(*) FROM cotacoes c WHERE c.fornecedor_id=f.id AND c.ativo) ncot
                           FROM fornecedores f ORDER BY f.nome""").fetchall()
    termos = norm(q).split()
    lista = []
    for r in rows:
        f = dict(zip(["id", "nome", "grupo", "local", "tel", "contato", "ncot"], r))
        f["busca"] = norm(" ".join(str(f[k] or "") for k in ("nome", "grupo", "local", "contato", "tel")))
        digitos = re.sub(r"\D", "", f["tel"] or "")
        f["whats"] = ("55" + digitos if len(digitos) in (10, 11) else digitos) if len(digitos) >= 10 else ""
        if termos and not all(t in f["busca"] for t in termos):
            continue
        lista.append(f)
    nichos = sorted({f["grupo"] for f in lista if f["grupo"]})
    return render(req, "fornecedores.html", lista=lista, nichos=nichos, q=q, tabs=tabelas.resumo(conn),
                  msg=req.query_params.get("msg"), tarefa=TAREFA if (TAREFA["nome"] or "").startswith("Importar") else None)


@app.post("/fornecedor/{fid}/tabela")
async def fornecedor_tabela(req: Request, fid: str, arquivo: UploadFile = File(...), loja: str = Form(""),
                            u=Depends(usuario)):
    """Importa a planilha de preços do fornecedor em segundo plano (substitui a tabela daquela loja), atualiza as
    cotações ligadas e recalcula as margens. Em segundo plano para o painel continuar respondendo enquanto isso."""
    from urllib.parse import quote
    conteudo = await arquivo.read()
    loja = loja.strip()

    def job():
        c = db.conectar()
        try:
            linhas = tabelas.ler_planilha(conteudo)
            n = tabelas.importar(c, fid, loja, linhas, db.agora().date())
            k = tabelas.atualizar_cotacoes(c, fid)
            c.commit()
            print(f"{n} produtos importados{(' (' + loja + ')') if loja else ''}; {k} cotações ligadas mudaram de preço.")
            match.recalcular(c, db.cfg(c))
            c.commit()
            print("Margens recalculadas.")
        finally:
            c.close()

    if not _em_segundo_plano(f"Importar tabela de preços ({fid}{', ' + loja if loja else ''})", job):
        msg = "Já tem uma tarefa rodando no painel. Espere terminar e envie de novo."
    else:
        msg = "Importando a planilha em segundo plano. Esta página se atualiza sozinha até terminar."
    return RedirectResponse(f"/fornecedores?msg={quote(msg)}#f-{fid}", status_code=303)


@app.get("/tabelas", response_class=HTMLResponse)
def tabelas_busca(req: Request, q: str = "", so_estoque: int = 1, u=Depends(usuario), conn=Depends(conexao)):
    """Busca livre nas tabelas de todos os fornecedores (todas as palavras precisam aparecer)."""
    from .normaliza import norm
    ws = [w for w in norm(q).split() if w][:6]
    rows = []
    if ws:
        cond = " AND ".join(["t.produto_norm LIKE %s"] * len(ws))
        rows = conn.execute(f"""
            SELECT coalesce(f.nome, t.fornecedor_id), t.cod, t.produto, t.marca, t.loja, t.estoque, t.preco, t.data
            FROM tabela_fornecedor t LEFT JOIN fornecedores f ON f.id = t.fornecedor_id
            WHERE {cond} AND t.preco > 0 {'AND (t.estoque IS NULL OR t.estoque > 0)' if so_estoque else ''}
            ORDER BY t.preco LIMIT 150""", [f"%{w}%" for w in ws]).fetchall()
    return render(req, "tabelas.html", q=q, rows=rows, so_estoque=so_estoque)


@app.post("/fornecedor/{fid}")
def fornecedor_salvar(req: Request, fid: str, nome: str = Form(""), grupo: str = Form(""), telefone: str = Form(""),
                      local: str = Form(""), contato: str = Form(""), u=Depends(usuario), conn=Depends(conexao)):
    campos = (grupo.strip() or None, telefone.strip() or None, local.strip() or None, contato.strip() or None)
    if fid == "novo":
        from .normaliza import norm
        fid = re.sub(r"[^a-z0-9]+", "-", norm(nome).lower()).strip("-")[:40] or "fornecedor"
        conn.execute("""INSERT INTO fornecedores(id, nome, grupo, telefone, local, contato) VALUES (%s,%s,%s,%s,%s,%s)
                        ON CONFLICT DO NOTHING""", (fid, nome.strip()) + campos)
    elif nome.strip():
        conn.execute("""UPDATE fornecedores SET nome=%s, grupo=%s, telefone=%s, local=%s, contato=%s, atualizado=now()
                        WHERE id=%s""", (nome.strip(),) + campos + (fid,))
    conn.commit()
    return RedirectResponse(f"/fornecedores#f-{fid}", status_code=303)


@app.post("/orcamento/novo")
def orcamento_novo(req: Request, fornecedor_id: str = Form(...), numero: str = Form(""), pagamento: str = Form(""),
                   validade: str = Form(""), obs: str = Form(""), frete_tabela: str = Form(""),
                   u=Depends(usuario), conn=Depends(conexao)):
    r = conn.execute("SELECT nome FROM fornecedores WHERE id=%s", (fornecedor_id,)).fetchone()
    oid = f"{fornecedor_id}-{datetime.now().strftime('%Y%m%d%H%M')}"
    conn.execute("""INSERT INTO orcamentos(id, fornecedor_id, fornecedor_nome, numero, data, validade, pagamento, obs, frete_tabela)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                 (oid, fornecedor_id, r[0] if r else fornecedor_id, numero or None, db.agora().date(), validade or None,
                  pagamento or None, obs or None, frete_tabela or None))
    if frete_tabela.strip():
        conn.execute("UPDATE fornecedores SET frete=%s WHERE id=%s", (frete_tabela.strip(), fornecedor_id))
    conn.commit()
    return RedirectResponse("/catalogo#orcamentos", status_code=303)


# ------------------------------------------------------------------ conhecimento e configuração
@app.get("/conhecimento", response_class=HTMLResponse)
def conhecimento(req: Request, u=Depends(usuario), conn=Depends(conexao)):
    rows = conn.execute("SELECT id, tema, texto, fonte, criado FROM conhecimento ORDER BY tema, id").fetchall()
    return render(req, "conhecimento.html", rows=rows)


@app.post("/conhecimento")
def conhecimento_novo(req: Request, tema: str = Form("geral"), texto: str = Form(...), fonte: str = Form(""),
                      u=Depends(usuario), conn=Depends(conexao)):
    conn.execute("INSERT INTO conhecimento(tema, texto, fonte) VALUES (%s,%s,%s)", (tema.strip() or "geral", texto.strip(), fonte or None))
    conn.commit()
    return RedirectResponse("/conhecimento", status_code=303)


@app.post("/conhecimento/{nid}/apagar")
def conhecimento_apagar(req: Request, nid: int, u=Depends(usuario), conn=Depends(conexao)):
    conn.execute("DELETE FROM conhecimento WHERE id=%s", (nid,))
    conn.commit()
    return RedirectResponse("/conhecimento", status_code=303)


@app.get("/config", response_class=HTMLResponse)
def config(req: Request, u=Depends(usuario), conn=Depends(conexao)):
    cfg = db.cfg(conn)
    # a lista do Brasil inteiro tem 5.571 cidades: só as dos estados marcados e a que já está escolhida
    muns = conn.execute("""SELECT ibge, CASE WHEN uf = 'CE' THEN nome ELSE nome || ', ' || uf END FROM municipios
                           WHERE uf = ANY(%s) OR ibge = %s ORDER BY nome""",
                        (estados.marcados(cfg), cfg.get("cidade_base_ibge") or "2304400")).fetchall()
    coletas = conn.execute("""SELECT inicio, fim, novas, com_match, alertas, erro, (fim IS NULL AND inicio < now() - interval '1 hour')
                              FROM coletas ORDER BY id DESC LIMIT 12""").fetchall()
    tg = bool(os.environ.get("TELEGRAM_TOKEN"))
    base = str(req.base_url).rstrip("/").replace("http://", "https://")
    robo_url = f"{base}/robo/{cfg.get('robo_token')}" if cfg.get("robo_token") else None
    pv = conn.execute("""SELECT (SELECT count(*) FROM precos_lidos), (SELECT count(*) FROM precos_vencedores),
                         (SELECT count(*) FROM refs WHERE grupo='todos'), (SELECT max(atualizado) FROM refs)""").fetchone()
    return render(req, "config.html", cfg=cfg, muns=muns, coletas=coletas, tg=tg, tg_chat=cfg.get("telegram_chat_id"),
                  tarefa=TAREFA, pv=pv, robo_url=robo_url,
                  ufs_tg=[(x, estados.NOMES[x], x in estados.telegram(cfg)) for x in
                          estados.limpar([estados.BASE] + estados.marcados(cfg) + estados.telegram(cfg))])


@app.post("/config")
def config_salvar(req: Request, imposto_pct: str = Form(...), frete_pct: str = Form(...), margem_min_pct: str = Form(...),
                  cidade_base_ibge: str = Form("2304400"), raio_km: str = Form(""), mod8: str = Form(""), mod6: str = Form(""),
                  mod7: str = Form(""), alertas_ativos: str = Form(""), resumo_hora: str = Form("7"),
                  taxas_pct: str = Form("0"), desconto_sem_historico_pct: str = Form("20"), tg_uf: list[str] = Form([]),
                  u=Depends(usuario), conn=Depends(conexao)):
    f = lambda s: float(s.replace(",", "."))
    db.set_cfg(conn, "imposto_pct", f(imposto_pct))
    db.set_cfg(conn, "frete_pct", f(frete_pct))
    db.set_cfg(conn, "margem_min_pct", f(margem_min_pct))
    db.set_cfg(conn, "taxas_pct", f(taxas_pct or "0"))
    db.set_cfg(conn, "desconto_sem_historico_pct", f(desconto_sem_historico_pct or "20"))
    db.set_cfg(conn, "cidade_base_ibge", cidade_base_ibge)
    db.set_cfg(conn, "raio_km", f(raio_km) if raio_km.strip() else None)
    db.set_cfg(conn, "modalidades", [m for m, v in ((8, mod8), (6, mod6), (7, mod7)) if v] or [8])
    db.set_cfg(conn, "alertas_ativos", bool(alertas_ativos))
    db.set_cfg(conn, "ufs_telegram", estados.limpar(tg_uf, padrao=()))
    db.set_cfg(conn, "resumo_hora", int(resumo_hora or 7))
    match.recalcular(conn, db.cfg(conn))
    conn.commit()
    return RedirectResponse("/config?ok=1", status_code=303)


@app.post("/config/empresa")
async def config_empresa(req: Request, u=Depends(usuario), conn=Depends(conexao)):
    form = await req.form()
    campos = ["razao_social", "cnpj", "porte", "endereco", "cidade_uf", "cep", "telefone", "email", "representante",
              "cpf_representante", "cargo", "banco", "agencia", "conta", "pix", "prazo_entrega"]
    db.set_cfg(conn, "empresa", {k: (form.get(k) or "").strip() for k in campos})
    v = _valor(form.get("validade_proposta_dias"))
    if v:
        db.set_cfg(conn, "validade_proposta_dias", int(v))
    conn.commit()
    return RedirectResponse("/config?ok=1#empresa", status_code=303)


# ------------------------------------------------------------------ cofre de documentos
@app.get("/documentos", response_class=HTMLResponse)
def documentos_lista(req: Request, u=Depends(usuario), conn=Depends(conexao)):
    rows = conn.execute("""SELECT id, nome, categoria, validade, arquivo_nome, octet_length(arquivo), obs, atualizado
                           FROM documentos ORDER BY ordem, id""").fetchall()
    grupos = {}
    for r in rows:
        grupos.setdefault(r[2] or "Outros", []).append(dict(zip(["id", "nome", "cat", "validade", "arq", "tam", "obs", "atual"], r)))
    return render(req, "documentos.html", grupos=grupos, hoje=db.agora().date())


MAX_ARQ = 8 * 1024 * 1024


@app.post("/documentos/{did}")
async def documento_salvar(req: Request, did: int, u=Depends(usuario), conn=Depends(conexao)):
    form = await req.form()
    validade = (form.get("validade") or "").strip() or None
    conn.execute("UPDATE documentos SET validade=%s, obs=%s, atualizado=now() WHERE id=%s",
                 (validade, (form.get("obs") or "").strip() or None, did))
    arq = form.get("arquivo")
    if arq is not None and getattr(arq, "filename", ""):
        dados = await arq.read()
        if len(dados) > MAX_ARQ:
            raise HTTPException(413, "Arquivo maior que 8 MB.")
        if dados:
            conn.execute("UPDATE documentos SET arquivo=%s, arquivo_nome=%s, mime=%s WHERE id=%s",
                         (dados, arq.filename, arq.content_type, did))
    conn.commit()
    return RedirectResponse(f"/documentos#d{did}", status_code=303)


@app.post("/documentos/novo/criar")
def documento_novo(req: Request, nome: str = Form(...), categoria: str = Form("Outros"), u=Depends(usuario), conn=Depends(conexao)):
    conn.execute("INSERT INTO documentos(nome, categoria) VALUES (%s,%s)", (nome.strip(), categoria.strip() or "Outros"))
    conn.commit()
    return RedirectResponse("/documentos", status_code=303)


@app.post("/documentos/{did}/apagar")
def documento_apagar(req: Request, did: int, u=Depends(usuario), conn=Depends(conexao)):
    conn.execute("DELETE FROM documentos WHERE id=%s", (did,))
    conn.commit()
    return RedirectResponse("/documentos", status_code=303)


@app.get("/documentos/{did}/arquivo")
def documento_baixar(did: int, u=Depends(usuario), conn=Depends(conexao)):
    r = conn.execute("SELECT arquivo, arquivo_nome, mime FROM documentos WHERE id=%s", (did,)).fetchone()
    if not r or r[0] is None:
        raise HTTPException(404)
    return Response(bytes(r[0]), media_type=r[2] or "application/octet-stream",
                    headers={"Content-Disposition": f'inline; filename="{r[1] or "documento"}"'})


# ------------------------------------------------------------------ plano de ação (passo a passo e níveis de faturamento)
@app.get("/plano", response_class=HTMLResponse)
def plano_pagina(req: Request, f: str = "", u=Depends(usuario), conn=Depends(conexao)):
    return render(req, "plano.html", d=plano.ler(conn), aberta=f, quem=plano.QUEM, tipos=plano.TIPOS,
                  tipo_nome=plano.TIPO_NOME, dispensa_ano=plano.DISPENSA_ANO, pregao_ano=plano.PREGAO_ANO)


@app.post("/plano/item/{item}")
def plano_item(item: str, feito: str = Form(""), fase: str = Form(""), u=Depends(usuario), conn=Depends(conexao)):
    if not plano.marcar(conn, item, bool(feito)):
        raise HTTPException(404, "Item não encontrado")
    conn.commit()
    fase = fase if re.fullmatch(r"[\w-]+", fase, re.ASCII) else ""
    return RedirectResponse(f"/plano?f={fase}#{fase}" if fase else "/plano", status_code=303)


@app.post("/plano/contrato")
def plano_contrato(cliente: str = Form(...), tipo: str = Form("dispensa"), valor: str = Form(...), inicio: date = Form(...),
                   fim: str = Form(""), u=Depends(usuario), conn=Depends(conexao)):
    v = _valor(valor if "," in valor or not re.search(r"\.\d{3}$", valor.strip()) else valor.replace(".", ""))  # "3.100" = 3100
    try:
        fim_d = date.fromisoformat(fim) if fim else None
    except ValueError:
        raise HTTPException(422, "Data de fim inválida")
    if not cliente.strip() or not v or v <= 0 or tipo not in plano.TIPO_NOME or (fim_d and fim_d < inicio):
        raise HTTPException(422, "Confira o cliente, o valor por mês e as datas")
    conn.execute("INSERT INTO contratos(cliente, tipo, valor_mensal, inicio, fim) VALUES (%s,%s,%s,%s,%s)",
                 (cliente.strip(), tipo, v, inicio, fim_d))
    conn.commit()
    return RedirectResponse("/plano#contratos", status_code=303)


@app.post("/plano/contrato/{cid}/apagar")
def plano_contrato_apagar(cid: int, u=Depends(usuario), conn=Depends(conexao)):
    if conn.execute("SELECT 1 FROM notas_fiscais WHERE contrato_id=%s", (cid,)).fetchone():
        raise HTTPException(409, "Este contrato tem nota fiscal registrada: apague as notas em Etapas antes")
    # sem contrato, a licitação volta para "ganhou, esperando o contrato"
    conn.execute("""UPDATE acompanhamento SET fase='homologada', atualizado=now()
                    WHERE compra_id = (SELECT compra_id FROM contratos WHERE id=%s)""", (cid,))
    conn.execute("DELETE FROM contratos WHERE id=%s", (cid,))
    conn.commit()
    return RedirectResponse("/plano#contratos", status_code=303)


# ------------------------------------------------------------------ portais de compras (cadastros da empresa)
@app.get("/portais", response_class=HTMLResponse)
def portais_lista(req: Request, u=Depends(usuario), conn=Depends(conexao)):
    hoje = db.agora().date()
    docs = conn.execute("""SELECT id, nome, categoria, validade, arquivo IS NOT NULL, obs FROM documentos
                           ORDER BY ordem, id""").fetchall()
    cofre = {d[0]: dict(id=d[0], nome=d[1], cat=d[2], validade=d[3], arq=d[4], obs=d[5],
                        falta=portais.falta_tirar(d[5], d[4], d[3])) for d in docs}
    pedidos = {}
    for pid, did, env, venv in conn.execute(
            "SELECT portal_id, documento_id, enviado_em, validade_enviada FROM portal_docs").fetchall():
        d = dict(cofre[did], enviado_em=env, validade_enviada=venv)
        d["estado"] = portais.estado_doc(d, hoje)
        pedidos.setdefault(pid, []).append(d)
    lista = []
    for r in conn.execute("""SELECT id, nome, url, login, situacao, proximo, obs, atualizado FROM portais
                             ORDER BY ordem, id""").fetchall():
        p = dict(zip(["id", "nome", "url", "login", "situacao", "proximo", "obs", "atual"], r))
        ds = sorted(pedidos.get(p["id"], []), key=lambda d: list(cofre).index(d["id"]))
        p.update(docs=ds, resumo=portais.resumo(ds, hoje),
                 outros=[d for d in cofre.values() if d["id"] not in {x["id"] for x in ds}])
        lista.append(p)
    # documentos que algum portal pede e que ainda não foram tirados
    tirar = [d for d in cofre.values() if d["falta"] and any(d["id"] in {x["id"] for x in p["docs"]} for p in lista)]
    return render(req, "portais.html", portais=lista, tirar=tirar, situacoes=portais.SITUACOES,
                  situacao_nome=portais.SITUACAO_NOME, hoje=hoje)


@app.post("/portais/{pid}")
async def portal_salvar(req: Request, pid: int, u=Depends(usuario), conn=Depends(conexao)):
    form = await req.form()
    campo = lambda k: (form.get(k) or "").strip() or None
    situacao = form.get("situacao") if form.get("situacao") in portais.SITUACAO_NOME else "nao_iniciado"
    conn.execute("""UPDATE portais SET url=%s, login=%s, situacao=%s, proximo=%s, obs=%s, atualizado=now()
                    WHERE id=%s""", (campo("url"), campo("login"), situacao, campo("proximo"), campo("obs"), pid))
    hoje = db.agora().date()
    for did, env, venv, cofre in conn.execute(
            """SELECT pd.documento_id, pd.enviado_em, pd.validade_enviada, d.validade
               FROM portal_docs pd JOIN documentos d ON d.id = pd.documento_id WHERE pd.portal_id=%s""", (pid,)).fetchall():
        data = (form.get(f"data_{did}") or "").strip() or None
        if form.get(f"env_{did}") is None:
            novo, nova_val = None, None
        else:
            novo = data or (env.isoformat() if env else hoje.isoformat())
            # marcou agora, ou mudou a data do envio = anexou no portal o documento que está no cofre hoje
            nova_val = cofre if (not env or novo != env.isoformat()) else venv
        conn.execute("UPDATE portal_docs SET enviado_em=%s, validade_enviada=%s WHERE portal_id=%s AND documento_id=%s",
                     (novo, nova_val, pid, did))
    if form.get("pedir"):
        conn.execute("INSERT INTO portal_docs(portal_id, documento_id) VALUES (%s,%s) ON CONFLICT DO NOTHING",
                     (pid, int(form.get("pedir"))))
    if form.get("tirar"):
        conn.execute("DELETE FROM portal_docs WHERE portal_id=%s AND documento_id=%s", (pid, int(form.get("tirar"))))
    conn.commit()
    return RedirectResponse(f"/portais#p{pid}", status_code=303)


@app.post("/portais/novo/criar")
def portal_novo(req: Request, nome: str = Form(...), u=Depends(usuario), conn=Depends(conexao)):
    pid = conn.execute("INSERT INTO portais(nome) VALUES (%s) ON CONFLICT (nome) DO UPDATE SET nome=EXCLUDED.nome RETURNING id",
                       (nome.strip(),)).fetchone()[0]
    conn.commit()
    return RedirectResponse(f"/portais#p{pid}", status_code=303)


@app.post("/portais/{pid}/apagar")
def portal_apagar(req: Request, pid: int, u=Depends(usuario), conn=Depends(conexao)):
    conn.execute("DELETE FROM portais WHERE id=%s", (pid,))
    conn.commit()
    return RedirectResponse("/portais", status_code=303)



def _pedir_ao_github(workflow, inputs=None):
    """True se o GitHub aceitou rodar o workflow."""
    import urllib.request
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        return False
    repo = os.environ.get("GITHUB_REPO", "Lucarsan/radar-licitacoes")
    r = urllib.request.Request(f"https://api.github.com/repos/{repo}/actions/workflows/{workflow}/dispatches",
                               data=json.dumps({"ref": "main", **({"inputs": inputs} if inputs else {})}).encode(), method="POST",
                               headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                                        "X-GitHub-Api-Version": "2022-11-28"})
    try:
        urllib.request.urlopen(r, timeout=20).close()
        return True
    except Exception as ex:  # noqa: BLE001
        print("GitHub não aceitou o disparo de", workflow, ex, flush=True)
        return False


def _disparar_github(o_que, dias=None):
    """Manda o GitHub Actions rodar a busca (o servidor do painel é fraco e dorme no meio do serviço).
    Precisa da variável GITHUB_TOKEN no Render (token com permissão de Actions neste repositório)."""
    if not _pedir_ao_github("precos.yml" if o_que == "precos" else "coletor.yml",
                            {"dias": str(dias)} if o_que == "precos" and dias else None):
        return None
    nome = "Atualizar preço vencedor" if o_que == "precos" else "Buscar licitações no PNCP"
    agora = db.agora()
    TAREFA.update(nome=nome, inicio=agora, fim=agora, erro=None,
                  saida="Enviado ao robô do GitHub; o resultado aparece em Últimas buscas em uns 10 minutos.")
    return True


INTERVALO_COLETA_MIN = 30


ALERTA_SEM_COLETA_MIN = 90


def _cobra_coleta():
    """Entre 7h30 e 23h (Fortaleza): o relógio roda das 6h às 22h, então antes das 7h30 ainda é normal estar sem rodada."""
    a = db.agora()
    return 7 * 60 + 30 <= a.hour * 60 + a.minute <= 23 * 60


def saude_coleta(conn):
    """Situação da coleta: última rodada que terminou bem, novas, cada fonte e as que falham seguidas."""
    rows = conn.execute("""SELECT id, inicio, fim, novas, erro, fontes FROM coletas
                           WHERE fim IS NOT NULL ORDER BY id DESC LIMIT 6""").fetchall()
    rodando = conn.execute("""SELECT max(inicio) FROM coletas WHERE fim IS NULL
                              AND inicio > now() - interval '1 hour'""").fetchone()[0]
    ok = next((r for r in rows if not r[4]), None) or conn.execute(
        """SELECT id, inicio, fim, novas, erro, fontes FROM coletas WHERE fim IS NOT NULL AND erro IS NULL
           ORDER BY id DESC LIMIT 1""").fetchone()
    agora = datetime.now(rows[0][2].tzinfo) if rows else None
    idade = (agora - ok[2]).total_seconds() / 60 if ok else None
    fontes = {}
    for nome, f in ((rows[0][5] or {}) if rows else {}).items():
        seguidas = 0
        for r in rows:
            g = (r[5] or {}).get(nome)
            if g is None or g.get("ok"):
                break
            seguidas += 1
        fontes[nome] = dict(ok=f.get("ok"), txt=f.get("txt"), seguidas=seguidas)
    no_horario = _cobra_coleta()
    if rows and rows[0][4]:
        nivel = "erro"
    elif idade is None or (no_horario and idade > ALERTA_SEM_COLETA_MIN):
        nivel = "atraso"
    elif any(not f["ok"] for f in fontes.values()):
        nivel = "aviso"
    else:
        nivel = "ok"
    return dict(nivel=nivel, idade=idade, ultima=ok[2].astimezone(db.TZ) if ok else None, novas=ok[3] if ok else None,
                rodando=rodando, fontes=fontes, erro=(rows[0][4] or "")[-600:] if rows and rows[0][4] else None,
                rodadas=rows)


_SAUDE = {"em": 0, "v": None}


def _saude_cache():
    import time as _t
    if _t.time() - _SAUDE["em"] > 60:
        try:
            with db.pool().connection() as c:
                _SAUDE["v"] = saude_coleta(c)
        except Exception as ex:  # noqa: BLE001
            print("saúde da coleta falhou:", ex, flush=True)
        _SAUDE["em"] = _t.time()
    return _SAUDE["v"]


def _n_selecionadas():
    """Quantas estão em Selecionadas, para o menu. A conta é a mesma da tela (ver _servicos)."""
    try:
        with db.pool().connection() as c:
            mods = list(db.cfg(c).get("modalidades") or [8, 6, 7]) + servicos.MODALIDADES_EXTRAS
            return c.execute("""SELECT count(*) FROM compras c WHERE c.selecionada AND NOT c.descartada AND """ + db.ABERTA_SQL + """
                                AND c.duplicata_de IS NULL AND c.modalidade_id = ANY(%(mods)s)""", dict(agora=db.agora(), mods=mods)).fetchone()[0]
    except Exception as ex:  # noqa: BLE001
        print("contagem das selecionadas falhou:", ex, flush=True)
        return None


def _tem_pagina(caminho):
    """O menu só mostra a página que já existe."""
    return any(getattr(r, "path", None) == caminho for r in app.routes)


tpl.env.globals.update(saude_coleta=_saude_cache, n_selecionadas=_n_selecionadas, tem_pagina=_tem_pagina, TAREFA=TAREFA)


def _vigiar_coleta(c, avisados):
    """Alerta no Telegram (uma vez por problema) se a coleta parar ou uma fonte falhar 3 rodadas seguidas."""
    from . import telegram
    s = saude_coleta(c)
    probs = []
    if _cobra_coleta() and (s["idade"] is None or s["idade"] > ALERTA_SEM_COLETA_MIN):
        quando = s["ultima"].strftime("%d/%m %H:%M") if s["ultima"] else "nunca"
        probs.append(("parada", f"nenhuma rodada terminou bem desde {quando}"))
    for nome, f in s["fontes"].items():
        if f["seguidas"] >= 3:
            probs.append((nome, f"{nome} falhou nas últimas {f['seguidas']} rodadas: {f['txt']}"))
    for chave, txt in probs:
        if chave not in avisados and telegram.enviar(c, "<b>Radar: coleta com problema</b>\n" + telegram.e(txt)
                                                      + "\nDetalhes em Ajustes > Coleta (/coleta)."):
            avisados.add(chave)
    for chave in list(avisados):  # resolveu: pode avisar de novo se voltar
        if chave not in {p[0] for p in probs}:
            avisados.discard(chave)


def _relogio_coleta():
    """Relógio da coleta: o agendamento do GitHub atrasa horas (em 21/12/2026 rodava a cada 3 a 4 h), então este
    servidor, que fica sempre ligado, manda o GitHub rodar o coletor a cada 30 min, das 6h às 22h de Fortaleza.
    Não dispara se uma coleta começou há menos de 30 min (pelo agendamento do GitHub ou pelo botão)."""
    import time as _t
    _t.sleep(120)
    avisados = set()
    while True:
        try:
            with db.pool().connection() as c:
                _vigiar_coleta(c, avisados)
        except Exception as ex:  # noqa: BLE001
            print("vigia da coleta falhou:", ex, flush=True)
        try:
            agora = db.agora()  # horário de Fortaleza
            if 6 <= agora.hour <= 22:
                with db.pool().connection() as c:
                    ult = c.execute("SELECT max(inicio) FROM coletas").fetchone()[0]
                idade = (datetime.now(ult.tzinfo) - ult).total_seconds() / 60 if ult else 9999
                if idade >= INTERVALO_COLETA_MIN:
                    print(f"relógio: última coleta há {idade:.0f} min; disparando o coletor no GitHub", flush=True)
                    if not _disparar_github("licitacoes"):
                        print("relógio: o GitHub não aceitou o disparo (GITHUB_TOKEN?)", flush=True)
                    _t.sleep(15 * 60)  # dá tempo da coleta começar e gravar o início
        except Exception as ex:  # noqa: BLE001
            print("relógio da coleta falhou:", ex, flush=True)
        _t.sleep(60)


@app.get("/coleta", response_class=HTMLResponse)
def coleta(req: Request, u=Depends(usuario), conn=Depends(conexao)):
    """Se o radar está coletando direito: última rodada, fontes e as rodadas recentes."""
    s = saude_coleta(conn)
    rodadas = conn.execute("""SELECT inicio, fim, novas, erro, fontes FROM coletas ORDER BY id DESC LIMIT 20""").fetchall()
    return render(req, "coleta.html", s=s, rodadas=rodadas, tz=db.TZ)


def _disparar(o_que="licitacoes", dias=None):
    from . import coletor, precos
    if _disparar_github(o_que, dias):
        return True
    if o_que == "precos":
        return _em_segundo_plano("Atualizar preço vencedor", lambda: precos.rodar(dias, 40 * 60))
    return _em_segundo_plano("Buscar licitações no PNCP", coletor.rodar)


@app.post("/atualizar")
def atualizar(req: Request, o_que: str = Form("licitacoes"), dias: str = Form(""), voltar: str = Form(""), u=Depends(usuario)):
    ok = _disparar(o_que, int(dias) if dias.strip().isdigit() else None)
    if voltar in ("radar", "servicos"):
        base = "/produtos?" if voltar == "radar" and PRODUTOS_LIGADO else "/?"
        return RedirectResponse(base + "sync=" + ("1" if ok else "ocupado"), status_code=303)
    return RedirectResponse("/config?tarefa=" + ("1" if ok else "ocupado") + "#robo", status_code=303)


@app.get("/robo/{token}", response_class=PlainTextResponse)
def robo(token: str, o_que: str = "licitacoes", conn=Depends(conexao)):
    """Endereço para o agendador externo (cron-job.org). Protegido pelo token mostrado em Ajustes."""
    certo = db.cfg(conn).get("robo_token")
    if not certo or not secrets.compare_digest(token, str(certo)):
        raise HTTPException(404)
    if o_que != "precos":
        ult = conn.execute("SELECT max(fim) FROM coletas WHERE erro IS NULL").fetchone()[0]
        if ult and (datetime.now(ult.tzinfo) - ult).total_seconds() < 10 * 60:
            return "ok: busca recente, nada a fazer"
    return "ok: iniciado" if _disparar(o_que) else "ok: já está rodando"


# ------------------------------------------------------------------ raio-X das disputas
@app.get("/raiox", response_class=HTMLResponse)
def raiox_lista(req: Request, u=Depends(usuario), conn=Depends(conexao)):
    from . import raiox
    rows = conn.execute("""
        SELECT o.compra_id, o.status, o.motivo, o.resumo, c.municipio, c.orgao, c.modalidade, c.plataforma, c.encerramento,
               (SELECT count(DISTINCT item_numero) FROM resultados_item r WHERE r.compra_id=o.compra_id) n_res,
               (SELECT count(*) FROM compra_itens i WHERE i.compra_id=o.compra_id) n_itens,
               (SELECT count(*) FROM participantes p WHERE p.compra_id=o.compra_id) n_part
        FROM observadas o LEFT JOIN compras c ON c.id=o.compra_id
        WHERE c.eh_sistema IS NOT FALSE  -- portal só de sistemas: licitação de produto não aparece
        ORDER BY c.encerramento DESC NULLS FIRST""").fetchall()
    cols = ["id", "status", "motivo", "resumo", "municipio", "orgao", "modalidade", "plataforma", "encerramento", "n_res",
            "n_itens", "n_part"]
    return render(req, "raiox_lista.html", obs=[dict(zip(cols, r)) for r in rows], agora=db.agora(), tarefa=TAREFA,
                  erro=req.query_params.get("erro"))


@app.post("/raiox/adicionar")
def raiox_adicionar(req: Request, texto: str = Form(...), motivo: str = Form(""), u=Depends(usuario), conn=Depends(conexao)):
    from . import raiox
    cid = raiox.normalizar_id(texto)
    if not cid:
        return RedirectResponse("/raiox?erro=1", status_code=303)
    conn.execute("INSERT INTO observadas(compra_id, motivo) VALUES (%s,%s) ON CONFLICT DO NOTHING", (cid, motivo.strip() or None))
    conn.commit()
    _raiox_rodar([cid])
    return RedirectResponse("/raiox", status_code=303)


def _raiox_rodar(ids=None):
    from . import raiox

    def fn():
        c = db.conectar()
        try:
            print("itens com resultado:", raiox.atualizar(c, ids))
        finally:
            c.close()
    return _em_segundo_plano("Atualizar raio-X", fn)


@app.post("/raiox/atualizar")
def raiox_atualizar(req: Request, u=Depends(usuario)):
    _raiox_rodar()
    return RedirectResponse("/raiox", status_code=303)


@app.post("/compra/{cid:path}/observar")
def observar(req: Request, cid: str, u=Depends(usuario), conn=Depends(conexao)):
    if conn.execute("SELECT 1 FROM observadas WHERE compra_id=%s", (cid,)).fetchone():
        conn.execute("DELETE FROM observadas WHERE compra_id=%s", (cid,))
    else:
        conn.execute("INSERT INTO observadas(compra_id, motivo) VALUES (%s, 'escolhida no radar')", (cid,))
    conn.commit()
    return voltar(req)


@app.get("/raiox/{cid:path}", response_class=HTMLResponse)
def raiox_ver(req: Request, cid: str, u=Depends(usuario), conn=Depends(conexao)):
    from . import raiox
    c = _compra(conn, cid)
    cfg = db.cfg(conn)
    ob = conn.execute("SELECT status, motivo, resumo FROM observadas WHERE compra_id=%s", (cid,)).fetchone()
    linhas, resumo, notas = raiox.analise(conn, cid, cfg)
    arqs = conn.execute("SELECT seq, titulo, tipo, url FROM compra_arquivos WHERE compra_id=%s ORDER BY seq", (cid,)).fetchall()
    so = req.query_params.get("so", "nossos" if PRODUTOS_LIGADO else "todos")
    if so == "nossos" and any(l["nosso"] for l in linhas):
        mostrar = [l for l in linhas if l["nosso"]]
    elif so == "resultado":
        mostrar = [l for l in linhas if l["vencedor"]]
    else:
        so, mostrar = "todos", linhas
    return render(req, "raiox.html", c=c, ob=ob, linhas=mostrar, total=len(linhas), resumo=resumo, notas=notas, arqs=arqs,
                  cfg=cfg, so=so, agora=db.agora(), lido=req.query_params.get("lido"), tarefa=TAREFA)


@app.post("/raiox-relatorio")
async def raiox_relatorio(req: Request, c: str, arquivo: UploadFile = File(...), u=Depends(usuario)):
    """ZIP 'Todos os relatórios e termos' da Compras.gov.br: participantes, lances, marcas, inabilitações e chat.
    A leitura dos PDFs é pesada para o servidor gratuito: roda em segundo plano para o painel não travar."""
    from urllib.parse import quote
    dados = await arquivo.read()

    def fn():
        from . import relatorio_cnet
        rels = relatorio_cnet.ler_zip(dados)
        if not rels:
            print("nenhum relatório de julgamento no arquivo")
            return
        conn = db.conectar()
        try:
            n = relatorio_cnet.gravar(conn, c, rels)
            conn.execute("""INSERT INTO observadas(compra_id, motivo, status) VALUES (%s,'relatório enviado','resultado')
                            ON CONFLICT DO NOTHING""", (c,))
            conn.commit()
        finally:
            conn.close()
        print(f"lidos {len(rels)} relatórios: {n['lotes']} grupos, {n['participantes']} propostas por item, {n['mensagens']} mensagens")

    if not _em_segundo_plano("Ler relatório da plataforma", fn):
        return RedirectResponse(f"/raiox/{c}?lido=" + quote("já tem uma tarefa rodando; tente de novo em um minuto"), status_code=303)
    return RedirectResponse(f"/raiox/{c}?so=todos", status_code=303)
