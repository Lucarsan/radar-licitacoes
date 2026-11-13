from datetime import datetime
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Fortaleza")


def brl(v, casas=2):
    if v is None:
        return "—"
    s = f"{float(v):,.{casas}f}"
    return "R$ " + s.replace(",", "X").replace(".", ",").replace("X", ".")


def pct(v):
    if v is None:
        return "—"
    return f"{float(v) * 100:.0f}%".replace(".", ",")


def num(v):
    if v is None:
        return "—"
    v = float(v)
    s = f"{v:,.0f}" if v == int(v) else f"{v:,.2f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def dt(v):
    if not v:
        return "—"
    if isinstance(v, str):
        v = datetime.fromisoformat(v)
    if v.tzinfo is not None:  # datas gravadas pelo banco (UTC) viram horário de Brasília
        v = v.astimezone(TZ)
    return v.strftime("%d/%m %H:%M")


def falta(v, agora):
    """'em 3 dias', 'em 5 h', 'encerrado'."""
    if not v:
        return ""
    s = (v - agora).total_seconds()
    if s < 0:
        return "encerrado"
    h = s / 3600
    if h < 1:
        return f"em {int(s // 60)} min"
    if h < 48:
        return f"em {int(h)} h"
    return f"em {int(h // 24)} dias"
