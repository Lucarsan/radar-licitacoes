"""Pedidos de cotação da M2A, lidos com a conta da LCC (login com o CNPJ e a senha no segredo M2A_SENHA).

As dispensas de "aviso + proposta" (art. 75 §3º) da M2A não ficam em lista pública: a M2A manda um pedido de
cotação para os fornecedores com a área de interesse marcada (a LCC marcou softwares e serviços de TI em 21/12/2026),
e o link "precodereferencia.m2atecnologia.com.br/c/<token>" só abre logado. No PNCP elas chegam semanas depois.

A cada rodada o robô entra, lê a lista de pedidos novos e guarda em `m2a_pedidos`. Os de sistemas vão para o
Telegram. Quando chegar o primeiro pedido real, dá para ler a página dele e pôr nas Oportunidades.
"""
import hashlib
import html as _html
import os
import re

import requests

BASE = "http://precodereferencia.m2atecnologia.com.br"  # só responde em http (443 não abre)
USUARIO = "70752717000175"  # CNPJ da LCC Tecnologia, só números
UA = "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0"
TIMEOUT = (15, 60)

DDL = """CREATE TABLE IF NOT EXISTS m2a_pedidos (
  chave       text PRIMARY KEY,
  texto       text,
  link        text,
  sistema     boolean,
  visto_em    timestamptz DEFAULT now(),
  notificado  boolean NOT NULL DEFAULT false
)"""


def _csrf(h):
    m = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', h)
    return m.group(1) if m else ""


def entrar(senha, tentativas=4):
    """Login com novas tentativas: o DNS da M2A às vezes não resolve por alguns segundos nos servidores do GitHub."""
    import time
    for k in range(tentativas):
        try:
            return _entrar(senha)
        except requests.exceptions.ConnectionError:
            if k == tentativas - 1:
                raise
            time.sleep(15 * (k + 1))


def _entrar(senha):
    s = requests.Session()
    s.headers["User-Agent"] = UA
    r = s.get(BASE + "/autenticacao/login/", timeout=TIMEOUT)
    r = s.post(BASE + "/autenticacao/login/", timeout=TIMEOUT, headers={"Referer": BASE + "/autenticacao/login/"},
               data={"csrfmiddlewaretoken": _csrf(r.text), "next": "", "perfil": "2", "username": USUARIO, "password": senha})
    if "m2a-login-form" in r.text:
        raise RuntimeError("login na M2A não aceito (senha mudou?)")
    return s


def _texto(h):
    h = re.sub(r"<(script|style|svg)\b.*?</\1>", " ", h, flags=re.S | re.I)
    t = re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " | ", h)))
    return re.sub(r"(\|\s*)+", "| ", t).strip(" |")


def ler_pedidos(h):
    """Linhas da tabela de pedidos (formato ainda não visto com dados: lê cada <tr> ou cartão com link)."""
    blocos = re.findall(r"<tr\b[^>]*>(.*?)</tr>", h, flags=re.S) or re.split(r'<div class="kt-portlet', h)
    out = []
    for b in blocos:
        if "<th" in b:  # cabeçalho: Entidade solicitante | Descrição | Data do pedido | Data da solicitação | Situação | Ações
            continue
        t = _texto(b)
        if len(t) < 20 or re.match(r"^(Ir para|Nenhum|\d+ registros)", t):
            continue
        links = [_html.unescape(x) for x in re.findall(r'href="([^"#]+)"', b) if "javascript" not in x]
        link = next((x for x in links if "/c/" in x or "pedido" in x), links[0] if links else None)
        if link and link.startswith("/"):
            link = BASE + link
        out.append(dict(chave=hashlib.sha1((link or t).encode()).hexdigest(), texto=t[:2000], link=link))
    return out


def pedidos(sess):
    r = sess.get(BASE + "/fornecedores/fornecedor/pedidos/tabela/?status=2&page_size=100", timeout=TIMEOUT,
                 headers={"X-Requested-With": "XMLHttpRequest"})
    r.raise_for_status()
    return ler_pedidos(r.json().get("html_table") or "")


def sincronizar(conn):
    """Lê os pedidos novos, grava e avisa no Telegram os de sistemas. Devolve (lidos, novos)."""
    from . import servicos, telegram
    senha = os.environ.get("M2A_SENHA")
    if not senha:
        return 0, 0
    conn.execute(DDL)
    lista = pedidos(entrar(senha))
    novos = 0
    for p in lista:
        sist = servicos.SISTEMAS in servicos.classificar(p["texto"], "")
        r = conn.execute("""INSERT INTO m2a_pedidos(chave, texto, link, sistema) VALUES (%s,%s,%s,%s)
                            ON CONFLICT (chave) DO NOTHING RETURNING chave""", (p["chave"], p["texto"], p["link"], sist)).fetchone()
        novos += bool(r)
    conn.commit()
    if telegram.chat_id(conn):
        for chave, texto, link in conn.execute("""SELECT chave, texto, link FROM m2a_pedidos
                                                   WHERE NOT notificado AND sistema ORDER BY visto_em""").fetchall():
            msg = "<b>Pedido de cotação novo na M2A (sistemas)</b>\n" + telegram.e(texto[:600])
            msg += f'\n<a href="{link or BASE}">Abrir na M2A</a> (entrar com o CNPJ da LCC)'
            if telegram.enviar(conn, msg):
                conn.execute("UPDATE m2a_pedidos SET notificado=true WHERE chave=%s", (chave,))
        conn.commit()
    return len(lista), novos


if __name__ == "__main__":
    from . import db
    c = db.conectar()
    try:
        lidos, novos = sincronizar(c)
        print("M2A pedidos de cotação (lidos, novos):", (lidos, novos))
        db.registrar_fonte(c, "M2A pedidos (conta LCC)", True, f"{lidos} pedidos, {novos} novos")
    except Exception as ex:
        c.rollback()
        nome = "M2A pedidos (conta LCC)"
        # site fora do ar por instantes: só conta como falha se a rodada anterior também falhou
        passageira = isinstance(ex, requests.exceptions.ConnectionError)
        ant = c.execute("""SELECT fontes -> %s FROM coletas WHERE fim IS NOT NULL AND fontes ? %s
                           ORDER BY id DESC LIMIT 1""", (nome, nome)).fetchone()
        NOTA = "a M2A não respondeu nesta rodada; tenta de novo na próxima"
        anterior_ok = ant and ant[0] and ant[0].get("ok") and ant[0].get("txt") != NOTA
        if passageira and (not ant or not ant[0] or anterior_ok):
            db.registrar_fonte(c, nome, True, NOTA)
        else:
            db.registrar_fonte(c, nome, False, ex)
        c.commit()
        raise
    c.commit()
