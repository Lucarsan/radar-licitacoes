"""Anexos das cotações eletrônicas do Estado do Ceará (Licitaweb / S2GPR, consulta pública, sem login).

O PNCP só recebe o Termo de Participação dessas cotações. O termo de referência, o orçamento, o projeto etc.
ficam no Licitaweb, que é uma tela JSF/RichFaces: não tem link direto para os arquivos (o "cid" da página é a
sessão de quem navega). Então o robô faz o mesmo caminho de uma pessoa: pesquisa a CoEP, marca a linha,
clica em Visualizar e, para cada documento, marca e clica em Download.

O site usa certificado ICP-Brasil, que não vem no pacote padrão de certificados; a cadeia oficial fica em
radar/certs/icp-brasil.pem e é somada ao pacote padrão (a verificação TLS continua ligada).
"""
import html as _html
import os
import re
import tempfile
import time
from pathlib import Path

import certifi
import requests

BASE = "https://s2gpr.sefaz.ce.gov.br/licita-web/paginas/licita/"
PLATAFORMA = "Secretaria do Planejamento e Gestão do Ceará"
CNPJ_ESTADO = "07954480000179"  # Estado do Ceará: vencedor das cotações vem do Licitaweb
MAX_ARQ = int(float(os.environ.get("PORTAL_MAX_MB") or 25) * 1_000_000)  # arquivo maior que isso fica só o nome
UA = "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"
TIMEOUT = (10, 45)   # (conectar, esperar resposta): se o portal não responde, desiste rápido

_bundle = None


def _verify():
    global _bundle
    if _bundle is None:
        icp = (Path(__file__).parent / "certs" / "icp-brasil.pem").read_text()
        f = tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False)
        f.write(Path(certifi.where()).read_text() + "\n" + icp)
        f.close()
        _bundle = f.name
    return _bundle


def coep(numero_compra):
    """numeroCompra do PNCP (ex.: 202635695) -> número da CoEP no portal (2026/35695)."""
    n = re.sub(r"\D", "", numero_compra or "")
    return f"{n[:4]}/{n[4:]}" if len(n) > 4 else None


def _campos(html, form_id="formularioDeCrud"):
    """Campos do formulário JSF como o navegador mandaria (sem os botões)."""
    m = re.search(rf'<form[^>]*id="{re.escape(form_id)}"[^>]*>(.*?)</form>', html, re.S)
    if not m:
        raise RuntimeError(f"formulário {form_id} não encontrado")
    corpo, d = m.group(1), {}
    for tag in re.finditer(r"<input\b[^>]*>", corpo):
        t = tag.group(0)
        nome = re.search(r'name="([^"]+)"', t)
        if not nome:
            continue
        tipo = (re.search(r'type="([^"]+)"', t) or [None, "text"])[1].lower()
        if tipo in ("submit", "button", "image", "reset"):
            continue
        if tipo in ("radio", "checkbox") and "checked" not in t:
            continue
        val = re.search(r'value="([^"]*)"', t)
        d[nome.group(1)] = val.group(1) if val else ""
    for sel in re.finditer(r'<select\b[^>]*name="([^"]+)"[^>]*>(.*?)</select>', corpo, re.S):
        ops = re.findall(r"<option\b([^>]*)>", sel.group(2))
        esc = next((o for o in ops if "selected" in o), ops[0] if ops else "")
        v = re.search(r'value="([^"]*)"', esc)
        d[sel.group(1)] = v.group(1) if v else ""
    for ta in re.finditer(r'<textarea\b[^>]*name="([^"]+)"[^>]*>(.*?)</textarea>', corpo, re.S):
        d[ta.group(1)] = ta.group(2)
    acao = re.search(rf'<form[^>]*id="{re.escape(form_id)}"[^>]*action="([^"]+)"', html)
    return d, acao.group(1) if acao else None


def _viewstate(html):
    m = re.search(r'id="javax.faces.ViewState"[^>]*value="([^"]*)"', html) or \
        re.search(r'name="javax.faces.ViewState"[^>]*value="([^"]*)"', html)
    return m.group(1) if m else None


def _nome_arquivo(cd):
    m = re.search(r'filename="?([^";]+)"?', cd or "")
    return m.group(1) if m else None


class Manutencao(RuntimeError):
    """O Licitaweb está fora do ar por decisão do Estado (a página de aviso vem com erro 403)."""


def _conferir(r):
    if "EM MANUTEN" in _html.unescape(r.text or "").upper():
        raise Manutencao("o portal do Estado está em manutenção")
    r.raise_for_status()
    return r


class Cotacao:
    """Uma cotação aberta no Licitaweb, numa sessão própria."""

    def __init__(self, numero_coep):
        self.coep = numero_coep
        self.s = requests.Session()
        self.s.headers["User-Agent"] = UA
        self.v = _verify()
        self.url = None
        self.html = None
        self.docs = []      # [(indice_linha, nome)]
        self.vs = None      # ViewState mais recente da página da cotação

    def _post(self, url, data, **kw):
        r = self.s.post(url, data=data, timeout=TIMEOUT, verify=self.v, **kw)
        r.raise_for_status()
        return r

    def abrir(self):
        r = _conferir(self.s.get(BASE + "PublicacaoList.seam", timeout=TIMEOUT, verify=self.v))
        d, acao = _campos(r.text)
        url = requests.compat.urljoin(r.url, acao)
        d["formularioDeCrud:numeroCoepDecoration:numeroLicitacao"] = self.coep
        r = self._post(url, dict(d, AJAXREQUEST="_viewRoot", **{"formularioDeCrud:pesquisar": "formularioDeCrud:pesquisar"}))
        d["javax.faces.ViewState"] = _viewstate(r.text) or d.get("javax.faces.ViewState")
        linha = None
        for m in re.finditer(r"pagedDataTable:(\d+):j_id(\d+)'.{0,1500}?>(\d{4}/\d+)<", r.text, re.S):
            if m.group(3) == self.coep:
                linha = m
                break
        if not linha:
            raise LookupError(f"CoEP {self.coep} não encontrada no Licitaweb")
        p = f"formularioDeCrud:pagedDataTable:{linha.group(1)}:j_id{linha.group(2)}"
        r = self._post(url, dict(d, AJAXREQUEST="formularioDeCrud:regionDeResultadoDaPesquisa", ignoreDupResponses="true",
                                 **{p: p}))
        d["javax.faces.ViewState"] = _viewstate(r.text) or d.get("javax.faces.ViewState")
        r = self._post(url, dict(d, AJAXREQUEST="_viewRoot", ajaxSingle="formularioDeCrud:visualizarSuperior",
                                 **{"formularioDeCrud:visualizarSuperior": "formularioDeCrud:visualizarSuperior"}))
        loc = re.search(r'name="Location" content="([^"]+)"', r.text)
        if not loc:
            raise RuntimeError("o Licitaweb não abriu a página da cotação")
        r = self.s.get(requests.compat.urljoin(r.url, loc.group(1)), timeout=TIMEOUT, verify=self.v)
        r.raise_for_status()
        self.url, self.html, self.vs = r.url, r.text, _viewstate(r.text)
        self.docs = [(int(i), _html.unescape(nome).strip()) for i, nome in
                     re.findall(r'docTermoListAction:(\d+):docTermo">([^<]+)<', r.text)]
        return self.docs

    def baixar(self, indice):
        """(nome, bytes) do documento da linha `indice`. Bytes = None se passar do limite de tamanho."""
        d, acao = _campos(self.html)
        d["javax.faces.ViewState"] = self.vs or d.get("javax.faces.ViewState")
        url = requests.compat.urljoin(self.url, acao)
        m = re.search(rf'id="formularioDeCrud:docTermoListAction:{indice}:j_id\d+" onclick="([^"]+)"', self.html)
        if not m:
            raise LookupError(f"linha {indice} sem seletor")
        alvo = re.search(r"'similarityGroupingId':'([^']+)'", m.group(1))
        cel = re.search(r"'ajaxSingle':'([^']+)'", m.group(1))
        if not (alvo and cel):
            raise LookupError(f"linha {indice}: seletor em formato inesperado")
        alvo, cel = alvo.group(1), cel.group(1)
        r = self._post(url, dict(d, AJAXREQUEST="_viewRoot", ajaxSingle=cel, eventsQueue="myQueque", **{alvo: alvo}))
        bt = re.search(r'<input[^>]*name="([^"]+)"[^>]*value="Download"', r.text) or \
            re.search(r'<input[^>]*value="Download"[^>]*name="([^"]+)"', r.text)
        if not bt:
            raise RuntimeError("botão Download não apareceu")
        self.vs = _viewstate(r.text) or self.vs
        d["javax.faces.ViewState"] = self.vs
        r = self.s.post(url, data=dict(d, **{bt.group(1): "Download"}), timeout=TIMEOUT, verify=self.v, stream=True)
        r.raise_for_status()
        if "html" in (r.headers.get("content-type") or "") or "xml" in (r.headers.get("content-type") or ""):
            raise RuntimeError("o portal devolveu uma página em vez do arquivo")
        nome = _nome_arquivo(r.headers.get("content-disposition"))
        tam = int(r.headers.get("content-length") or 0)
        if tam > MAX_ARQ:
            r.close()
            return nome, None
        dados = bytearray()
        for bloco in r.iter_content(256 * 1024):
            dados += bloco
            if len(dados) > MAX_ARQ:
                r.close()
                return nome, None
        return nome, bytes(dados)


# ------------------------------------------------------------------ banco
SEQ0 = 1000   # nos arquivos da compra, os do portal vêm depois dos do PNCP


def espelhar(conn, cid):
    """Põe os anexos do portal na lista de arquivos da licitação (a que o painel já mostra)."""
    for seq, nome, tem, tam in conn.execute("SELECT seq, nome, dados IS NOT NULL, tamanho FROM portal_arquivos WHERE compra_id=%s",
                                            (cid,)).fetchall():
        tipo = ("Portal de Compras CE" if tem else
                "Portal de Compras CE (grande demais: o painel busca no portal ao clicar)" if tam == -1 else
                "Portal de Compras CE (ainda baixando)")
        conn.execute("""INSERT INTO compra_arquivos VALUES (%s,%s,%s,%s,%s)
                        ON CONFLICT (compra_id, seq) DO UPDATE SET titulo=excluded.titulo, tipo=excluded.tipo, url=excluded.url""",
                     (cid, SEQ0 + seq, nome, tipo, f"/portal-ce/{seq}?c={cid}"))


def _ordem(doc):
    """Baixa primeiro o que mais importa: termo de referência, edital, orçamento/planilha; o termo de participação por último
    (esse já vem no PNCP)."""
    n = (doc[1] or "").upper()
    if "REFER" in n or re.search(r"\bTR\b", n):
        return 0
    if "EDITAL" in n or "ESPECIFICA" in n:
        return 1
    if "ORCAMENT" in n or "ORÇAMENT" in n or "PLANILHA" in n:
        return 2
    if "TERMODEPARTICIPACAO" in n.replace(" ", "").replace("_", ""):
        return 9
    return 5


def buscar(conn, cid, numero, baixar=True, progresso=None):
    """Lista e baixa os anexos de uma cotação, gravando um por um (cada arquivo aparece no painel assim que chega).
    Devolve quantos documentos achou."""
    c = Cotacao(coep(numero))
    docs = c.abrir()
    ja = {r[0] for r in conn.execute("SELECT seq FROM portal_arquivos WHERE compra_id=%s AND dados IS NOT NULL",
                                     (cid,)).fetchall()}
    # primeiro registra os nomes de todos (a lista aparece logo), depois baixa na ordem de importância
    for i, nome in docs:
        conn.execute("""INSERT INTO portal_arquivos(compra_id, seq, nome) VALUES (%s,%s,%s)
                        ON CONFLICT (compra_id, seq) DO UPDATE SET nome=excluded.nome""", (cid, i, nome))
    espelhar(conn, cid)
    conn.commit()
    if progresso:
        progresso(total=len(docs), baixados=len(ja))
    if baixar:
        for i, nome in sorted(docs, key=_ordem):
            if i in ja:
                continue
            try:
                nome2, dados = c.baixar(i)
            except Exception as ex:
                print(f"portal CE {c.coep}: falhou o documento {nome}: {ex}")
                continue
            conn.execute("""UPDATE portal_arquivos SET nome=%s, dados=%s, tamanho=%s, baixado=now()
                            WHERE compra_id=%s AND seq=%s""",
                         (nome2 or nome, dados, len(dados) if dados else -1, cid, i))
            espelhar(conn, cid)
            conn.commit()
            ja.add(i)
            if progresso:
                progresso(total=len(docs), baixados=len(ja))
    conn.execute("UPDATE compras SET portal_em=now() WHERE id=%s", (cid,))
    conn.commit()
    return len(docs)


def alcancavel():
    """Teste rápido: este servidor consegue abrir o Licitaweb?"""
    import time as _t
    t = _t.time()
    try:
        r = requests.get(BASE + "PublicacaoList.seam", timeout=(10, 20), verify=_verify(),
                         headers={"User-Agent": UA})
        return f"ok ({r.status_code}, {_t.time() - t:.1f}s)"
    except Exception as ex:
        return f"erro ({type(ex).__name__}: {str(ex)[:150]}, {_t.time() - t:.1f}s)"


def sincronizar(conn, limite=40, tempo_max=300):
    """Rodada do coletor: baixa os anexos das cotações do Estado que interessam (deram match no catálogo, estão sendo
    acompanhadas ou são de uma categoria de serviço da LK) e ainda não foram buscadas, ou mudaram no PNCP.
    As outras ficam para o botão "Buscar anexos agora" do painel, para não lotar o banco."""
    from . import servicos
    cand = conn.execute("""
        SELECT c.id, c.numero, c.objeto,
               EXISTS (SELECT 1 FROM matches m WHERE m.compra_id=c.id)
               OR EXISTS (SELECT 1 FROM acompanhamento a WHERE a.compra_id=c.id)
               OR EXISTS (SELECT 1 FROM observadas o WHERE o.compra_id=c.id)
               OR c.portal_em = 'epoch' AS prioridade
        FROM compras c
        WHERE c.plataforma = %s AND c.modalidade_id = 8 AND c.encerramento > now() - interval '3 hours' AND NOT c.descartada
          AND (c.portal_em IS NULL OR c.portal_em < c.atualizado_pncp
               OR (c.portal_em < now() - interval '1 day'
                   AND NOT EXISTS (SELECT 1 FROM portal_arquivos p WHERE p.compra_id=c.id)))
        ORDER BY c.encerramento""", (PLATAFORMA,)).fetchall()
    pend = [r for r in cand if r[3]] + [r for r in cand if not r[3] and servicos.classificar(r[2])]
    ok = falhas = 0
    t0 = time.time()
    for cid, numero, _, _ in pend[:limite]:
        if time.time() - t0 > tempo_max:
            break
        try:
            buscar(conn, cid, numero)
            ok += 1
        except Manutencao:   # não marca como buscada: assim que o portal voltar, a próxima rodada baixa
            conn.rollback()
            raise
        except Exception as ex:
            conn.rollback()
            conn.execute("UPDATE compras SET portal_em=now() WHERE id=%s", (cid,))
            conn.commit()
            falhas += 1
            print(f"portal CE {numero}: {ex}")
    # libera espaço: arquivos de cotações encerradas há mais de 30 dias ficam só com o nome
    conn.execute("""UPDATE portal_arquivos p SET dados=NULL FROM compras c
                    WHERE c.id=p.compra_id AND p.dados IS NOT NULL AND c.encerramento < now() - interval '30 days'
                      AND NOT EXISTS (SELECT 1 FROM acompanhamento a WHERE a.compra_id=c.id)""")
    conn.commit()
    return ok, falhas


# ---------------------------------------------------------------------------------------------------------------
# Resultado das cotações. O Estado não manda o vencedor das cotações eletrônicas ao PNCP (lá o item fica
# "Em andamento" para sempre), mas a página pública da cotação no Licitaweb mostra o status (Finalizada, Deserta,
# Fracassada...), o vencedor de cada item e o melhor lance.

def _texto(h):
    t = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", h, flags=re.S)
    t = _html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " | ", t)))
    return re.sub(r"(\|\s*)+", "| ", t)


def _num(s):
    try:
        return float(s.replace(".", "").replace(",", "."))
    except (AttributeError, ValueError):
        return None


def ler_resultado(h):
    """Página da cotação -> (status, [(item, fornecedor, quantidade, valor_unit, valor_total)])."""
    t = _texto(h)
    m = re.search(r"Status da Cota[çc][ãa]o \| ([^|]+?) \|", t)
    status = m.group(1).strip() if m else None
    sec = t.split("| Itens | Item |", 1)
    if len(sec) < 2:
        return status, []
    cab, corpo = sec[1].split("| 1 |", 1) if "| 1 |" in sec[1] else (sec[1], "")
    com_estimado = "estimado" in cab.lower()
    corpo = "| 1 |" + corpo
    corpo = corpo.split("| Visualizar Propostas |")[0]
    partes = re.split(r"\| (\d+) \| (?=[^|]+\| [^|]+\| Und\. Forn\.)", corpo)
    venc = []
    for i in range(1, len(partes) - 1, 2):
        item, bloco = int(partes[i]), partes[i + 1].rstrip(" |") + " | "
        mv = re.search(r"Vencedor: ([^|]+?) \| ((?:[\d.,]+ \| )+)", bloco)
        if not mv:
            continue
        nums = [_num(x) for x in mv.group(2).split(" | ") if x.strip()]
        # colunas: qtd, [unit. estimado, total estimado,] melhor lance, total melhor lance
        if com_estimado and len(nums) >= 5:
            qtd, unit, total = nums[0], nums[3], nums[4]
        elif len(nums) >= 3:
            qtd, unit, total = nums[0], nums[1], nums[2]
        else:
            continue
        venc.append((item, mv.group(1).strip(), qtd, unit, total))
    return status, venc


FINAL_SEM_VENCEDOR = ("deserta", "fracassada", "cancelada", "revogada", "anulada")


def resultados(conn, limite=25, tempo_max=180):
    """Rodada do coletor: vencedor das cotações de sistemas do Estado já encerradas e sem resultado."""
    pend = conn.execute("""
        SELECT id, numero FROM compras
        WHERE plataforma = %s AND modalidade_id = 8 AND eh_sistema AND NOT resultado_ok AND duplicata_de IS NULL
          AND encerramento < now() AND numero IS NOT NULL
          AND (portal_res_em IS NULL OR portal_res_em < now() - interval '20 hours')
        ORDER BY encerramento DESC LIMIT %s""", (PLATAFORMA, limite)).fetchall()
    achou = falhas = 0
    t0 = time.time()
    for cid, numero in pend:
        if time.time() - t0 > tempo_max:
            break
        try:
            c = Cotacao(coep(numero))
            c.abrir()
            status, venc = ler_resultado(c.html)
        except Manutencao:
            conn.rollback()
            conn.execute("UPDATE compras SET portal_res_em=now() - interval '17 hours' WHERE id=%s", (cid,))
            conn.commit()
            raise
        except Exception as ex:
            conn.rollback()
            falhas += 1
            print(f"resultado no portal CE {numero}: {ex}")
            # o portal recusa de vez em quando (403): tenta de novo em 3 h, não só no dia seguinte
            conn.execute("UPDATE compras SET portal_res_em=now() - interval '17 hours' WHERE id=%s", (cid,))
            conn.commit()
            continue
        st = (status or "").lower()
        fim = bool(venc) or st.startswith(FINAL_SEM_VENCEDOR)
        if venc:
            conn.execute("DELETE FROM compra_resultados WHERE compra_id=%s", (cid,))
            with conn.cursor() as cur:
                cur.executemany("""INSERT INTO compra_resultados (compra_id, item, seq, fornecedor, quantidade, valor_unit,
                                   valor_total, ordem, situacao) VALUES (%s,%s,1,%s,%s,%s,%s,1,'Vencedor (Licitaweb)')
                                   ON CONFLICT DO NOTHING""", [(cid, *v) for v in venc])
            achou += 1
        conn.execute("""UPDATE compras SET portal_res_em = now(), resultado_ok = resultado_ok OR %s,
                        situacao = CASE WHEN %s THEN %s ELSE situacao END WHERE id = %s""",
                     (fim, fim, f"{status} (portal do Estado)" if status else None, cid))
        conn.commit()
    return achou, falhas
