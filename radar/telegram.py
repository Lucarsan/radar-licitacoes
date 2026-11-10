"""Envio de mensagens pelo bot do Telegram (texto simples, sem emojis)."""
import html
import json
import os
import urllib.parse
import urllib.request

from . import db


def _api(metodo, dados=None):
    token = os.environ.get("TELEGRAM_TOKEN")
    if not token:
        return None
    url = f"https://api.telegram.org/bot{token}/{metodo}"
    corpo = urllib.parse.urlencode(dados or {}).encode()
    with urllib.request.urlopen(urllib.request.Request(url, data=corpo), timeout=30) as r:
        return json.loads(r.read())


def chat_id(conn):
    cid = os.environ.get("TELEGRAM_CHAT_ID") or db.cfg(conn).get("telegram_chat_id")
    if cid:
        return cid
    # Descobre sozinho: pega quem mandou /start para o bot.
    try:
        r = _api("getUpdates", {"limit": 50})
    except Exception:
        return None
    for u in reversed((r or {}).get("result", [])):
        msg = u.get("message") or u.get("edited_message") or {}
        ch = msg.get("chat") or {}
        if ch.get("type") == "private":
            db.set_cfg(conn, "telegram_chat_id", str(ch["id"]))
            conn.commit()
            enviar(conn, "Radar de licitações conectado. Os alertas vão chegar por aqui.", cid=str(ch["id"]))
            return str(ch["id"])
    return None


def enviar(conn, texto, cid=None):
    """Texto em HTML simples (<b>, <a>). Retorna True se enviou."""
    cid = cid or chat_id(conn)
    if not cid:
        return False
    try:
        for parte in _quebrar(texto):
            _api("sendMessage", {"chat_id": cid, "text": parte, "parse_mode": "HTML", "disable_web_page_preview": "true"})
        return True
    except Exception as e:
        print("Telegram falhou:", e)
        return False


def _quebrar(t, lim=3800):
    partes = []
    while len(t) > lim:
        i = t.rfind("\n\n", 0, lim)
        i = i if i > 0 else lim
        partes.append(t[:i])
        t = t[i:].lstrip()
    return partes + [t]


def e(s):
    return html.escape(str(s or ""), quote=False)
