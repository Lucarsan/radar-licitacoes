"""Licitações publicadas duas vezes no PNCP.

Acontece de dois jeitos:
  - o órgão publica de novo por engano (Caucaia: 196/2026 e 197/2026, mesmo processo, mesmo link, mesmos itens);
  - o Estado lança pelo sistema dele e também pelo Compras.gov.br (mesmo processo, um com pontos e outro sem).
Cada uma tem um número de controle próprio no PNCP, então o radar via duas. Aqui elas são agrupadas e só uma
(a principal) aparece nas listas e nos alertas; as outras ficam com `duplicata_de` apontando para a principal.

Mesma licitação = mesmo CNPJ do órgão, mesmo valor estimado (sigiloso: mesmo nº de itens) e
  (mesmo número de processo, ignorando pontos/barras/espaços — o prazo pode ter mudado na republicação)
  ou (mesmo link da plataforma e mesmo prazo de proposta)
  ou (mesmo número da licitação na mesma modalidade e mesmo prazo de proposta).
"""
import re

from . import db, m2a


def _proc(p):
    return re.sub(r"[^0-9A-Z]", "", (p or "").upper())


def _link(u):
    u = (u or "").strip().rstrip("/")
    # link genérico (só o domínio ou a página inicial do portal) não identifica a licitação
    return u if len(re.sub(r"^https?://[^/]+", "", u)) > 8 else ""


def _numero(numero, ano):
    m = re.match(r"^\D*0*(\d{1,15})(?:\s*/\s*(\d{4}))?\D*$", (numero or "").strip())
    if not m or (m.group(2) and ano and int(m.group(2)) != int(ano)):
        return None
    return (int(m.group(1)), int(ano or m.group(2) or 0))


def _chaves(r):
    cid, cnpj, proc, link, enc, valor = r[:6]
    v = round(float(valor or 0), 2)
    # orçamento sigiloso (valor 0): o valor não diferencia; exige também o mesmo número de itens
    base = (cnpj, enc, v) if v else (cnpj, enc, 0, "itens", r[9] or 0)
    out = []
    if _proc(proc) and len(_proc(proc)) >= 5:
        # mesmo processo não depende do prazo: o órgão costuma republicar corrigindo o texto e mudando o
        # horário (Crato, agenda permanente: 13:30 e depois 14:00, mesmo processo e mesmo valor)
        out.append(base[:1] + base[2:] + ("p", _proc(proc)))
    num = _numero(r[12], r[13])
    if num:
        # mesmo número de pregão/dispensa: a Prefeitura de Fortaleza publica pelo sistema dela ("114/2026", processo
        # "114/2026") e pelo Compras.gov.br ("114", processo "P284355/2026")
        out.append(base + ("n", r[14], num))
    if _link(link):
        out.append(base + ("l", _link(link)))
    # a mesma licitação lida na M2A e depois no PNCP: o PNCP guarda o link da M2A (mesmo uuid do processo),
    # ou a página da M2A já aponta para o PNCP (gravado em `processo` como "PNCP cnpj/ano/seq")
    u = m2a.uuid_do_link(link)
    if u:
        out.append(("m2a", u))
    if cid.startswith(m2a.PREFIXO):
        mp = re.match(r"PNCP (\d{14})/(\d{4})/(\d+)$", proc or "")
        if mp:
            out.append(("pncp", mp.group(1), int(mp.group(2)), int(mp.group(3))))
    elif cnpj and r[15]:
        out.append(("pncp", cnpj, int(r[13] or 0), int(r[15])))
    return out


def _m2a_pelo_processo(rows):
    """[(id M2A, id PNCP)] quando o PNCP só guarda a página inicial da M2A (sem o uuid): mesmo prazo e o número da M2A
    igual ao processo do PNCP ou começo dele (Pires Ferreira: "PMPF.01.261126.PE" e "PMPF.01.261126.PE.SME")."""
    out = []
    pncp = [(r[0], r[4], _proc(r[2])) for r in rows if not r[0].startswith(m2a.PREFIXO)]
    for r in rows:
        n = _proc(r[12])
        if not r[0].startswith(m2a.PREFIXO) or len(n) < 10:
            continue
        achou = [cid for cid, enc, p in pncp if enc == r[4] and p.startswith(n)]
        if len(achou) == 1:
            out.append((r[0], achou[0]))
    return out


def _inteiro(p):
    m = re.match(r"\D*0*(\d+)", p or "")
    return int(m.group(1)) if m else None


def _sem_valor(rows):
    """[(id, id)] republicada para pôr o valor: uma saiu com valor 0 e a outra não (CREF15-PI, dispensa 011/2026). Mesmo
    órgão, modalidade, prazo, número da licitação e número do processo ("045/2026" e "45")."""
    por = {}
    for r in rows:
        num, proc = _numero(r[12], r[13]), _inteiro(r[2])
        if num and proc and r[1]:
            por.setdefault((r[1], r[14], r[4], num, proc), []).append(r)
    return [(a[0], g[0][0]) for g in por.values() if any(not float(r[5] or 0) for r in g) for a in g[1:]]


def _republicada(rows):
    """[(id, id)] o mesmo pregão publicado por dois sistemas com prazo e valor diferentes (Colinas/RS, pregão 14/2026: o sistema
    da prefeitura lançou 04/01 e R$ 585 mil, o Portal de Compras Públicas lançou 12/01 e R$ 521 mil, e o edital confirma a segunda).
    Mesmo órgão, modalidade, ano, número da licitação e número do processo."""
    por = {}
    for r in rows:
        num, proc = _numero(r[12], r[13]), _inteiro(r[2])
        if num and proc and r[1] and not r[0].startswith(m2a.PREFIXO):
            por.setdefault((r[1], r[14], num, proc), []).append(r[0])
    return [(a, g[0]) for g in por.values() for a in g[1:]]


def marcar(conn):
    """Recalcula as duplicatas das licitações abertas. Devolve quantas ficaram escondidas."""
    rows = conn.execute("""
        SELECT c.id, c.cnpj, c.processo, c.link_origem, c.encerramento, c.valor_estimado,
               EXISTS (SELECT 1 FROM acompanhamento a WHERE a.compra_id=c.id) acomp,
               EXISTS (SELECT 1 FROM participacao p WHERE p.compra_id=c.id) part,
               c.link_origem ILIKE '%%cnetmobile%%' OR c.plataforma = 'Compras.gov.br' gov,
               (SELECT count(*) FROM compra_itens ci WHERE ci.compra_id=c.id) n_itens,
               c.publicado, c.valor_edital_tipo IS NOT NULL valor_lido, c.numero, c.ano, c.modalidade_id, c.seq,
               """ + db.VIVA_SQL + """ viva,
               EXISTS (SELECT 1 FROM exigencias_lidas e, jsonb_array_elements(CASE jsonb_typeof(e.dados->'capa'->'sessao')
                         WHEN 'array' THEN e.dados->'capa'->'sessao' ELSE '[]' END) s
                       WHERE e.compra_id = c.id AND abs((s->>0)::date - c.encerramento::date) <= 2) data_bate
        FROM compras c WHERE c.encerramento > %s AND c.encerramento IS NOT NULL""", (db.agora(),)).fetchall()
    # união das licitações que compartilham alguma chave
    pai = {r[0]: r[0] for r in rows}

    def raiz(x):
        while pai[x] != x:
            pai[x] = pai[pai[x]]
            x = pai[x]
        return x

    dono = {}
    for r in rows:
        for k in _chaves(r):
            if k in dono:
                pai[raiz(r[0])] = raiz(dono[k])
            else:
                dono[k] = r[0]
    for a, b in _m2a_pelo_processo(rows) + _sem_valor(rows) + _republicada(rows):
        pai[raiz(a)] = raiz(b)
    grupos = {}
    for r in rows:
        grupos.setdefault(raiz(r[0]), []).append(r)
    marcas = {}
    for g in grupos.values():
        if len(g) == 1:
            marcas[g[0][0]] = None
            continue
        # principal: a que você já acompanha ou cotou; depois a do Compras.gov.br (onde roda a disputa),
        # a com mais itens, a com valor no PNCP, a com valor do edital lido e a publicada por último (costuma ser a corrigida)
        # a lida na M2A perde sempre para a do PNCP (lá estão os resultados); o acompanhamento passa para a do PNCP
        # a que tem o prazo igual à data escrita no edital ganha da que não tem
        # a revogada nunca esconde a que ainda está valendo
        g.sort(key=lambda r: (r[16], not r[0].startswith(m2a.PREFIXO), r[6], r[7], r[17], bool(r[8]), r[9] or 0, bool(r[5]), r[11],
                              r[10] or db.agora()), reverse=True)
        marcas[g[0][0]] = None
        for r in g[1:]:
            marcas[r[0]] = g[0][0]
    conn.execute("CREATE TEMP TABLE IF NOT EXISTS _dup (id text, de text) ON COMMIT DROP")
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO _dup VALUES (%s,%s)", list(marcas.items()))
    conn.execute("""UPDATE compras c SET duplicata_de = d.de FROM _dup d
                    WHERE c.id = d.id AND c.duplicata_de IS DISTINCT FROM d.de""")
    # acompanhamento e prazos marcados na cópia da M2A passam para a do PNCP
    conn.execute("""UPDATE acompanhamento a SET compra_id = d.de FROM _dup d
                    WHERE a.compra_id = d.id AND d.de IS NOT NULL AND d.id LIKE %s
                      AND NOT EXISTS (SELECT 1 FROM acompanhamento x WHERE x.compra_id = d.de)""", (m2a.PREFIXO + "%",))
    conn.execute("""UPDATE prazos p SET compra_id = d.de FROM _dup d
                    WHERE p.compra_id = d.id AND d.de IS NOT NULL AND d.id LIKE %s""", (m2a.PREFIXO + "%",))
    conn.execute("""UPDATE contratos t SET compra_id = d.de FROM _dup d
                    WHERE t.compra_id = d.id AND d.de IS NOT NULL AND d.id LIKE %s
                      AND NOT EXISTS (SELECT 1 FROM contratos x WHERE x.compra_id = d.de)""", (m2a.PREFIXO + "%",))
    conn.execute("""UPDATE compras p SET notificado_sistema = true FROM compras d
                    WHERE d.duplicata_de = p.id AND d.id LIKE %s AND d.notificado_sistema AND NOT p.notificado_sistema""",
                 (m2a.PREFIXO + "%",))
    # alerta já mandado por uma cópia vale para a principal (não avisa duas vezes no Telegram)
    conn.execute("""UPDATE compras p SET notificado = true FROM compras d
                    WHERE d.duplicata_de = p.id AND d.notificado AND NOT p.notificado""")
    # descartada ou selecionada numa cópia vale para a principal: a licitação não volta ao radar porque o órgão publicou de novo
    conn.execute("""UPDATE compras p SET descartada = true, motivo_descarte = d.motivo_descarte FROM compras d
                    WHERE d.duplicata_de = p.id AND d.descartada AND NOT p.descartada AND NOT p.selecionada""")
    conn.execute("""UPDATE compras p SET selecionada = true FROM compras d
                    WHERE d.duplicata_de = p.id AND d.selecionada AND NOT p.selecionada AND NOT p.descartada""")
    conn.commit()
    return sum(1 for v in marcas.values() if v)
