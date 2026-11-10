import json
import math
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg

RAIZ = Path(__file__).resolve().parent.parent
TZ = ZoneInfo("America/Fortaleza")

# Alterações de esquema feitas depois da primeira instalação (rodam sempre; são idempotentes).
MIGRACOES = [
    "ALTER TABLE itens_catalogo ADD COLUMN IF NOT EXISTS base_qtd numeric NOT NULL DEFAULT 1",
    "ALTER TABLE itens_catalogo ADD COLUMN IF NOT EXISTS base_un text NOT NULL DEFAULT 'UN'",
    "ALTER TABLE itens_catalogo ADD COLUMN IF NOT EXISTS pack_exato boolean NOT NULL DEFAULT false",
    "ALTER TABLE matches ADD COLUMN IF NOT EXISTS preco_ref numeric",
    "ALTER TABLE matches ADD COLUMN IF NOT EXISTS margem_ref numeric",
    "ALTER TABLE matches ADD COLUMN IF NOT EXISTS fator numeric",
]

PADRAO = {"imposto_pct": 7, "frete_pct": 3, "margem_min_pct": 10, "cidade_base_ibge": "2304400",
          "raio_km": None, "modalidades": [8, 6, 7], "alertas_ativos": True, "resumo_hora": 7}


def agora():
    """Hora local de Fortaleza, sem fuso (o PNCP usa horário de Brasília, que é o mesmo)."""
    return datetime.now(TZ).replace(tzinfo=None)


def conectar():
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("Falta a variável DATABASE_URL (endereço do banco no Neon).")
    return psycopg.connect(url, autocommit=False, connect_timeout=30)


def preparar(conn):
    """Cria as tabelas e, se o catálogo estiver vazio, carrega os dados iniciais."""
    conn.execute((RAIZ / "db" / "schema.sql").read_text())
    for m in MIGRACOES:
        conn.execute(m)
    if conn.execute("SELECT count(*) FROM itens_catalogo").fetchone()[0] == 0:
        seed = (RAIZ / "db" / "seed.sql").read_text()
        seed = "\n".join(l for l in seed.splitlines() if l.strip() not in ("BEGIN;", "COMMIT;"))
        conn.execute(seed)
    conn.commit()


def cfg(conn):
    c = dict(PADRAO)
    for k, v in conn.execute("SELECT chave, valor FROM config").fetchall():
        c[k] = v
    for k in ("imposto_pct", "frete_pct", "margem_min_pct"):
        c[k] = float(c[k])
    return c


def set_cfg(conn, chave, valor):
    conn.execute("""INSERT INTO config(chave, valor, atualizado) VALUES (%s, %s::jsonb, now())
                    ON CONFLICT (chave) DO UPDATE SET valor = excluded.valor, atualizado = now()""",
                 (chave, json.dumps(valor, ensure_ascii=False)))


def distancias(conn, base_ibge):
    """{ibge: km até a cidade-base} para todos os municípios do CE."""
    rows = conn.execute("SELECT ibge, lat, lon FROM municipios").fetchall()
    pos = {r[0]: (r[1], r[2]) for r in rows}
    if base_ibge not in pos:
        return {}
    la, lo = map(math.radians, pos[base_ibge])
    out = {}
    for ib, (a, b) in pos.items():
        a, b = math.radians(a), math.radians(b)
        h = math.sin((a - la) / 2) ** 2 + math.cos(la) * math.cos(a) * math.sin((b - lo) / 2) ** 2
        out[ib] = round(2 * 6371 * math.asin(math.sqrt(h)))
    return out
