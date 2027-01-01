"""Robô do radar: roda a cada 30 minutos (GitHub Actions).

1. Busca no PNCP as licitações do Ceará com proposta em aberto (e as de sistemas dos outros estados marcados na tela),
   e na M2A as que ainda não chegaram ao PNCP.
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

from . import calendario, db, duplicadas, estados, etapas, habilitacao, julgamento, m2a, match, modulos, oportunidade, pncp, portal_ce, respostas, servicos, telegram, valor_edital
from .fmt import brl, pct, dt, falta, num
from .telegram import e

PAINEL = os.environ.get("PAINEL_URL", "").rstrip("/")
MAX_ALERTAS = 8
INTERROMPIDA = "interrompida: parou antes de terminar"


_ts = db.data_pncp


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
        conn.execute("""UPDATE compras SET itens_ok=false, arquivos_ok=false,
                        julgamento_ok=false, valor_edital_ok=false, subitens_ok=false WHERE id = ANY(%s)""", (alteradas,))
    conn.commit()
    return novas, alteradas


def reler_paradas(conn, limite=60):
    """Situação e prazo, uma por uma, das suspensas e das que você selecionou ou acompanha. A lista do PNCP só traz quem está com o
    prazo aberto: depois dele, uma suspensa que fosse remarcada ou revogada ficaria para sempre com a situação velha."""
    pend = conn.execute("""
        SELECT c.id, c.cnpj, c.ano, c.seq FROM compras c LEFT JOIN acompanhamento a ON a.compra_id = c.id
        WHERE c.id LIKE '%%-1-%%' AND c.cnpj <> '' AND c.duplicata_de IS NULL AND NOT c.descartada AND c.eh_sistema IS NOT FALSE
          AND ((c.situacao = 'Suspensa' AND (c.selecionada OR a.compra_id IS NOT NULL OR c.encerramento > %(agora)s - interval '90 days'))
               OR (c.encerramento > %(agora)s AND (c.selecionada OR a.compra_id IS NOT NULL)))
        ORDER BY (c.selecionada OR a.compra_id IS NOT NULL) DESC, c.encerramento DESC LIMIT %(lim)s""",
        dict(agora=db.agora(), lim=limite)).fetchall()
    conn.commit()
    achadas = []
    for cid, cnpj, ano, seq in pend:
        try:
            c = pncp.compra(cnpj, ano, seq, tentativas=4)   # logo depois das listas o PNCP costuma responder 429
        except RuntimeError as ex:
            print("situação falhou", cid, ex, flush=True)
            continue
        if c and c.get("numeroControlePNCP") == cid and c.get("situacaoCompraNome"):
            achadas.append(c)
    gravar_compras(conn, achadas)
    return len(achadas), len(pend)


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
                           WHERE NOT c.arquivos_ok AND c.modalidade_id <> 4 LIMIT 200""").fetchall()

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
    """Licitações abertas que valem a pena, dentro do raio.
    Venda por item: pelo menos um item com a margem mínima. Por grupo/global: pelo menos um grupo que se paga inteiro."""
    dist = db.distancias(conn, cfg.get("cidade_base_ibge") or "2304400")
    raio = cfg.get("raio_km")
    agora = db.agora()
    rows = conn.execute(f"""
        SELECT c.id, c.orgao, c.unidade, c.municipio, c.ibge, c.modalidade, c.disputa, c.encerramento, c.link_origem,
               c.plataforma, c.cnpj, c.ano, c.seq, c.julgamento_ok
        FROM compras c
        WHERE c.encerramento > %(agora)s AND NOT c.descartada AND c.duplicata_de IS NULL {"AND NOT c.notificado" if so_nao_notificadas else ""}
          AND c.modalidade_id = ANY(%(mods)s) AND EXISTS (SELECT 1 FROM matches m WHERE m.compra_id = c.id)""",
        dict(agora=agora, mods=cfg.get("modalidades") or [8, 6, 7])).fetchall()
    cand = []
    for r in rows:
        km = dist.get(r[4])
        if raio and km is not None and km > float(raio):
            continue
        # alerta novo espera o edital ser lido (para não anunciar como "por item" algo que é por lote),
        # a não ser que feche em menos de 24 h
        if so_nao_notificadas and not r[13] and r[7] and (r[7] - agora) > timedelta(hours=24):
            continue
        cand.append(dict(id=r[0], orgao=r[1], unidade=r[2], municipio=r[3], km=km, modalidade=r[5], disputa=r[6],
                         encerramento=r[7], link=r[8], plataforma=r[9], cnpj=r[10], ano=r[11], seq=r[12]))
    an = oportunidade.analisar(conn, cfg, [o["id"] for o in cand])
    out = []
    for o in cand:
        a = an[o["id"]]
        if not a["oportunidade"]:
            continue
        o.update(a=a, lucro=a["lucro"], custo=a["custo"], n=a["n"])
        out.append(o)
    out.sort(key=lambda o: (not o["a"]["confirmada"], -(o["lucro"] or 0)))
    return out


def link_compra(o):
    return f"{PAINEL}/compra/{o['id']}" if PAINEL else pncp.link_pncp(o["cnpj"], o["ano"], o["seq"])


def _linhas_item(i, mm):
    m, q = i["m"], float(i["qtd"] or 0)
    linhas = [f"Item {i['numero']}: {e(m['nome'])}, {num(i['qtd'])} {e((i['un'] or '').strip().lower())}",
              f"  órgão paga {brl(m['pv'])} | costuma vencer {brl(m['alvo'])}" + (" (estimado)" if m["fonte"] == "estimado" else ""),
              f"  custo final {brl(float(m['cfinal'] or 0) * q)} | lucro {brl(m['lucro'])} ({pct(m['margem'])})"
              + (f" | lance mínimo {brl(m['pmin'])}" if m.get("pmin") else "")
              + ("" if m["conf"] == "alta" else " | conferir embalagem")]
    return linhas


def msg_oportunidade(conn, cfg, o):
    agora = db.agora()
    a = o["a"]
    mm = cfg["margem_min_pct"] / 100
    titulo = "Nova oportunidade" if a["confirmada"] else "Possível oportunidade (conferir o edital)"
    linhas = [f"<b>{titulo}: {e(o['municipio'])}</b>" + (f" ({o['km']} km)" if o["km"] is not None else ""),
              f"{e(o['orgao'])}" + (f" / {e(o['unidade'])}" if o["unidade"] and o["unidade"] != o["orgao"] else ""),
              f"{e(o['modalidade'])}" + (f", {e(o['disputa'])}" if o["disputa"] else "") + f" | {e(o['plataforma'])}",
              f"Propostas até {dt(o['encerramento'])} ({falta(o['encerramento'], agora)})", "",
              f"<b>{e(a['rotulo'])}.</b> {e(a['explicacao'])}", ""]
    for g in a["grupos_valem"]:
        linhas.append(f"<b>{e(g['nome'])}</b>: {g['n']} itens, você tem preço de {g['n_preco']}")
        linhas.append(f"  órgão paga {brl(g['valor'], 0)} | custo final {brl(g['custo'], 0)} | lucro {brl(g['lucro'], 0)} ({pct(g['margem'])})")
        if g["faltam"]:
            nomes = "; ".join(f"{i['numero']} {e(' '.join((i['descricao'] or '').split()[:3]).lower())}" for i in g["faltam"][:8]) \
                + ("…" if len(g["faltam"]) > 8 else "")
            linhas.append(f"  falta cotar {len(g['faltam'])} item(ns) ({brl(g['valor_faltam'], 0)} no valor do órgão): {nomes}")
        if g["negativos"]:
            linhas.append(f"  {len(g['negativos'])} item(ns) do grupo dão prejuízo e já estão descontados")
    for i in sorted(a["bons_soltos"], key=lambda i: -float(i["m"]["lucro"] or 0))[:6]:
        linhas += _linhas_item(i, mm)
    linhas += ["", f"{'Total que vale a pena' if a['confirmada'] else 'Se a conta se confirmar'}: custo final {brl(o['custo'], 0)}, lucro {brl(o['lucro'], 0)}",
               f'<a href="{link_compra(o)}">Abrir no painel</a>']
    return "\n".join(linhas)


def alertar_novas(conn, cfg, primeira):
    if not servicos.PRODUTOS_LIGADO:  # portal só de sistemas: nada de alerta de produto
        conn.execute("UPDATE compras SET notificado=true WHERE NOT notificado AND encerramento > %s", (db.agora(),))
        conn.commit()
        return 0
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


def _cidade(o):
    """Cidade, com a sigla quando não é do Ceará."""
    return o["municipio"] if (o["uf"] or estados.BASE) == estados.BASE else f"{o['municipio']}/{o['uf']}"


def msg_sistema(o):
    agora = db.agora()
    linhas = [f"<b>Sistema pronto pra disputar em {e(_cidade(o))}</b>", e(o["orgao"]),
              f"{e(o['modalidade'])}" + (f" | {e(o['plataforma'])}" if o["plataforma"] else ""),
              f"Propostas até {dt(o['encerramento'])} ({falta(o['encerramento'], agora)})",
              f"Valor estimado: {brl(o['valor'], 0) if o['valor'] else 'não informado'}", "",
              e((o["objeto"] or "")[:300]), "", "Módulos pedidos (todos prontos): " + e(", ".join(o["modulos"]))]
    linhas.append(e(habilitacao.texto_juntar(o["lcc"])))
    linhas.append(f'<a href="{link_compra(o)}">Abrir no painel</a>')
    return "\n".join(linhas)


def alertar_sistemas(conn, cfg):
    """Licitações de sistemas que pedem só módulos prontos e ainda não foram avisadas."""
    avisa = estados.telegram(cfg)
    todas = [o for o in modulos.abertas(conn, cfg, ufs=list(estados.NOMES)) if o["situacao"] == "pode" and not o["notificado"]
             and not o["parada"]]   # suspensa: o aviso sai quando o órgão retomar
    ops = [o for o in todas if (o["uf"] or estados.BASE) in avisa]
    habilitacao.marcar(conn, ops)
    enviados = 0
    if cfg.get("alertas_ativos", True):
        for o in ops[:MAX_ALERTAS]:
            if telegram.enviar(conn, msg_sistema(o)):
                enviados += 1
        if len(ops) > MAX_ALERTAS:
            telegram.enviar(conn, f"E mais {len(ops) - MAX_ALERTAS} licitações com o sistema pronto." +
                                  (f'\n<a href="{PAINEL}/modulos">Abrir os módulos</a>' if PAINEL else ""))
    if todas:  # as de estado que não avisa também ficam marcadas: ligar o estado depois não despeja as antigas
        conn.execute("UPDATE compras SET notificado_sistema=true WHERE id = ANY(%s)", ([o["id"] for o in todas],))
    conn.commit()
    return enviados


def resumo_manha(conn, cfg):
    agora = db.agora()
    hoje = agora.date().isoformat()
    if agora.hour != int(cfg.get("resumo_hora", 7)) or cfg.get("ultimo_resumo") == hoje:
        return
    linhas = [f"<b>Bom dia. Radar de {agora.strftime('%d/%m')}</b>"]
    if servicos.PRODUTOS_LIGADO:
        ops = oportunidades(conn, cfg)
        linhas += [f"{len(ops)} licitações abertas com itens que você tem preço.", ""]
        for o in ops[:5]:
            linhas.append(f"{e(o['municipio'])}: lucro {brl(o['lucro'], 0)}, {e(o['a']['rotulo'].lower())}, até {dt(o['encerramento'])}")
    try:
        sis = modulos.abertas(conn, cfg, ufs=estados.telegram(cfg))
        sis = [o for o in sis if not o["parada"]]
        pode = [o for o in sis if o["situacao"] == "pode"]
        quase = [o for o in sis if o["situacao"] == "quase"]
        linhas += ["", f"<b>Sistemas</b>: sistema pronto em {len(pode)} das abertas; {len(quase)} ficam a 1 módulo."]
        for o in habilitacao.marcar(conn, pode[:5]):
            linhas.append(f"{e(_cidade(o))}: {brl(o['valor'], 0) if o['valor'] else 'sem valor'}, até {dt(o['encerramento'])}. "
                          + e(habilitacao.texto_juntar(o["lcc"])))
    except Exception as ex:  # o resumo não pode deixar de sair por causa dos módulos
        conn.rollback()
        print("resumo de sistemas falhou:", ex)
    try:
        linhas += calendario.linhas_resumo(conn)
    except Exception as ex:
        conn.rollback()
        print("resumo dos prazos falhou:", ex)
    try:
        linhas += etapas.linhas_resumo(conn)
    except Exception as ex:
        conn.rollback()
        print("resumo das etapas falhou:", ex)
    if PAINEL:
        linhas += ["", f'<a href="{PAINEL}">Abrir o painel</a>']
    telegram.enviar(conn, "\n".join(linhas))
    db.set_cfg(conn, "ultimo_resumo", hoje)
    conn.commit()


def fechar_interrompidas(conn):
    """Só uma coleta roda por vez: a que ficou sem fim (o GitHub cancelou, o banco caiu) não está mais rodando."""
    conn.execute("UPDATE coletas SET fim=now(), erro=%s WHERE fim IS NULL", (INTERROMPIDA,))


def rodar():
    if not os.environ.get("DATABASE_URL"):
        print("DATABASE_URL ainda não configurado nos segredos do GitHub; nada a fazer.")
        return
    conn = db.conectar()
    db.preparar(conn)
    respostas.preparar(conn)
    cfg = db.cfg(conn)
    primeira = conn.execute("SELECT count(*) FROM coletas WHERE fim IS NOT NULL").fetchone()[0] == 0
    fechar_interrompidas(conn)
    cid = conn.execute("INSERT INTO coletas DEFAULT VALUES RETURNING id").fetchone()[0]
    conn.commit()
    try:
        try:
            mods = list(cfg.get("modalidades") or [8, 6, 7])
            mods += [m for m in servicos.MODALIDADES_EXTRAS if m not in mods]
            lista = pncp.abertas("CE", mods)
            db.registrar_fonte(conn, "PNCP", True, f"{len(lista)} abertas no CE", cid)
        except RuntimeError as ex:  # PNCP fora do ar ou limitando: segue com o que já está no banco
            print("lista do PNCP falhou; seguindo com as licitações já salvas:", ex)
            lista = []
            db.registrar_fonte(conn, "PNCP", False, ex, cid)
        conn.commit()
        conn = db.viva(conn)
        novas, alteradas = gravar_compras(conn, lista)
        try:  # M2A: as dispensas aparecem lá semanas antes de chegar ao PNCP
            m_novas, m_atual, m_junt = m2a.sincronizar(conn, ["CE"] + estados.de_fora(cfg))
            novas += m_novas
            print(f"M2A: {len(m_novas)} novas, {len(m_atual)} atualizadas, {m_junt} já chegaram ao PNCP")
            db.registrar_fonte(conn, "M2A pública", True, f"{len(m_novas)} novas, {len(m_atual)} atualizadas", cid)
        except Exception as ex:
            conn = db.recuperar(conn)
            print("M2A falhou:", ex)
            db.registrar_fonte(conn, "M2A pública", False, ex, cid)
        conn.commit()
        try:
            fora = estados.coletar(conn, cfg, mods, gravar_compras) if lista else None  # PNCP fora do ar: nem tenta
            conn = db.viva(conn)
            if fora:
                novas += fora[0]
                db.registrar_fonte(conn, "PNCP (outros estados)", not fora[2], fora[1], cid)
        except Exception as ex:
            conn = db.recuperar(conn)
            print("outros estados falhou:", ex)
            db.registrar_fonte(conn, "PNCP (outros estados)", False, ex, cid)
        conn.commit()
        try:
            print("situação relida no PNCP: %s de %s" % reler_paradas(conn))
        except Exception as ex:
            conn = db.recuperar(conn)
            print("releitura da situação falhou:", ex)
        n_itens = baixar_itens(conn)
        try:
            print("duplicadas escondidas:", duplicadas.marcar(conn))
        except Exception as ex:
            conn = db.recuperar(conn)
            print("duplicadas falhou:", ex)
        n_match = 0
        if servicos.PRODUTOS_LIGADO:  # preços de referência e casamento de itens: só servem para produtos
            try:  # referências com as regras atuais (rápido: só recalcula as medianas do histórico já gravado)
                from . import precos
                precos.recalcular_refs(conn)
            except Exception as ex:
                conn = db.recuperar(conn)
                print("referências não recalculadas:", ex)
            n_match = match.recalcular(conn, cfg)
        conn.commit()
        baixar_arquivos(conn)
        try:
            anx = portal_ce.sincronizar(conn)
            print("portal CE (anexos das cotações do Estado): %s baixadas, %s falharam" % anx)
            res = portal_ce.resultados(conn)
            print("portal CE (vencedor das cotações do Estado): %s com vencedor, %s falharam" % res)
            falhou = anx[1] + res[1]
            db.registrar_fonte(conn, "Licitaweb (Estado)", not falhou or (anx[0] + res[0]) > 0,
                               f"{anx[0]} anexos, {res[0]} vencedores" + (f"; o portal do Estado não abriu {falhou} cotação(ões), tenta de novo em algumas horas" if falhou else ""), cid)
        except Exception as ex:
            conn = db.recuperar(conn)
            print("portal CE falhou:", ex)
            db.registrar_fonte(conn, "Licitaweb (Estado)", False, ex, cid)
        conn.commit()
        n_julg = julgamento.classificar_pendentes(conn)
        try:  # valor total escrito no edital/TR (serviço contínuo: o PNCP às vezes tem só o valor mensal)
            conn = julgamento._viva(conn)
            print("valor do edital lido em", valor_edital.ler_pendentes(conn), "licitações")
        except Exception as ex:
            print("valor do edital falhou:", ex)
        # a leitura dos editais pode ter levado minutos com esta conexão parada: abre outra para o resto da rodada
        try:
            conn.close()
        except Exception:
            pass
        conn = db.conectar()
        try:  # estado dos módulos e requisitos cumpridos vêm do manifesto do sistema
            r = modulos.sincronizar(conn)
            if r:
                print("manifesto do sistema:", r.get("erro") or f"{r.get('modulos')} módulos, {r.get('requisitos')} requisitos")
        except Exception as ex:
            conn = db.recuperar(conn)
            print("manifesto do sistema falhou:", ex)
        if telegram.chat_id(conn):
            alertas = alertar_novas(conn, cfg, primeira)
            try:
                alertas += calendario.alertar(conn, telegram.enviar, PAINEL)
            except Exception as ex:
                conn = db.recuperar(conn)
                print("alerta de prazos falhou:", ex)
            try:
                alertas += alertar_sistemas(conn, cfg)
            except Exception as ex:
                conn = db.recuperar(conn)
                print("alerta de sistemas falhou:", ex)
            resumo_manha(conn, cfg)
        else:
            alertas = 0  # sem Telegram ligado: não acumula alertas antigos
            conn.execute("UPDATE compras SET notificado=true WHERE encerramento > %s", (db.agora(),))
            ops = [o["id"] for o in modulos.abertas(conn, cfg, ufs=list(estados.NOMES)) if o["situacao"] == "pode"]
            conn.execute("UPDATE compras SET notificado_sistema=true WHERE id = ANY(%s)", (ops,))
        try:
            from . import raiox
            if raiox.LIGADO:
                print("raio-x:", raiox.atualizar(conn), "itens com resultado")
        except Exception as ex:
            conn = db.recuperar(conn)
            print("raio-x falhou:", ex)
        try:  # depois do raio-x, que acabou de trazer os resultados: ganhou, perdeu e a etapa de cada uma
            print("etapas:", etapas.rodada(conn, cfg, telegram.enviar), "licitações mudaram de etapa")
        except Exception as ex:
            conn = db.recuperar(conn)
            print("etapas falhou:", ex)
        com_match = conn.execute("SELECT count(DISTINCT compra_id) FROM matches").fetchone()[0]
        conn.execute("UPDATE coletas SET fim=now(), novas=%s, com_match=%s, alertas=%s WHERE id=%s",
                     (len(novas), com_match, alertas, cid))
        conn.commit()
        print(f"abertas={len(lista)} novas={len(novas)} alteradas={len(alteradas)} itens_baixados={n_itens} "
              f"matches={n_match} compras_com_match={com_match} tipo_disputa_lido={n_julg} alertas={alertas}")
    except Exception:
        conn = db.recuperar(conn)
        conn.execute("UPDATE coletas SET fim=now(), erro=%s WHERE id=%s", (traceback.format_exc()[-2000:], cid))
        conn.commit()
        raise


if __name__ == "__main__":
    rodar()
