"""Valor da contratação lido no edital / termo de referência.

O valor estimado do PNCP é a soma dos itens como o órgão cadastrou. Em serviço contínuo (outsourcing, locação,
limpeza, vigilância...) muitos órgãos cadastram a quantidade de UM mês, e o PNCP mostra o valor mensal enquanto o
contrato é de 12, 24 ou 30 meses. Este módulo lê o TR/edital e procura o valor total escrito lá.

Resultado (tipo):
  'meses'     o edital traz um total que é o valor do PNCP × N meses (ex.: 6.406,25 × 12 = 76.875,00): confirmado
  'igual'     o edital traz o mesmo total do PNCP
  'diferente' o edital fala em outro "valor total/global" que não fecha com o PNCP: conferir
  None        não achou valor total no edital (ou não deu para ler)
"""
import re
import time

from . import julgamento as J
from .normaliza import norm

MESES_COMUNS = {12, 24, 30, 36, 48, 60}
TOLERANCIA = 0.005          # 0,5%: arredondamentos do TR

# número em formato brasileiro: 76.875,0000 · 6.406,25 · 1680,00
_NUM = re.compile(r"(?<![\d.,])(\d{1,3}(?:\.\d{3})+|\d+),(\d{2,4})(?![\d,])")
# rótulos de total; o número precisa vir logo depois (sem outro valor no meio)
_ROTULO = re.compile(
    r"(?:VALOR|PRECO|CUSTO) (?:TOTAL|GLOBAL|ANUAL|ESTIMADO)|TOTAL GERAL|VALOR MAXIMO (?:GLOBAL|TOTAL|ACEITAVEL DA CONTRATACAO)"
    r"|TOTAL (?:DO|DA) (?:LOTE|GRUPO|CONTRATACAO|LICITACAO|CONTRATO)|TOTAL ESTIMADO")
_LOTE = re.compile(r"(?:VALOR )?TOTAL (?:DO|DA) (?:LOTE|GRUPO) (?:N )?0*(\d{1,2})\b")
_MESES_TXT = re.compile(r"\b(\d{1,2}) ?(?:\([A-Z ]+\) )?MESES\b")
# itens/linhas de tabela costumam ter rótulo "VALOR TOTAL" no cabeçalho da coluna; o rótulo só vale se estiver perto
_JANELA = 90


def _valor(inteiro, dec):
    return float(inteiro.replace(".", "") + "." + dec)


def _candidatos(t):
    """[(valor, rotulado, trecho, lote)] de todos os números com centavos do texto normalizado."""
    nums = list(_NUM.finditer(t))
    out = []
    ant_fim = 0
    for m in nums:
        v = _valor(m.group(1), m.group(2))
        antes = t[max(ant_fim, m.start() - _JANELA):m.start()]
        rot = None
        for r in _ROTULO.finditer(antes):
            rot = r
        lote = None
        if rot:
            lm = None
            for x in _LOTE.finditer(antes):
                lm = x
            lote = int(lm.group(1)) if lm else None
        trecho = t[max(0, m.start() - 70):m.end() + 5].strip()
        out.append((v, bool(rot), trecho, lote))
        ant_fim = m.end()
    return out


def _meses_citados(t):
    return {int(x) for x in _MESES_TXT.findall(t) if 1 < int(x) <= 60}


def _multiplo(v, base, meses_txt):
    if not base or base <= 0 or v <= base * 1.5:
        return None
    k = v / base
    n = round(k)
    if n < 2 or abs(k - n) / n > TOLERANCIA:
        return None
    if n in MESES_COMUNS or n in meses_txt:
        return n
    return None


def analisar(texto, pncp):
    """(tipo, valor, meses, trecho) para o texto de um arquivo."""
    t = norm(texto)
    pncp = float(pncp or 0)
    cands = _candidatos(t)
    meses_txt = _meses_citados(t)
    rot = [c for c in cands if c[1]]
    # soma dos totais por lote (o PNCP soma todos os lotes)
    lotes = {}
    for v, _, tr, lote in rot:
        if lote is not None and lote not in lotes:
            lotes[lote] = (v, tr)
    if len(lotes) > 1:
        soma = sum(v for v, _ in lotes.values())
        from .fmt import brl
        rot = rot + [(soma, True, "soma dos lotes: " + " + ".join(f"lote {k} {brl(v)}" for k, (v, _) in sorted(lotes.items())), None)]
    # 1) total rotulado que é o valor do PNCP × meses
    for grupo in (rot, cands):
        achados = [(v, _multiplo(v, pncp, meses_txt), tr) for v, _, tr, _ in grupo]
        achados = [a for a in achados if a[1]]
        if achados:
            v, n, tr = max(achados, key=lambda a: a[0])
            return "meses", v, n, tr
    if not rot:
        return None, None, None, None
    # 2) o edital confirma o valor do PNCP
    if pncp and any(abs(v - pncp) / pncp <= TOLERANCIA for v, *_ in rot):
        v, _, tr, _ = next(c for c in rot if abs(c[0] - pncp) / pncp <= TOLERANCIA)
        return "igual", v, None, tr
    # 3) outro total: o maior rotulado acima do PNCP (o total da contratação costuma ser o maior valor rotulado)
    maiores = [c for c in rot if c[0] > pncp * 1.05] if pncp else rot
    if maiores:
        v, _, tr, _ = max(maiores, key=lambda c: c[0])
        return "diferente", v, None, tr
    return None, None, None, None


# ------------------------------------------------------------------ arquivos
_ORDEM = [("TERMO DE REFERENCIA", 0), (r"\bTR\b", 0), ("EDITAL", 1), ("PROPOSTA", 2), ("ESTUDO TECNICO", 3),
          ("PLANILHA", 2), ("ORCAMENTO", 2), ("ANEXO", 4)]
_NAO = re.compile(r"MINUTA D[AO] (?:ATA|CONTRATO)|DECLARACAO|JUSTIFICATIVA|IMPUGNACAO|ESCLARECIMENTO|PARECER|PORTARIA")


def _ordem(titulo, tipo):
    s = norm(f"{titulo} {tipo}")
    if tipo == "anexado":
        return -1
    if _NAO.search(s):
        return 9
    for p, o in _ORDEM:
        if re.search(p, s):
            return o
    return 5


OCR_MAX_PAGINAS = 100   # edital escaneado: o TR com a tabela de itens costuma ficar no meio (Brejo Santo: pág. 26 de 72)


def ler_arquivos(arquivos, pncp, max_arquivos=4, prazo_s=60, ao_ler=None, ocr=False):
    """(tipo, valor, meses, trecho, fonte). arquivos = [(titulo, tipo, url ou bytes)].
    ao_ler(texto, nome): chamado com o texto de cada PDF lido (para ler outras coisas do mesmo download).
    ocr: lê por OCR os PDFs escaneados (só no robô do GitHub, que tem o tesseract; leva ~1 min por edital)."""
    inicio = time.time()
    ocr = ocr and J.ocr_disponivel()
    por_ocr = 0
    fila = sorted([a for a in arquivos if a[2] and _ordem(a[0], a[1]) < 9], key=lambda a: _ordem(a[0], a[1]))
    melhor, lidos, escaneados = None, 0, 0
    for titulo, _, url in fila[:max_arquivos]:
        if time.time() - inicio > prazo_s:
            break
        try:
            dados = J.baixar(url)
        except Exception:
            continue
        if not dados or len(dados) > J.MAX_PDF:
            continue
        for nome, pdf in J._pdfs(dados, titulo):
            texto = _texto(pdf)
            if J._escaneado(texto) and ocr:
                # as páginas do OCR vêm separadas por \f (o leitor de itens usa isso para tirar cabeçalho/rodapé)
                texto = J._ocr(pdf, OCR_MAX_PAGINAS, psm="6")
                por_ocr += 1
            if J._escaneado(texto):
                escaneados += 1
                continue
            lidos += 1
            if ao_ler:
                try:
                    ao_ler(texto, nome)
                except Exception as ex:  # noqa: BLE001
                    print("leitura extra do edital falhou", nome, ex, flush=True)
            tipo, v, n, tr = analisar(texto, pncp)
            if tipo in ("meses", "igual"):
                return tipo, v, n, tr, nome
            if tipo and not melhor:
                melhor = (tipo, v, n, tr, nome)
    if melhor:
        return melhor
    if lidos:
        return None, None, None, None, "edital lido; nenhum valor total escrito"
    if escaneados:
        return None, None, None, None, "edital escaneado (imagem; OCR não leu)" if por_ocr else "edital escaneado (imagem)"
    return None, None, None, None, "não lido"


def _texto(pdf):
    """Só o texto do PDF, sem OCR (o valor costuma estar em PDF de texto; OCR aqui deixaria o robô lento)."""
    import io
    from pypdf import PdfReader
    try:
        rd = PdfReader(io.BytesIO(pdf))
        return "\n".join((pg.extract_text() or "") for i, pg in enumerate(rd.pages) if i < J.MAX_PAGINAS)
    except Exception:
        return ""


# ------------------------------------------------------------------ banco
def _arquivos(conn, cid, cnpj, ano, seq):
    from . import pncp
    arqs = conn.execute("SELECT titulo, tipo, url FROM compra_arquivos WHERE compra_id=%s ORDER BY seq", (cid,)).fetchall()
    if not arqs:
        try:
            for a in pncp.arquivos(cnpj, ano, seq):
                if a.get("statusAtivo") is False:
                    continue
                conn.execute("INSERT INTO compra_arquivos VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                             (cid, a.get("sequencialDocumento"), a.get("titulo"), a.get("tipoDocumentoNome"), a.get("url")))
            conn.execute("UPDATE compras SET arquivos_ok=true WHERE id=%s", (cid,))
            conn.commit()
        except Exception:
            return None
        arqs = conn.execute("SELECT titulo, tipo, url FROM compra_arquivos WHERE compra_id=%s ORDER BY seq", (cid,)).fetchall()
    anex = [(f"anexado: {r[0]}", "anexado", bytes(r[1])) for r in conn.execute(
        "SELECT nome, dados FROM compra_anexos WHERE compra_id=%s ORDER BY id DESC", (cid,)).fetchall()]
    return anex + list(arqs)


def ler(conn, cid, ocr=False):
    """Lê e grava o valor do edital de uma licitação. Devolve a conexão (pode ser nova, se o banco derrubou a antiga).
    ocr=True (robô do GitHub): os PDFs escaneados também são lidos, por OCR."""
    from . import subitens
    r = conn.execute("SELECT cnpj, ano, seq, valor_estimado FROM compras WHERE id=%s", (cid,)).fetchone()
    if not r:
        return conn
    n_pncp = conn.execute("SELECT count(*) FROM compra_itens WHERE compra_id=%s", (cid,)).fetchone()[0]
    arqs = _arquivos(conn, cid, r[0], r[1], r[2])
    conn.commit()   # download dos PDFs pode demorar: sem transação aberta
    sub = {}

    def ao_ler(texto, nome):
        # PNCP com um item genérico ("serviço gráfico", qtd 1): os produtos e quantidades estão na tabela do TR
        if n_pncp <= 5:
            linhas = subitens.detalhamento_ocr(texto) if "\f" in texto else subitens.detalhamento(texto)
            if subitens.vale_a_pena(n_pncp, linhas) and len(linhas) > len(sub.get("linhas", [])):
                sub.update(linhas=linhas, fonte=nome)

    if arqs is None:
        tipo, v, n, tr, fonte = None, None, None, None, "não lido: o PNCP não respondeu"
    elif not arqs:
        tipo, v, n, tr, fonte = None, None, None, None, "nenhum arquivo publicado"
    else:
        tipo, v, n, tr, fonte = ler_arquivos(arqs, r[3], ao_ler=ao_ler, ocr=ocr, prazo_s=240 if ocr else 60)
        if n_pncp <= 5 and not sub and tipo in ("meses", "igual"):
            # o valor saiu do 1º arquivo, mas a tabela pode estar no TR ou em outro anexo: lê os demais
            ler_arquivos(arqs, None, ao_ler=ao_ler, ocr=ocr)
    conn = J._viva(conn)
    if arqs is not None:
        if sub:
            subitens.gravar(conn, cid, sub["linhas"], sub["fonte"])
        conn.execute("UPDATE compras SET subitens_ok=true WHERE id=%s", (cid,))
    conn.execute("""UPDATE compras SET valor_edital=%s, valor_edital_tipo=%s, valor_edital_meses=%s,
                    valor_edital_trecho=%s, valor_edital_fonte=%s, valor_edital_ok=true, valor_edital_em=now()
                    WHERE id=%s""", (v, tipo, n, (tr or "")[:300] or None, (fonte or "")[:300] or None, cid))
    conn.commit()
    return conn


def pendentes(conn, limite=400, ocr=False):
    """Licitações abertas ainda sem leitura do valor: as que deram match no catálogo e as de serviço."""
    from . import db, servicos
    rows = conn.execute("""
        SELECT c.id, c.objeto,
               (SELECT left(string_agg(ci.descricao, ' | ' ORDER BY ci.numero), 4000) FROM compra_itens ci WHERE ci.compra_id=c.id),
               EXISTS (SELECT 1 FROM matches m WHERE m.compra_id=c.id)
        FROM compras c
        WHERE c.encerramento > %s AND NOT c.descartada AND c.duplicata_de IS NULL AND c.itens_ok
          AND (NOT c.valor_edital_ok
               OR (NOT c.subitens_ok AND (SELECT count(*) FROM compra_itens ci WHERE ci.compra_id=c.id) <= 5)
               OR (c.valor_edital_tipo IS NULL AND coalesce(c.valor_edital_fonte, '') LIKE 'não lido%%'
                   AND c.valor_edital_em < now() - interval '6 hours')
               OR EXISTS (SELECT 1 FROM compra_anexos x WHERE x.compra_id=c.id
                          AND x.criado_em > coalesce(c.valor_edital_em, '-infinity'))
               -- escaneado lido no painel (sem OCR): o robô lê de novo por OCR
               OR (%s AND c.valor_edital_fonte = 'edital escaneado (imagem)'))
        ORDER BY coalesce(c.uf, 'CE') <> 'CE', c.encerramento LIMIT %s""", (db.agora(), ocr, limite)).fetchall()
    conn.commit()
    return [r[0] for r in rows if r[3] or servicos.classificar(r[1], r[2])]


def _ler_uma(cid, ocr=False):
    from . import db
    c = db.conectar()
    try:
        c = ler(c, cid, ocr=ocr) or c
        return 1
    except Exception as ex:
        print("valor do edital falhou", cid, ex)
        try:
            c.rollback()
            c.execute("UPDATE compras SET valor_edital_ok=true, valor_edital_em=now(), valor_edital_fonte=%s WHERE id=%s",
                      ("não lido: erro na leitura", cid))
            c.commit()
        except Exception:
            pass
        return 0
    finally:
        try:
            c.close()
        except Exception:
            pass


def ler_pendentes(conn, prazo_s=180, paralelo=4):
    """Lê as pendentes (as que fecham antes primeiro), 4 por vez, até o prazo. O resto fica para a próxima rodada."""
    from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
    inicio, n = time.time(), 0
    ocr = J.ocr_disponivel()
    fila = pendentes(conn, ocr=ocr)
    with ThreadPoolExecutor(paralelo) as ex:
        rodando = set()
        while fila or rodando:
            while fila and len(rodando) < paralelo and time.time() - inicio < prazo_s:
                rodando.add(ex.submit(_ler_uma, fila.pop(0), ocr))
            if not rodando:
                break
            feitos, rodando = wait(rodando, return_when=FIRST_COMPLETED)
            n += sum(f.result() for f in feitos)
    return n


def melhor(valor_pncp, valor_edital, tipo):
    """Valor que o painel deve mostrar como principal."""
    if tipo == "meses" and valor_edital:
        return valor_edital
    return valor_pncp
