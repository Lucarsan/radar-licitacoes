"""Painel web do radar (FastAPI)."""
import json
import os
import re
import secrets
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import db, match, pncp
from .fmt import brl, dt, falta, num, pct

AQUI = Path(__file__).resolve().parent
app = FastAPI(title="Radar de Licitações", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=AQUI / "static"), name="static")
tpl = Jinja2Templates(directory=AQUI / "templates")
tpl.env.globals.update(brl=brl, pct=pct, dt=dt, num=num, falta=falta, link_pncp=pncp.link_pncp)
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


def usuario(cred: HTTPBasicCredentials = Depends(seguranca)):
    senha = os.environ.get("PAINEL_SENHA")
    if not senha:
        raise HTTPException(503, "Configure a variável PAINEL_SENHA no Render para liberar o painel.")
    if not secrets.compare_digest(cred.password.encode(), senha.encode()):
        raise HTTPException(401, "Senha incorreta", headers={"WWW-Authenticate": 'Basic realm="Radar de Licitacoes"'})
    return cred.username


def conexao():
    conn = db.conectar()
    try:
        yield conn
    finally:
        conn.close()


@app.on_event("startup")
def _preparar():
    if os.environ.get("DATABASE_URL"):
        c = db.conectar()
        db.preparar(c)
        c.close()


def render(req, nome, **ctx):
    return tpl.TemplateResponse(req, nome, ctx)


def voltar(req, padrao="/"):
    return RedirectResponse(req.headers.get("referer") or padrao, status_code=303)


@app.get("/saude", response_class=PlainTextResponse)
def saude():
    return "ok"


# ------------------------------------------------------------------ radar
@app.get("/", response_class=HTMLResponse)
def radar(req: Request, raio: str = "", tipo: str = "", srp: str = "", q: str = "", todas: int = 0, baixa: int = 0,
          u=Depends(usuario), conn=Depends(conexao)):
    cfg = db.cfg(conn)
    agora = db.agora()
    dist = db.distancias(conn, cfg.get("cidade_base_ibge") or "2304400")
    raio_km = float(raio) if raio else (float(cfg["raio_km"]) if cfg.get("raio_km") else None)
    mods = {"dispensa": [8], "pregao": [6, 7]}.get(tipo) or cfg.get("modalidades") or [8, 6, 7]
    mm = cfg["margem_min_pct"] / 100
    bom = f"m.margem >= %(mm)s {'' if baixa else "AND m.confianca <> 'baixa'"}"
    rows = conn.execute(f"""
        SELECT c.id, c.orgao, c.unidade, c.municipio, c.ibge, c.modalidade, c.disputa, c.encerramento, c.abertura,
               c.link_origem, c.plataforma, c.cnpj, c.ano, c.seq, c.objeto, c.valor_estimado, c.srp,
               coalesce(sum(m.lucro_total) FILTER (WHERE {bom}), 0) lucro_max,
               coalesce(sum(m.preco_minimo * %(mm)s * ci.quantidade) FILTER (WHERE {bom}), 0) lucro_min,
               count(m.*) FILTER (WHERE {bom}) n_bons, a.fase
        FROM compras c
        LEFT JOIN matches m ON m.compra_id=c.id
        LEFT JOIN compra_itens ci ON ci.compra_id=m.compra_id AND ci.numero=m.item_numero
        LEFT JOIN acompanhamento a ON a.compra_id=c.id
        WHERE c.encerramento > %(agora)s AND NOT c.descartada AND c.modalidade_id = ANY(%(mods)s)
          AND (%(srp)s = '' OR (%(srp)s = 'sim' AND c.srp) OR (%(srp)s = 'nao' AND NOT coalesce(c.srp, false)))
          AND (%(q)s = '' OR c.objeto ILIKE %(ql)s OR c.municipio ILIKE %(ql)s OR c.orgao ILIKE %(ql)s)
        GROUP BY c.id, a.fase
        HAVING %(todas)s = 1 OR count(m.*) FILTER (WHERE {bom}) > 0
        ORDER BY lucro_max DESC, c.encerramento LIMIT 300""",
        dict(mm=mm, agora=agora, mods=mods, srp=srp, q=q, ql=f"%{q}%", todas=todas)).fetchall()
    cols = ["id", "orgao", "unidade", "municipio", "ibge", "modalidade", "disputa", "encerramento", "abertura", "link",
            "plataforma", "cnpj", "ano", "seq", "objeto", "valor", "srp", "lucro_max", "lucro_min", "n_bons", "fase"]
    ops = []
    for r in rows:
        o = dict(zip(cols, r))
        o["km"] = dist.get(o["ibge"])
        if raio_km and o["km"] is not None and o["km"] > raio_km:
            continue
        ops.append(o)
    ids = [o["id"] for o in ops[:80]]
    itens = {}
    if ids:
        for r in conn.execute(f"""
            SELECT m.compra_id, ci.numero, ic.nome, ci.quantidade, ci.unidade, m.preco_venda, m.custo_unit, m.margem,
                   m.preco_minimo, m.lucro_total, m.confianca, m.margem_ref, m.alerta, m.preco_ref,
                   m.preco_minimo * %(mm)s * ci.quantidade
            FROM matches m JOIN compra_itens ci ON ci.compra_id=m.compra_id AND ci.numero=m.item_numero
            JOIN itens_catalogo ic ON ic.id=m.catalogo_id
            WHERE m.compra_id = ANY(%(ids)s) {'' if baixa else "AND m.confianca <> 'baixa'"}
            ORDER BY m.lucro_total DESC NULLS LAST""", dict(mm=mm, ids=ids)).fetchall():
            itens.setdefault(r[0], []).append(dict(zip(["c", "numero", "nome", "qtd", "un", "pv", "custo", "margem", "pmin",
                                                        "lucro", "conf", "mref", "alerta", "pref", "lucro_min"], r)))
    ult = conn.execute("SELECT fim, novas, erro FROM coletas WHERE fim IS NOT NULL ORDER BY id DESC LIMIT 1").fetchone()
    abertas = conn.execute("SELECT count(*) FROM compras WHERE encerramento > %s", (agora,)).fetchone()[0]
    ultima = ult[0].astimezone(db.TZ).replace(tzinfo=None) if ult else None
    return render(req, "radar.html", ops=ops, itens=itens, cfg=cfg, agora=agora, raio=raio, tipo=tipo, srp=srp, q=q,
                  todas=todas, baixa=baixa, ultima=ultima, abertas=abertas, mm=mm, fase_nome=FASE_NOME)


# ------------------------------------------------------------------ licitação
def _compra(conn, cid):
    r = conn.execute("""SELECT id, orgao, unidade, municipio, ibge, modalidade, disputa, encerramento, abertura, link_origem,
                        plataforma, cnpj, ano, seq, objeto, valor_estimado, srp, numero, situacao, descartada
                        FROM compras WHERE id=%s""", (cid,)).fetchone()
    if not r:
        raise HTTPException(404, "Licitação não encontrada")
    return dict(zip(["id", "orgao", "unidade", "municipio", "ibge", "modalidade", "disputa", "encerramento", "abertura",
                     "link", "plataforma", "cnpj", "ano", "seq", "objeto", "valor", "srp", "numero", "situacao",
                     "descartada"], r))


@app.get("/compra/{cid:path}", response_class=HTMLResponse)
def compra(req: Request, cid: str, u=Depends(usuario), conn=Depends(conexao)):
    c = _compra(conn, cid)
    cfg = db.cfg(conn)
    dist = db.distancias(conn, cfg.get("cidade_base_ibge") or "2304400")
    c["km"] = dist.get(c["ibge"])
    itens = conn.execute("""SELECT numero, descricao, quantidade, unidade, valor_unit_est, valor_total, beneficio
                            FROM compra_itens WHERE compra_id=%s ORDER BY numero""", (cid,)).fetchall()
    ms = {}
    for r in conn.execute("""SELECT m.item_numero, ic.id, ic.nome, m.custo_unit, m.preco_venda, m.margem, m.preco_minimo,
                             m.lucro_total, m.confianca, m.alerta, m.preco_ref, m.margem_ref, co.fornecedor_nome, co.produto_cotado
                             FROM matches m JOIN itens_catalogo ic ON ic.id=m.catalogo_id
                             LEFT JOIN cotacoes co ON co.id=m.cotacao_id WHERE m.compra_id=%s""", (cid,)).fetchall():
        ms.setdefault(r[0], []).append(dict(zip(["n", "cat", "nome", "custo", "pv", "margem", "pmin", "lucro", "conf", "alerta",
                                                 "pref", "mref", "forn", "produto"], r)))
    arqs = conn.execute("SELECT seq, titulo, tipo, url FROM compra_arquivos WHERE compra_id=%s ORDER BY seq", (cid,)).fetchall()
    if not arqs:
        try:
            for a in pncp.arquivos(c["cnpj"], c["ano"], c["seq"]):
                conn.execute("INSERT INTO compra_arquivos VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                             (cid, a.get("sequencialDocumento"), a.get("titulo"), a.get("tipoDocumentoNome"), a.get("url")))
            conn.commit()
            arqs = conn.execute("SELECT seq, titulo, tipo, url FROM compra_arquivos WHERE compra_id=%s ORDER BY seq", (cid,)).fetchall()
        except Exception:
            arqs = []
    ac = conn.execute("SELECT fase, notas, checklist, valor_proposta FROM acompanhamento WHERE compra_id=%s", (cid,)).fetchone()
    prazos = conn.execute("SELECT id, titulo, quando, feito FROM prazos WHERE compra_id=%s ORDER BY quando", (cid,)).fetchall()
    temas = ["geral"] + [f"item:{m['cat']}" for lst in ms.values() for m in lst] + [f"orgao:{c['orgao']}"]
    notas = conn.execute("SELECT tema, texto, fonte FROM conhecimento WHERE tema = ANY(%s) AND tema <> 'geral' ORDER BY id",
                         (temas,)).fetchall()
    lucro = sum(float(m["lucro"] or 0) for lst in ms.values() for m in lst
                if m["margem"] is not None and m["margem"] >= cfg["margem_min_pct"] / 100 and m["conf"] != "baixa")
    return render(req, "compra.html", c=c, itens=itens, ms=ms, arqs=arqs, ac=ac, prazos=prazos, notas=notas, fases=FASES,
                  fase_nome=FASE_NOME, agora=db.agora(), cfg=cfg, lucro=lucro)


@app.post("/compra/{cid:path}/acompanhar")
def acompanhar(req: Request, cid: str, u=Depends(usuario), conn=Depends(conexao)):
    c = _compra(conn, cid)
    lista = [{"t": t, "ok": False} for t in CHECKLIST_PADRAO]
    conn.execute("""INSERT INTO acompanhamento(compra_id, checklist) VALUES (%s, %s::jsonb) ON CONFLICT DO NOTHING""",
                 (cid, json.dumps(lista, ensure_ascii=False)))
    if c["encerramento"]:
        conn.execute("INSERT INTO prazos(compra_id, titulo, quando) VALUES (%s, %s, %s)",
                     (cid, "Fim do envio de propostas", c["encerramento"]))
    conn.commit()
    return RedirectResponse(f"/compra/{cid}", status_code=303)


@app.post("/compra/{cid:path}/salvar")
def salvar_acomp(req: Request, cid: str, fase: str = Form(...), notas: str = Form(""), valor_proposta: str = Form(""),
                 u=Depends(usuario), conn=Depends(conexao)):
    vp = float(valor_proposta.replace(".", "").replace(",", ".")) if valor_proposta.strip() else None
    conn.execute("""UPDATE acompanhamento SET fase=%s, notas=%s, valor_proposta=%s, atualizado=now() WHERE compra_id=%s""",
                 (fase, notas, vp, cid))
    conn.commit()
    return RedirectResponse(f"/compra/{cid}", status_code=303)


@app.post("/compra/{cid:path}/checklist")
def checklist(req: Request, cid: str, i: int = Form(-1), novo: str = Form(""), remover: int = Form(-1),
              u=Depends(usuario), conn=Depends(conexao)):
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
    return RedirectResponse(f"/compra/{cid}#checklist", status_code=303)


@app.post("/compra/{cid:path}/prazo")
def novo_prazo(req: Request, cid: str, titulo: str = Form(...), quando: str = Form(...),
               u=Depends(usuario), conn=Depends(conexao)):
    conn.execute("INSERT INTO prazos(compra_id, titulo, quando) VALUES (%s,%s,%s)",
                 (cid, titulo.strip(), datetime.fromisoformat(quando)))
    conn.commit()
    return RedirectResponse(f"/compra/{cid}#prazos", status_code=303)


@app.post("/prazo/{pid}/feito")
def prazo_feito(req: Request, pid: int, u=Depends(usuario), conn=Depends(conexao)):
    conn.execute("UPDATE prazos SET feito = NOT feito WHERE id=%s", (pid,))
    conn.commit()
    return voltar(req)


@app.post("/compra/{cid:path}/descartar")
def descartar(req: Request, cid: str, u=Depends(usuario), conn=Depends(conexao)):
    conn.execute("UPDATE compras SET descartada = NOT descartada WHERE id=%s", (cid,))
    conn.commit()
    return voltar(req)


@app.post("/compra/{cid:path}/nota")
def nota_orgao(req: Request, cid: str, texto: str = Form(...), u=Depends(usuario), conn=Depends(conexao)):
    c = _compra(conn, cid)
    conn.execute("INSERT INTO conhecimento(tema, texto, fonte) VALUES (%s,%s,%s)",
                 (f"orgao:{c['orgao']}", texto.strip(), f"licitação {c['numero'] or ''} ({c['municipio']})"))
    conn.commit()
    return RedirectResponse(f"/compra/{cid}#notas", status_code=303)


# ------------------------------------------------------------------ acompanhamento
@app.get("/acompanhamento", response_class=HTMLResponse)
def acompanhamento(req: Request, u=Depends(usuario), conn=Depends(conexao)):
    rows = conn.execute("""
        SELECT a.compra_id, a.fase, a.checklist, a.valor_proposta, c.municipio, c.orgao, c.modalidade, c.encerramento,
               (SELECT min(quando) FROM prazos p WHERE p.compra_id=c.id AND NOT p.feito AND p.quando > now() AT TIME ZONE 'America/Fortaleza') prox,
               (SELECT titulo FROM prazos p WHERE p.compra_id=c.id AND NOT p.feito AND p.quando > now() AT TIME ZONE 'America/Fortaleza' ORDER BY quando LIMIT 1) prox_t
        FROM acompanhamento a JOIN compras c ON c.id=a.compra_id ORDER BY prox NULLS LAST, a.atualizado DESC""").fetchall()
    cards = {}
    for r in rows:
        lista = r[2] or []
        cards.setdefault(r[1], []).append(dict(id=r[0], fase=r[1], feitos=sum(1 for x in lista if x.get("ok")), total=len(lista),
                                               valor=r[3], municipio=r[4], orgao=r[5], modalidade=r[6], enc=r[7], prox=r[8], prox_t=r[9]))
    prazos = conn.execute("""SELECT p.id, p.titulo, p.quando, c.id, c.municipio FROM prazos p JOIN compras c ON c.id=p.compra_id
                             JOIN acompanhamento a ON a.compra_id=c.id WHERE NOT p.feito AND p.quando > %s
                             AND a.fase NOT IN ('perdida','desistiu','pago') ORDER BY p.quando LIMIT 15""", (db.agora(),)).fetchall()
    return render(req, "acompanhamento.html", cards=cards, fases=FASES, prazos=prazos, agora=db.agora())


# ------------------------------------------------------------------ catálogo
@app.get("/catalogo", response_class=HTMLResponse)
def catalogo(req: Request, u=Depends(usuario), conn=Depends(conexao)):
    cfg = db.cfg(conn)
    itens = conn.execute("""
        SELECT ic.id, ic.nome, ic.grupo, ic.unidade, ic.ref_preco, ic.volume_mes, ic.ativo,
               (SELECT min(custo_unit) FROM cotacoes co WHERE co.item_id=ic.id AND co.ativo AND coalesce(co.atende,'sim')<>'nao') melhor,
               (SELECT count(*) FROM cotacoes co WHERE co.item_id=ic.id AND co.ativo) ncot,
               (SELECT count(DISTINCT m.compra_id) FROM matches m JOIN compras c ON c.id=m.compra_id
                 WHERE m.catalogo_id=ic.id AND c.encerramento > now() AT TIME ZONE 'America/Fortaleza') abertas
        FROM itens_catalogo ic ORDER BY ic.grupo, ic.nome""").fetchall()
    liq = 1 - cfg["imposto_pct"] / 100 - cfg["frete_pct"] / 100
    grupos = {}
    for r in itens:
        d = dict(zip(["id", "nome", "grupo", "unidade", "ref", "vol", "ativo", "melhor", "ncot", "abertas"], r))
        d["margem"] = (float(d["ref"]) * liq - float(d["melhor"])) / float(d["ref"]) if d["ref"] and d["melhor"] is not None else None
        grupos.setdefault(d["grupo"] or "Outros", []).append(d)
    orcs = conn.execute("SELECT id, fornecedor_nome, numero, data, validade, pagamento, obs, frete_tabela FROM orcamentos ORDER BY data DESC NULLS LAST").fetchall()
    return render(req, "catalogo.html", grupos=grupos, orcs=orcs, cfg=cfg)


@app.get("/catalogo/item/{iid}", response_class=HTMLResponse)
def item(req: Request, iid: str, u=Depends(usuario), conn=Depends(conexao)):
    r = conn.execute("""SELECT id, nome, grupo, spec, unidade, ref_preco, ref_p25, ref_estimado, volume_mes, termos, excluir,
                        base_qtd, base_un, pack_exato, ativo FROM itens_catalogo WHERE id=%s""", (iid,)).fetchone()
    if not r:
        raise HTTPException(404)
    it = dict(zip(["id", "nome", "grupo", "spec", "unidade", "ref", "p25", "est", "vol", "termos", "excluir", "base_qtd",
                   "base_un", "pack_exato", "ativo"], r))
    cots = conn.execute("""SELECT id, fornecedor_nome, data, produto_cotado, preco_cotado_txt, custo_unit, atende, obs, ativo, link
                           FROM cotacoes WHERE item_id=%s ORDER BY ativo DESC, custo_unit""", (iid,)).fetchall()
    abertas = conn.execute("""SELECT c.id, c.municipio, c.orgao, c.encerramento, ci.descricao, ci.quantidade, ci.unidade,
                              m.preco_venda, m.margem, m.confianca FROM matches m
                              JOIN compras c ON c.id=m.compra_id JOIN compra_itens ci ON ci.compra_id=m.compra_id AND ci.numero=m.item_numero
                              WHERE m.catalogo_id=%s AND c.encerramento > %s ORDER BY m.margem DESC NULLS LAST LIMIT 40""",
                           (iid, db.agora())).fetchall()
    notas = conn.execute("SELECT texto, fonte FROM conhecimento WHERE tema=%s ORDER BY id", (f"item:{iid}",)).fetchall()
    forns = conn.execute("SELECT id, nome FROM fornecedores ORDER BY nome").fetchall()
    orcs = conn.execute("SELECT id, fornecedor_nome, numero FROM orcamentos ORDER BY data DESC NULLS LAST").fetchall()
    return render(req, "item.html", it=it, cots=cots, abertas=abertas, notas=notas, forns=forns, orcs=orcs,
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
                 u=Depends(usuario), conn=Depends(conexao)):
    if fornecedor_id and not fornecedor_nome:
        r = conn.execute("SELECT nome FROM fornecedores WHERE id=%s", (fornecedor_id,)).fetchone()
        fornecedor_nome = r[0] if r else fornecedor_id
    cid = f"{(fornecedor_id or 'forn')}-{item_id}-{datetime.now().strftime('%Y%m%d%H%M%S')}"
    conn.execute("""INSERT INTO cotacoes(id,item_id,fornecedor_id,fornecedor_nome,orcamento_id,data,produto_cotado,preco_cotado_txt,
                    custo_unit,atende,obs,link) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                 (cid, item_id, fornecedor_id or None, fornecedor_nome or None, orcamento_id or None, db.agora().date(),
                  produto.strip(), preco_txt.strip() or None, float(custo.replace(",", ".")), atende, obs.strip() or None,
                  link.strip() or None))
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
def fornecedores(req: Request, u=Depends(usuario), conn=Depends(conexao)):
    rows = conn.execute("""SELECT f.id, f.nome, f.grupo, f.local, f.telefone, f.status, f.nota, f.frete, f.atualizado,
                           (SELECT count(*) FROM cotacoes c WHERE c.fornecedor_id=f.id AND c.ativo) ncot
                           FROM fornecedores f ORDER BY f.grupo, f.nome""").fetchall()
    grupos = {}
    for r in rows:
        grupos.setdefault(r[2] or "Outros", []).append(dict(zip(["id", "nome", "grupo", "local", "tel", "status", "nota", "frete", "atual", "ncot"], r)))
    return render(req, "fornecedores.html", grupos=grupos, status=STATUS)


@app.post("/fornecedor/{fid}")
def fornecedor_salvar(req: Request, fid: str, status: str = Form(""), nota: str = Form(""), frete: str = Form(""),
                      nome: str = Form(""), grupo: str = Form(""), telefone: str = Form(""), local: str = Form(""),
                      u=Depends(usuario), conn=Depends(conexao)):
    if fid == "novo":
        from .normaliza import norm
        fid = re.sub(r"[^a-z0-9]+", "-", norm(nome).lower()).strip("-")[:40] or "fornecedor"
        conn.execute("INSERT INTO fornecedores(id, nome, grupo, telefone, local) VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                     (fid, nome.strip(), grupo.strip() or None, telefone.strip() or None, local.strip() or None))
    else:
        conn.execute("UPDATE fornecedores SET status=%s, nota=%s, frete=%s, atualizado=now() WHERE id=%s",
                     (status, nota.strip() or None, frete.strip() or None, fid))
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
    muns = conn.execute("SELECT ibge, nome FROM municipios ORDER BY nome").fetchall()
    coletas = conn.execute("SELECT inicio, fim, novas, com_match, alertas, erro FROM coletas ORDER BY id DESC LIMIT 12").fetchall()
    tg = bool(os.environ.get("TELEGRAM_TOKEN"))
    return render(req, "config.html", cfg=cfg, muns=muns, coletas=coletas, tg=tg, tg_chat=cfg.get("telegram_chat_id"))


@app.post("/config")
def config_salvar(req: Request, imposto_pct: str = Form(...), frete_pct: str = Form(...), margem_min_pct: str = Form(...),
                  cidade_base_ibge: str = Form("2304400"), raio_km: str = Form(""), mod8: str = Form(""), mod6: str = Form(""),
                  mod7: str = Form(""), alertas_ativos: str = Form(""), resumo_hora: str = Form("7"),
                  u=Depends(usuario), conn=Depends(conexao)):
    f = lambda s: float(s.replace(",", "."))
    db.set_cfg(conn, "imposto_pct", f(imposto_pct))
    db.set_cfg(conn, "frete_pct", f(frete_pct))
    db.set_cfg(conn, "margem_min_pct", f(margem_min_pct))
    db.set_cfg(conn, "cidade_base_ibge", cidade_base_ibge)
    db.set_cfg(conn, "raio_km", f(raio_km) if raio_km.strip() else None)
    db.set_cfg(conn, "modalidades", [m for m, v in ((8, mod8), (6, mod6), (7, mod7)) if v] or [8])
    db.set_cfg(conn, "alertas_ativos", bool(alertas_ativos))
    db.set_cfg(conn, "resumo_hora", int(resumo_hora or 7))
    match.recalcular(conn, db.cfg(conn))
    conn.commit()
    return RedirectResponse("/config?ok=1", status_code=303)
