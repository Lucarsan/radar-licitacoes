"""Robô do radar: roda a cada 30 minutos (GitHub Actions).

1. Busca no PNCP as licitações do Ceará com proposta em aberto.
2. Baixa os itens das novas (e das que foram alteradas).
3. Cruza com o catálogo e calcula margens.
4. Lista os arquivos (edital, termo de referência) das que deram match.
5. Manda alertas no Telegram: oportunidades novas, prazos e resumo da manhã.
"""
import json
import os
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from . import db, match, pncp, telegram
from .fmt import brl, pct, dt, falta, num
from .telegram import e

PAINEL = os.environ.get("PAINEL_URL", "").rstrip("/")
MAX_ALERTAS = 8


def _ts(s):
    return datetime.fromisoformat(s) if s else None


def gravar_compras(conn, lista):
    antes = {r[0]: r[1] for r in conn.execute("SELECT id, atualizado_pncp FROM compras").fetchall()}
    novas, alteradas = [], []
    for c in lista:
        cid = c["numeroControlePNCP"]
        u = c.get("unidadeOrgao") or {}
        atual = _ts(c.get("dataAtualizacaoGlobal") or c.get("dataAtualizacao"))
        conn.execute("""
            INSERT INTO compras(id,cnpj,ano,seq,numero,orgao,unidade,municipio,ibge,uf,modalidade_id,modalidade,disputa,srp,
                                abertura,encerramento,objeto,valor_estimado,link_origem,plataforma,situacao,publicado,atualizado_pncp,processo)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (id) DO UPDATE SET encerramento=excluded.encerramento, abertura=excluded.abertura,
                situacao=excluded.situacao, valor_estimado=excluded.valor_estimado, objeto=excluded.objeto,
                atualizado_pncp=excluded.atualizado_pncp, link_origem=excluded.link_origem, processo=excluded.processo""",
            (cid, c["orgaoEntidade"]["cnpj"], c["anoCompra"], c["sequencialCompra"], c.get("numeroCompra"),
             c["orgaoEntidade"].get("razaoSocial"), u.get("nomeUnidade"), u.get("municipioNome"), u.get("codigoIbge"),
             u.get("ufSigla"), c.get("modalidadeId"), c.get("modalidadeNome"), c.get("modoDisputaNome"), c.get("srp"),
             _ts(c.get("dataAberturaProposta")), _ts(c.get("dataEncerramentoProposta")), c.get("objetoCompra"),
             c.get("valorTotalEstimado"), c.get("linkSistemaOrigem"), c.get("usuarioNome"), c.get("situacaoCompraNome"),
             _ts(c.get("dataPublicacaoPncp")), atual, c.get("processo")))
        if cid not in antes:
            novas.append(cid)
        elif atual and antes[cid] and atual > antes[cid]:
            alteradas.append(cid)
    if alteradas:  # edital mudou: baixa os itens de novo
        conn.execute("UPDATE compras SET itens_ok=false, arquivos_ok=false WHERE id = ANY(%s)", (alteradas,))
    conn.commit()
    return novas, alteradas


def baixar_itens(conn, limite=1200):
    pend = conn.execute("""SELECT id, cnpj, ano, seq FROM compras WHERE NOT itens_ok
                           AND (encerramento IS NULL OR encerramento >= %s) ORDER BY encerramento LIMIT %s""",
                        (db.agora(), limite)).fetchall()

    def um(r):
        try:
            return r, pncp.itens(r[1], r[2], r[3])
        except Exception as ex:
            print("itens falhou", r[0], ex)
            return r, None

    with ThreadPoolExecutor(10) as ex:
        for r, its in ex.map(um, pend):
            if its is None:
                continue
            conn.execute("DELETE FROM compra_itens WHERE compra_id=%s", (r[0],))
            with conn.cursor() as cur:
                cur.executemany("""INSERT INTO compra_itens(compra_id,numero,descricao,quantidade,unidade,valor_unit_est,
                                   valor_total,beneficio,situacao,catmat) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                                   ON CONFLICT DO NOTHING""",
                                [(r[0], i["numeroItem"], " ".join((i.get("descricao") or "").split()), i.get("quantidade"),
                                  i.get("unidadeMedida"), i.get("valorUnitarioEstimado"), i.get("valorTotal"),
                                  i.get("tipoBeneficioNome"), i.get("situacaoCompraItemNome"), i.get("catalogoCodigoItem"))
                                 for i in its])
            conn.execute("UPDATE compras SET itens_ok=true WHERE id=%s", (r[0],))
    conn.commit()
    return len(pend)


def baixar_arquivos(conn):
    pend = conn.execute("""SELECT DISTINCT c.id, c.cnpj, c.ano, c.seq FROM compras c JOIN matches m ON m.compra_id=c.id
                           WHERE NOT c.arquivos_ok LIMIT 200""").fetchall()

    def um(r):
        try:
            return r, pncp.arquivos(r[1], r[2], r[3])
        except Exception:
            return r, None

    with ThreadPoolExecutor(8) as ex:
        for r, arqs in ex.map(um, pend):
            if arqs is None:
                continue
            conn.execute("DELETE FROM compra_arquivos WHERE compra_id=%s", (r[0],))
            for a in arqs:
                if a.get("statusAtivo") is False:
                    continue
                conn.execute("INSERT INTO compra_arquivos VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                             (r[0], a.get("sequencialDocumento"), a.get("titulo"), a.get("tipoDocumentoNome"), a.get("url")))
            conn.execute("UPDATE compras SET arquivos_ok=true WHERE id=%s", (r[0],))
    conn.commit()


# ------------------------------------------------------------------ oportunidades
def oportunidades(conn, cfg, so_nao_notificadas=False):
    """Licitações abertas com pelo menos um item com margem >= mínima (e confiança não baixa), dentro do raio."""
    dist = db.distancias(conn, cfg.get("cidade_base_ibge") or "2304400")
    raio = cfg.get("raio_km")
    rows = conn.execute(f"""
        SELECT c.id, c.orgao, c.unidade, c.municipio, c.ibge, c.modalidade, c.disputa, c.encerramento, c.link_origem,
               c.plataforma, c.cnpj, c.ano, c.seq,
               sum(m.lucro_ref) FILTER (WHERE m.margem_ref >= %(mm)s AND m.confianca <> 'baixa') AS lucro,
               sum(m.custo_final * ci.quantidade) FILTER (WHERE m.margem_ref >= %(mm)s AND m.confianca <> 'baixa') AS custo,
               count(*) FILTER (WHERE m.margem_ref >= %(mm)s AND m.confianca <> 'baixa') AS n
        FROM compras c JOIN matches m ON m.compra_id = c.id
        JOIN compra_itens ci ON ci.compra_id = m.compra_id AND ci.numero = m.item_numero
        WHERE c.encerramento > %(agora)s AND NOT c.descartada {"AND NOT c.notificado" if so_nao_notificadas else ""}
          AND c.modalidade_id = ANY(%(mods)s)
        GROUP BY c.id HAVING count(*) FILTER (WHERE m.margem_ref >= %(mm)s AND m.confianca <> 'baixa') > 0
        ORDER BY lucro DESC NULLS LAST""",
        dict(mm=cfg["margem_min_pct"] / 100, agora=db.agora(), mods=cfg.get("modalidades") or [8, 6, 7])).fetchall()
    out = []
    for r in rows:
        km = dist.get(r[4])
        if raio and km is not None and km > float(raio):
            continue
        out.append(dict(id=r[0], orgao=r[1], unidade=r[2], municipio=r[3], km=km, modalidade=r[5], disputa=r[6],
                        encerramento=r[7], link=r[8], plataforma=r[9], cnpj=r[10], ano=r[11], seq=r[12],
                        lucro=r[13], custo=r[14], n=r[15]))
    return out


def itens_bons(conn, cfg, cid, limite=6):
    return conn.execute("""
        SELECT ci.numero, ic.nome, ci.quantidade, ci.unidade, m.preco_venda, m.preco_alvo, m.ref_fonte, m.custo_unit,
               m.custo_final, m.margem_ref, m.preco_minimo, m.lucro_ref, m.confianca
        FROM matches m JOIN compra_itens ci ON ci.compra_id=m.compra_id AND ci.numero=m.item_numero
        JOIN itens_catalogo ic ON ic.id=m.catalogo_id
        WHERE m.compra_id=%s AND m.margem_ref >= %s AND m.confianca <> 'baixa'
        ORDER BY m.lucro_ref DESC NULLS LAST LIMIT %s""", (cid, cfg["margem_min_pct"] / 100, limite)).fetchall()


def link_compra(o):
    return f"{PAINEL}/compra/{o['id']}" if PAINEL else pncp.link_pncp(o["cnpj"], o["ano"], o["seq"])


def msg_oportunidade(conn, cfg, o):
    agora = db.agora()
    linhas = [f"<b>Nova oportunidade: {e(o['municipio'])}</b>" + (f" ({o['km']} km)" if o["km"] is not None else ""),
              f"{e(o['orgao'])}" + (f" / {e(o['unidade'])}" if o["unidade"] and o["unidade"] != o["orgao"] else ""),
              f"{e(o['modalidade'])}" + (f", {e(o['disputa'])}" if o["disputa"] else "") + f" | {e(o['plataforma'])}",
              f"Propostas até {dt(o['encerramento'])} ({falta(o['encerramento'], agora)})",
              f"{o['n']} item(ns) com margem no preço vencedor. Custo final {brl(o['custo'], 0)}, lucro estimado {brl(o['lucro'], 0)}", ""]
    for num_, nome, qtd, un, pv, alvo, fonte, custo, cfinal, mg, pmin, lucro, conf in itens_bons(conn, cfg, o["id"]):
        q = float(qtd or 0)
        linhas.append(f"Item {num_}: {e(nome)}, {num(qtd)} {e((un or '').lower())}")
        linhas.append(f"  órgão paga {brl(pv)} | costuma vencer {brl(alvo)}" + (" (estimado)" if fonte == "estimado" else ""))
        linhas.append(f"  custo {brl(custo)} x {num(qtd)} = {brl(float(custo) * q)} | final c/ frete e impostos {brl(float(cfinal) * q)}")
        linhas.append(f"  margem {pct(mg)} | lucro {brl(lucro)} | lance mínimo {brl(pmin)}" + ("" if conf == "alta" else " | conferir embalagem"))
    linhas += ["", f'<a href="{link_compra(o)}">Abrir no painel</a>']
    return "\n".join(linhas)


def alertar_novas(conn, cfg, primeira):
    ops = oportunidades(conn, cfg, so_nao_notificadas=True)
    enviados = 0
    if primeira:
        total = len(ops)
        lucro = sum(float(o["lucro"] or 0) for o in ops)
        telegram.enviar(conn, f"<b>Radar ativado.</b>\nEncontrei {total} licitações abertas no Ceará com itens que você já tem preço "
                              f"(lucro somado de {brl(lucro, 0)} vendendo no preço que costuma vencer).\n"
                              f"A partir de agora aviso aqui só quando aparecer uma nova." +
                              (f'\n\n<a href="{PAINEL}">Abrir o painel</a>' if PAINEL else ""))
    elif cfg.get("alertas_ativos", True):
        for o in ops[:MAX_ALERTAS]:
            if telegram.enviar(conn, msg_oportunidade(conn, cfg, o)):
                enviados += 1
        if len(ops) > MAX_ALERTAS:
            telegram.enviar(conn, f"E mais {len(ops) - MAX_ALERTAS} oportunidades novas no painel." +
                                  (f'\n<a href="{PAINEL}">Abrir o painel</a>' if PAINEL else ""))
    if ops:
        conn.execute("UPDATE compras SET notificado=true WHERE id = ANY(%s)", ([o["id"] for o in ops],))
    conn.commit()
    return enviados


def alertar_prazos(conn):
    agora = db.agora()
    rows = conn.execute("""SELECT p.id, p.titulo, p.quando, p.alertas, c.id, c.municipio, c.orgao, c.link_origem
                           FROM prazos p JOIN compras c ON c.id=p.compra_id
                           JOIN acompanhamento a ON a.compra_id=c.id
                           WHERE NOT p.feito AND p.quando > %s AND p.quando <= %s
                             AND a.fase NOT IN ('perdida','desistiu','pago')""",
                        (agora, agora + timedelta(hours=24))).fetchall()
    n = 0
    for pid, titulo, quando, marcas, cid, mun, orgao, link in rows:
        marcas = list(marcas or [])
        h = (quando - agora).total_seconds() / 3600
        marca = "2h" if h <= 2 else "24h"
        if marca in marcas:
            continue
        txt = (f"<b>Prazo {('em ' + str(max(1, int(h * 60))) + ' min') if h < 1 else falta(quando, agora)}: {e(titulo)}</b>\n"
               f"{e(mun)} | {e(orgao)}\n{dt(quando)}")
        if PAINEL:
            txt += f'\n<a href="{PAINEL}/compra/{cid}">Abrir no painel</a>'
        if link:
            txt += f' | <a href="{e(link)}">Plataforma</a>'
        if telegram.enviar(conn, txt):
            marcas.append(marca)
            if marca == "2h":
                marcas.append("24h")
            conn.execute("UPDATE prazos SET alertas=%s::jsonb WHERE id=%s", (json.dumps(marcas), pid))
            n += 1
    conn.commit()
    return n


def resumo_manha(conn, cfg):
    agora = db.agora()
    hoje = agora.date().isoformat()
    if agora.hour != int(cfg.get("resumo_hora", 7)) or cfg.get("ultimo_resumo") == hoje:
        return
    ops = oportunidades(conn, cfg)
    linhas = [f"<b>Bom dia. Radar de {agora.strftime('%d/%m')}</b>",
              f"{len(ops)} licitações abertas com itens que você tem preço.", ""]
    for o in ops[:5]:
        linhas.append(f"{e(o['municipio'])}: lucro {brl(o['lucro'], 0)} em {o['n']} item(ns), até {dt(o['encerramento'])}")
    pr = conn.execute("""SELECT p.titulo, p.quando, c.municipio FROM prazos p JOIN compras c ON c.id=p.compra_id
                         WHERE NOT p.feito AND p.quando::date = %s ORDER BY p.quando""", (agora.date(),)).fetchall()
    if pr:
        linhas += ["", "<b>Prazos de hoje</b>"] + [f"{q.strftime('%H:%M')} {e(t)} ({e(m)})" for t, q, m in pr]
    docs = conn.execute("""SELECT nome, validade FROM documentos WHERE arquivo IS NOT NULL AND validade IS NOT NULL
                           AND validade <= %s ORDER BY validade""", (agora.date() + timedelta(days=15),)).fetchall()
    if docs:
        linhas += ["", "<b>Documentos vencendo</b>"] + [f"{v.strftime('%d/%m')} {e(n)}" for n, v in docs]
    fases = conn.execute("SELECT fase, count(*) FROM acompanhamento GROUP BY fase").fetchall()
    if fases:
        linhas += ["", "Acompanhando: " + ", ".join(f"{n} em {f}" for f, n in fases)]
    if PAINEL:
        linhas += ["", f'<a href="{PAINEL}">Abrir o painel</a>']
    telegram.enviar(conn, "\n".join(linhas))
    db.set_cfg(conn, "ultimo_resumo", hoje)
    conn.commit()


def rodar():
    if not os.environ.get("DATABASE_URL"):
        print("DATABASE_URL ainda não configurado nos segredos do GitHub; nada a fazer.")
        return
    conn = db.conectar()
    db.preparar(conn)
    cfg = db.cfg(conn)
    primeira = conn.execute("SELECT count(*) FROM coletas WHERE fim IS NOT NULL").fetchone()[0] == 0
    cid = conn.execute("INSERT INTO coletas DEFAULT VALUES RETURNING id").fetchone()[0]
    conn.commit()
    try:
        lista = pncp.abertas("CE", cfg.get("modalidades") or [8, 6, 7])
        novas, alteradas = gravar_compras(conn, lista)
        n_itens = baixar_itens(conn)
        n_match = match.recalcular(conn, cfg)
        conn.commit()
        baixar_arquivos(conn)
        if telegram.chat_id(conn):
            alertas = alertar_novas(conn, cfg, primeira)
            alertas += alertar_prazos(conn)
            resumo_manha(conn, cfg)
        else:
            alertas = 0  # sem Telegram ligado: não acumula alertas antigos
            conn.execute("UPDATE compras SET notificado=true WHERE encerramento > %s", (db.agora(),))
        com_match = conn.execute("SELECT count(DISTINCT compra_id) FROM matches").fetchone()[0]
        conn.execute("UPDATE coletas SET fim=now(), novas=%s, com_match=%s, alertas=%s WHERE id=%s",
                     (len(novas), com_match, alertas, cid))
        conn.commit()
        print(f"abertas={len(lista)} novas={len(novas)} alteradas={len(alteradas)} itens_baixados={n_itens} "
              f"matches={n_match} compras_com_match={com_match} alertas={alertas}")
    except Exception:
        conn.rollback()
        conn.execute("UPDATE coletas SET fim=now(), erro=%s WHERE id=%s", (traceback.format_exc()[-2000:], cid))
        conn.commit()
        raise


if __name__ == "__main__":
    rodar()
