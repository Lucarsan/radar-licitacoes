"""Lê os relatórios de julgamento e habilitação da Compras.gov.br (o ZIP "Todos os relatórios e termos").

Cada PDF `relatorio-julg-hab-...-grupoN.pdf` ou `...-item-N.pdf` traz, por grupo ou item:
valor estimado, situação, quem foi aceito e habilitado com o melhor lance, a lista de propostas de cada
fornecedor (valor ofertado no fim da disputa, proposta inicial, UF, situação: habilitado, inabilitado,
desclassificada), por item a marca e o modelo ofertados, e o chat do grupo/item com o pregoeiro.
"""
import io
import re
import zipfile
from datetime import datetime

_CNPJ = r"\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}"
_VAL = r"R\$\s*([\d.]+,\d+)\s*\((unit[áa]rio|total)\)"
_QUANDO = re.compile(r"(\d{2}/\d{2}/\d{4}) às (\d{2}:\d{2}:\d{2})")
_LIXO = [re.compile(p) for p in (
    r"^\s*\d{2}/\d{2}/\d{4} \d{2}:\d{2}\s+\d+ de \d+\s*$",
    r"^\s*UASG \d+\s+.*\d+/\d{4}\s*$",
    r"^\s*Fornecedor\s+Valor ofertado\s+Situação\s*$",
    r"^\s*Data/Hora\s+Descrição\s*$",
    r"^\s*(Benefício Me/Epp|Equidade de gênero|Programa de integridade): Conforme",
)]


def _num(s):
    return float(s.replace(".", "").replace(",", ".")) if s else None


def texto_pdf(dados):
    from pypdf import PdfReader
    r = PdfReader(io.BytesIO(dados))
    return "\n".join(p.extract_text(extraction_mode="layout") for p in r.pages)


def _limpar(texto):
    return [l.rstrip() for l in texto.splitlines() if not any(p.search(l) for p in _LIXO)]


def _propostas(linhas, item):
    """Blocos de fornecedor dentro de 'Propostas do ...'."""
    blocos, atual = [], None
    for l in linhas:
        m = re.match(rf"^\s*({_CNPJ}) - (.+?)\s*$", l)
        if m:
            atual = dict(cnpj=m.group(1), linhas=[], nome=[m.group(2)])
            blocos.append(atual)
            continue
        if atual is not None:
            atual["linhas"].append(l)
    out = []
    for b in blocos:
        ls = b["linhas"]
        nome = b["nome"]
        for l in ls:  # o nome continua nas linhas antes de "Benefício"
            s = l.strip()
            if not s or s.startswith(("Benefício", "Equidade", "Programa", "UF ")) or "R$" in s:
                break
            nome.append(s)
        txt = "\n".join(ls)
        antes = txt.split("Valor proposta:")[0]
        vals = re.findall(_VAL, antes)
        pv = re.search(r"Valor proposta:\s*" + _VAL, txt)
        neg = re.search(r"Valor negociado:[ \t]*" + _VAL, txt)
        palavras = " ".join(txt.split()).lower()
        if "inabilitado" in palavras:
            sit = "inabilitado"
        elif "desclassificad" in palavras:
            sit = "desclassificada"
        elif re.search(r"\bhabilitado\b", palavras):
            sit = "habilitado"
        elif "aceit" in palavras:
            sit = "aceita"
        else:
            sit = None
        unit = [v for v, k in vals if k.startswith("unit")]
        tot = [v for v, k in vals if k == "total"]
        marca = re.search(r"Marca/Fabricante:[ \t]*(.*?)[ \t]*$", txt, re.M)
        modelo = re.search(r"Modelo/versão:[ \t]*(.*?)[ \t]*$", txt, re.M)
        uf = re.search(r"UF endereço:\s*([A-Z]{2})", txt)
        qtd = re.search(r"Quantidade ofertada:\s*([\d.,]+)", txt)
        out.append(dict(
            cnpj=b["cnpj"], nome=" ".join(" ".join(nome).split()),
            uf=uf.group(1) if uf else None,
            me=bool(re.search(r"Benefício Me/Epp:\s*Sim", txt)),
            ofertado=_num((unit or tot or [None])[0]) if item else _num((tot or [None])[0]),
            proposta=_num(pv.group(1)) if pv else None,
            negociado=_num(neg.group(1)) if neg and neg.group(1) else None,
            situacao=sit,
            marca=marca.group(1).strip() if marca else None,
            modelo=modelo.group(1).strip() if modelo else None,
            qtd=_num(qtd.group(1)) if qtd else None,
        ))
    return out


def _chat(linhas):
    """Mensagens do chat: blocos separados por linha em branco; o texto fica à direita da data."""
    col = None
    msgs, bloco = [], []

    def fecha():
        if not bloco:
            return
        quando, autor, partes = None, [], []
        for l in bloco:
            m = _QUANDO.search(l)
            c = col or 60
            if m and m.start() < c:
                quando = datetime.strptime(m.group(1) + " " + m.group(2), "%d/%m/%Y %H:%M:%S")
                esq, dir_ = l[:m.start()], l[m.end():]
            else:
                esq, dir_ = l[:c - 2], l[c - 2:]
            if esq.strip():
                autor.append(esq.strip())
            if dir_.strip():
                partes.append(dir_.strip())
        texto = " ".join(" ".join(partes).split())
        if texto:
            a = " ".join(" ".join(autor).split())
            msgs.append(dict(quando=quando, autor=a or "Sistema", texto=texto))
        bloco.clear()

    for l in linhas:
        if re.match(r"^\s*Responsável\s+Data/Hora\s+Mensagem", l):
            fecha()
            col = l.index("Mensagem")
            continue
        if not l.strip():
            fecha()
            continue
        bloco.append(l)
    fecha()
    return msgs


def ler(texto):
    """Um relatório julg-hab (texto do PDF) → dict com lotes (grupos/itens), itens, propostas e chats."""
    ls = _limpar(texto)
    cab = "\n".join(ls[:30])
    res = dict(uasg=None, numero=None, lotes=[], itens=[], chat_compra=[])
    m = re.search(r"UASG (\d+)", texto)
    res["uasg"] = m.group(1) if m else None
    m = re.search(r"PREG[ÃA]O (\d+/\d{4})", texto)
    res["numero"] = m.group(1) if m else None
    m = re.search(r"Modo de disputa:[ \t]*(.+?)[ \t]*$", cab, re.M)
    res["modo"] = m.group(1) if m else None

    # corta em seções
    secoes, atual = [], None
    for l in ls:
        s = l.strip()
        g = re.match(r"^Grupo (\d+)$", s)
        it = re.match(r"^Item (\d+)(?: do Grupo G(\d+))? - (.+)$", s)
        ch = re.match(r"^Mensagens do chat d[oa] (compra|Grupo G(\d+)|Item (\d+))", s, re.I)
        ev = re.match(r"^Eventos d[oa] ", s)
        if g:
            atual = dict(tipo="grupo", lote=f"G{g.group(1)}", linhas=[])
        elif it:
            atual = dict(tipo="item", item=int(it.group(1)), lote=f"G{it.group(2)}" if it.group(2) else None,
                         nome=it.group(3).strip(), linhas=[])
        elif ch:
            alvo = ch.group(1).lower()
            atual = dict(tipo="chat", lote=(f"G{ch.group(2)}" if ch.group(2) else
                                            (f"I{ch.group(3)}" if ch.group(3) else None)), linhas=[])
        elif ev:
            atual = dict(tipo="eventos", linhas=[])
        else:
            if atual is not None:
                atual["linhas"].append(l)
            continue
        secoes.append(atual)

    for s in secoes:
        txt = "\n".join(s["linhas"])
        corrido = " ".join(txt.split())
        if s["tipo"] in ("grupo", "item"):
            est = re.search(r"Valor estimado:\s*" + _VAL, txt)
            cab_s = txt.split("Aceito e")[0].split("Propostas do")[0]
            est_tot = re.findall(r"R\$\s*([\d.]+,\d+)\s*\(total\)", cab_s)
            sit = re.search(r"Situação:[ \t]*(.+?)[ \t]*$", txt, re.M)
            corrido = re.sub(r"(\d{4}-)\s+(\d{2})\b", r"\1\2", corrido)
            venc = re.search(r"(?:Aceito e Habilitado|Adjudicado|Homologado|Aceito)[^,]*? para (.+?), CNPJ (" + _CNPJ + r"), melhor lance: R\$\s*([\d.]+,\d+)", corrido)
            qtd = re.search(r"Quantidade:\s*([\d.,]+)", txt)
            un = re.search(r"Unidade de fornecimento:[ \t]*(.+?)(?:\s{2,}|$)", txt, re.M)
            props = _propostas(txt.split("Propostas do", 1)[1].splitlines() if "Propostas do" in txt else [],
                               item=s["tipo"] == "item")
            d = dict(lote=s.get("lote"), situacao=sit.group(1) if sit else None,
                     estimado=_num(est.group(1)) if est else None,
                     estimado_total=_num(est_tot[0]) if est_tot else None,
                     vencedor=" ".join(venc.group(1).split()) if venc else None,
                     vencedor_cnpj=venc.group(2) if venc else None,
                     melhor_lance=_num(venc.group(3)) if venc else None,
                     propostas=props)
            if s["tipo"] == "grupo":
                res["lotes"].append(d)
            else:
                desc = re.search(r"^\s*(\S.*?)\s*$", txt, re.M)
                d.update(numero=s["item"], nome=s["nome"], descricao=desc.group(1) if desc else "",
                         quantidade=_num(qtd.group(1)) if qtd else None, unidade=un.group(1) if un else None)
                res["itens"].append(d)
        elif s["tipo"] == "chat":
            msgs = _chat(s["linhas"])
            if s["lote"]:
                alvo = next((x for x in res["lotes"] if x["lote"] == s["lote"]), None)
                if s["lote"].startswith("I"):
                    alvo = {"lote": s["lote"], "chat": []}
                    res.setdefault("chats_item", []).append(alvo)
                if alvo is None:
                    alvo = {"lote": s["lote"], "chat": []}
                    res.setdefault("chats_soltos", []).append(alvo)
                alvo["chat"] = msgs
            else:
                res["chat_compra"] = msgs
    # chat de item solto: liga ao item
    for c in res.pop("chats_item", []):
        n = int(c["lote"][1:])
        for it in res["itens"]:
            if it["numero"] == n and not it["lote"]:
                it["chat"] = c["chat"]
    for c in res.pop("chats_soltos", []):
        for x in res["lotes"]:
            if x["lote"] == c["lote"]:
                x["chat"] = c["chat"]
    return res


def ler_zip(dados):
    """ZIP 'Todos os relatórios e termos' (ou um PDF solto) → lista de relatórios lidos."""
    out = []
    if dados[:4] == b"%PDF":
        return [ler(texto_pdf(dados))]
    with zipfile.ZipFile(io.BytesIO(dados)) as z:
        for nome in sorted(z.namelist()):
            if "julg-hab" in nome and nome.lower().endswith(".pdf"):
                try:
                    r = ler(texto_pdf(z.read(nome)))
                    r["arquivo"] = nome.rsplit("/", 1)[-1]
                    out.append(r)
                except Exception as ex:
                    print("relatório ilegível:", nome, ex)
    return out


def _rank(props, chave):
    vs = sorted({p[chave] for p in props if p.get(chave) is not None and p.get("situacao") != "desclassificada"})
    return {v: i + 1 for i, v in enumerate(vs)}


def gravar(conn, cid, relatorios):
    """Grava participantes (por item), lotes (por grupo) e o chat em `disputa_notas`. Substitui o que veio antes desta fonte."""
    fonte = "compras.gov.br relatório"
    conn.execute("DELETE FROM participantes WHERE compra_id=%s AND fonte=%s", (cid, fonte))
    conn.execute("DELETE FROM disputa_notas WHERE compra_id=%s AND fonte=%s", (cid, fonte))
    conn.execute("DELETE FROM disputa_lotes WHERE compra_id=%s", (cid,))
    n_part = n_lotes = n_msgs = 0
    chat_compra_feito = False
    import json
    for r in relatorios:
        lotes = {x["lote"]: x for x in r["lotes"]}
        for x in r["lotes"]:
            itens_lote = [i["numero"] for i in r["itens"] if i["lote"] == x["lote"]]
            conn.execute("""INSERT INTO disputa_lotes(compra_id, lote, itens, estimado, situacao, vencedor, vencedor_cnpj,
                            melhor_lance, propostas) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                         (cid, x["lote"], itens_lote, x["estimado_total"] or x["estimado"], x["situacao"], x["vencedor"],
                          x["vencedor_cnpj"], x["melhor_lance"], json.dumps(x["propostas"], ensure_ascii=False)))
            n_lotes += 1
            if itens_lote:
                conn.execute("UPDATE compra_itens SET grupo=%s WHERE compra_id=%s AND numero = ANY(%s) AND grupo IS NULL",
                             (x["lote"], cid, itens_lote))
            for m in x.get("chat") or []:
                conn.execute("""INSERT INTO disputa_notas(compra_id, item_numero, lote, quando, autor, texto, fonte)
                                VALUES (%s,NULL,%s,%s,%s,%s,%s)""", (cid, x["lote"], m["quando"], m["autor"], m["texto"], fonte))
                n_msgs += 1
        for it in r["itens"]:
            lote = lotes.get(it["lote"]) if it["lote"] else None
            # situação e posição vêm do grupo quando a disputa é por grupo
            base = lote["propostas"] if lote else it["propostas"]
            sit_lote = {p["cnpj"]: p["situacao"] for p in base}
            val_lote = {p["cnpj"]: p["ofertado"] for p in base}
            rank = _rank(base, "ofertado")
            venc_cnpj = (lote or it)["vencedor_cnpj"]
            for p in it["propostas"]:
                s = sit_lote.get(p["cnpj"]) or p["situacao"]
                if p["cnpj"] == venc_cnpj:
                    s2 = "vencedor"
                elif s in ("inabilitado", "desclassificada"):
                    s2 = s
                elif val_lote.get(p["cnpj"]) is None:
                    s2 = "sem lance"
                else:
                    s2 = "perdeu no lance"
                motivo = None
                if lote and s2 != "vencedor":
                    vl = val_lote.get(p["cnpj"])
                    motivo = (f"disputa pelo grupo {lote['lote']}: lance do grupo "
                              f"{_brl(vl) if vl else 'nenhum'} contra {_brl(lote['melhor_lance'])} do vencedor")
                if s2 in ("inabilitado", "desclassificada"):
                    pista = _pista(lote.get("chat") if lote else it.get("chat"), p["cnpj"])
                    motivo = ((motivo + ". ") if motivo else "") + ("Motivo não vem no relatório" + (f"; no chat: {pista}" if pista else ""))
                conn.execute("""INSERT INTO participantes(compra_id,item_numero,cnpj,nome,uf,porte,valor_ofertado,valor_final,
                                posicao,situacao,motivo,marca,modelo,fonte) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                             (cid, it["numero"], p["cnpj"], p["nome"], p["uf"], "ME/EPP" if p["me"] else None,
                              p["proposta"], p["ofertado"], rank.get(val_lote.get(p["cnpj"])), s2, motivo,
                              p["marca"], p["modelo"], fonte))
                n_part += 1
            for m in it.get("chat") or []:
                conn.execute("""INSERT INTO disputa_notas(compra_id, item_numero, lote, quando, autor, texto, fonte)
                                VALUES (%s,%s,NULL,%s,%s,%s,%s)""", (cid, it["numero"], m["quando"], m["autor"], m["texto"], fonte))
                n_msgs += 1
        if not chat_compra_feito:
            for m in r["chat_compra"]:
                if m["autor"].lower().startswith("sistema") and re.search(r"encerramos|bom dia|daremos continuidade", m["texto"], re.I):
                    continue
                conn.execute("""INSERT INTO disputa_notas(compra_id, item_numero, lote, quando, autor, texto, fonte)
                                VALUES (%s,NULL,NULL,%s,%s,%s,%s)""", (cid, m["quando"], m["autor"], m["texto"], fonte))
                n_msgs += 1
            chat_compra_feito = bool(r["chat_compra"])
    return dict(lotes=n_lotes, participantes=n_part, mensagens=n_msgs)


def _pista(chat, cnpj):
    for m in reversed(chat or []):
        if cnpj in m["texto"] and "Justificativa" in m["texto"]:
            return m["texto"].split("Justificativa:", 1)[1].strip()[:220]
    return None


def _brl(v):
    if v is None:
        return "—"
    return "R$ " + f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
