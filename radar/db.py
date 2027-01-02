import json
import math
import os
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg

RAIZ = Path(__file__).resolve().parent.parent
TZ = ZoneInfo("America/Fortaleza")

# Alterações de esquema feitas depois da primeira instalação (rodam sempre; são idempotentes).
MIGRACOES = [
    # situação de cada fonte na rodada: {"PNCP": {"ok": true, "txt": "..."}, ...}
    "ALTER TABLE coletas ADD COLUMN IF NOT EXISTS fontes jsonb NOT NULL DEFAULT '{}'::jsonb",
    "ALTER TABLE itens_catalogo ADD COLUMN IF NOT EXISTS base_qtd numeric NOT NULL DEFAULT 1",
    "ALTER TABLE itens_catalogo ADD COLUMN IF NOT EXISTS base_un text NOT NULL DEFAULT 'UN'",
    "ALTER TABLE itens_catalogo ADD COLUMN IF NOT EXISTS pack_exato boolean NOT NULL DEFAULT false",
    "ALTER TABLE matches ADD COLUMN IF NOT EXISTS preco_ref numeric",
    "ALTER TABLE matches ADD COLUMN IF NOT EXISTS margem_ref numeric",
    "ALTER TABLE matches ADD COLUMN IF NOT EXISTS fator numeric",
    "ALTER TABLE matches ADD COLUMN IF NOT EXISTS preco_alvo numeric",
    "ALTER TABLE matches ADD COLUMN IF NOT EXISTS custo_final numeric",
    "ALTER TABLE matches ADD COLUMN IF NOT EXISTS lucro_ref numeric",
    "ALTER TABLE matches ADD COLUMN IF NOT EXISTS ref_fonte text",
    "ALTER TABLE matches ADD COLUMN IF NOT EXISTS ref_n int",
    "ALTER TABLE compras ADD COLUMN IF NOT EXISTS processo text",
    # valor total lido no edital/TR (o PNCP às vezes tem só o valor de um mês em serviço contínuo)
    "ALTER TABLE compras ADD COLUMN IF NOT EXISTS valor_edital numeric",
    "ALTER TABLE compras ADD COLUMN IF NOT EXISTS valor_edital_tipo text",
    "ALTER TABLE compras ADD COLUMN IF NOT EXISTS valor_edital_meses int",
    "ALTER TABLE compras ADD COLUMN IF NOT EXISTS valor_edital_trecho text",
    "ALTER TABLE compras ADD COLUMN IF NOT EXISTS valor_edital_fonte text",
    "ALTER TABLE compras ADD COLUMN IF NOT EXISTS valor_edital_ok boolean NOT NULL DEFAULT false",
    "ALTER TABLE compras ADD COLUMN IF NOT EXISTS valor_edital_em timestamptz",
    # licitação publicada duas vezes no PNCP: aponta para a principal (só a principal aparece nas listas)
    "ALTER TABLE compras ADD COLUMN IF NOT EXISTS duplicata_de text",
    # tipo de disputa: item, grupo (lote) ou global; e a que grupo cada item pertence
    "ALTER TABLE compras ADD COLUMN IF NOT EXISTS julgamento text",
    "ALTER TABLE compras ADD COLUMN IF NOT EXISTS julgamento_fonte text",
    "ALTER TABLE compras ADD COLUMN IF NOT EXISTS julgamento_trecho text",
    "ALTER TABLE compras ADD COLUMN IF NOT EXISTS julgamento_ok boolean NOT NULL DEFAULT false",
    "ALTER TABLE compras ADD COLUMN IF NOT EXISTS julgamento_em timestamptz",
    "ALTER TABLE compras ADD COLUMN IF NOT EXISTS julgamento_manual boolean NOT NULL DEFAULT false",
    "ALTER TABLE compras ADD COLUMN IF NOT EXISTS grupos_manual text",
    "ALTER TABLE compra_itens ADD COLUMN IF NOT EXISTS grupo text",
    # cotação ligada à tabela de preços do fornecedor: código do produto e unidades da tabela por unidade do catálogo
    "ALTER TABLE cotacoes ADD COLUMN IF NOT EXISTS cod_fornecedor text",
    "ALTER TABLE cotacoes ADD COLUMN IF NOT EXISTS mult_tabela numeric",
    "ALTER TABLE disputa_notas ADD COLUMN IF NOT EXISTS lote text",
    # nome da pessoa de contato do fornecedor (quem atende no WhatsApp)
    "ALTER TABLE fornecedores ADD COLUMN IF NOT EXISTS contato text",
    # TR/edital que o usuário anexa quando o PNCP não tem a tabela dos lotes
    """CREATE TABLE IF NOT EXISTS compra_anexos (
         id serial PRIMARY KEY, compra_id text REFERENCES compras(id) ON DELETE CASCADE,
         nome text, dados bytea, criado_em timestamptz NOT NULL DEFAULT now())""",
    # anexos das cotações do Estado (Licitaweb/S2GPR), que não vão para o PNCP
    """CREATE TABLE IF NOT EXISTS portal_arquivos (
         compra_id text REFERENCES compras(id) ON DELETE CASCADE, seq int, nome text, dados bytea, tamanho int,
         baixado timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (compra_id, seq))""",
    "ALTER TABLE compras ADD COLUMN IF NOT EXISTS portal_em timestamptz",
    # última vez que o robô leu o resultado da cotação no Licitaweb (o Estado não manda o vencedor ao PNCP)
    "ALTER TABLE compras ADD COLUMN IF NOT EXISTS portal_res_em timestamptz",
    # itens do termo de referência quando o PNCP tem só um item genérico (ex.: "serviço gráfico", qtd 1)
    """CREATE TABLE IF NOT EXISTS compra_subitens (
         compra_id text REFERENCES compras(id) ON DELETE CASCADE, numero int, descricao text, unidade text,
         quantidade numeric, fonte text, PRIMARY KEY (compra_id, numero))""",
    "ALTER TABLE compras ADD COLUMN IF NOT EXISTS subitens_ok boolean NOT NULL DEFAULT false",
    # marcada na caixinha das Oportunidades: sai da primeira visão e fica no painel "Selecionadas"
    "ALTER TABLE compras ADD COLUMN IF NOT EXISTS selecionada boolean NOT NULL DEFAULT false",
    # por que o Lucas descartou no X: a licitação desce para o fim da lista com o motivo à vista
    "ALTER TABLE compras ADD COLUMN IF NOT EXISTS motivo_descarte text",
]
# Licitação que o órgão cancelou continua no PNCP com o prazo aberto: não é oportunidade
VIVA_SQL = "coalesce(c.situacao, '') NOT IN ('Revogada', 'Anulada')"
# Suspensa: o PNCP continua mostrando o prazo antigo, que não vale mais. Pode voltar com data nova, então a selecionada não some
# quando o prazo antigo passa
SUSPENSA = "Suspensa"
ABERTA_SQL = "(c.encerramento > %(agora)s OR (c.situacao = 'Suspensa' AND c.selecionada AND NOT c.descartada))"


def parada(situacao):
    """'suspensa', 'revogada' ou 'anulada' quando o órgão parou a licitação (o prazo do PNCP não vale); senão ''."""
    return situacao.lower() if situacao in (SUSPENSA, "Revogada", "Anulada") else ""


DOCS_PADRAO = [
    ("Habilitação jurídica", "Contrato social (última alteração consolidada)"),
    ("Habilitação jurídica", "Cartão CNPJ"),
    ("Habilitação jurídica", "Documento de identidade do sócio administrador"),
    ("Regularidade fiscal e trabalhista", "Certidão negativa de débitos federais e dívida ativa da União (Receita/PGFN)"),
    ("Regularidade fiscal e trabalhista", "Certificado de regularidade do FGTS (CRF)"),
    ("Regularidade fiscal e trabalhista", "Certidão negativa de débitos trabalhistas (CNDT)"),
    ("Regularidade fiscal e trabalhista", "Certidão negativa de débitos estaduais (SEFAZ-CE)"),
    ("Regularidade fiscal e trabalhista", "Certidão negativa de débitos municipais (Fortaleza)"),
    ("Econômico-financeira", "Certidão negativa de falência e recuperação judicial"),
    ("Econômico-financeira", "Balanço patrimonial do último exercício"),
    ("Qualificação técnica", "Atestado de capacidade técnica"),
    ("Outros", "Comprovante de cadastro no SICAF"),
    ("Outros", "Alvará de funcionamento"),
]

PADRAO = {"imposto_pct": 7, "frete_pct": 3, "margem_min_pct": 10, "taxas_pct": 0, "desconto_sem_historico_pct": 20,
          "validade_proposta_dias": 60, "empresa": {}, "cidade_base_ibge": "2304400",
          "raio_km": None, "modalidades": [8, 6, 7], "alertas_ativos": True, "resumo_hora": 7,
          "ufs": ["CE"], "ufs_telegram": ["CE"], "ufs_buscadas": {}, "ufs_tentadas": {}}  # estados: radar/estados.py


def agora():
    """Hora local de Fortaleza, sem fuso (o PNCP usa horário de Brasília, que é o mesmo)."""
    return datetime.now(TZ).replace(tzinfo=None)


def conectar():
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("Falta a variável DATABASE_URL (endereço do banco no Neon).")
    return psycopg.connect(url, autocommit=False, connect_timeout=30)


def recuperar(conn):
    """Desfaz o que ficou pela metade; se o banco encerrou a conexão, devolve uma nova."""
    try:
        conn.rollback()
        return conn
    except Exception:
        try:
            conn.close()
        except Exception:
            pass
        return conectar()


def viva(conn):
    """Para usar depois de um trecho demorado sem falar com o banco (o Neon dorme com 5 min sem uso e derruba as
    conexões paradas). Devolve a mesma conexão, ou uma nova se ela caiu. Chamar sempre com tudo já gravado (commit)."""
    try:
        conn.execute("SELECT 1").fetchone()
        conn.commit()
        return conn
    except Exception:
        return recuperar(conn)


_POOL = None


def pool():
    """Pool de conexões do painel: reaproveita a conexão com o Neon em vez de abrir uma nova a cada página.
    check= testa a conexão antes de entregar (o Neon derruba conexões paradas quando o banco dorme)."""
    global _POOL
    if _POOL is None:
        from psycopg_pool import ConnectionPool
        _POOL = ConnectionPool(os.environ["DATABASE_URL"], min_size=1, max_size=6, max_idle=240, open=True,
                               check=ConnectionPool.check_connection,
                               kwargs=dict(autocommit=False, connect_timeout=30))
    return _POOL


def preparar(conn):
    """Cria as tabelas e, se o catálogo estiver vazio, carrega os dados iniciais."""
    conn.execute((RAIZ / "db" / "schema.sql").read_text())
    # ALTER TABLE pega trava exclusiva mesmo quando a coluna já existe; o painel e o coletor iniciam juntos
    # depois de um deploy e travavam um ao outro (deadlock). Só roda a migração que ainda falta.
    existentes = {(t, c) for t, c in conn.execute(
        "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = current_schema()").fetchall()}
    from . import calendario, estados, etapas, garimpo, modulos, plano, portais, triagem  # catálogo dos módulos do sistema de governo (import aqui: modulos usa db)
    for m in MIGRACOES + modulos.MIGRACOES + portais.MIGRACOES + plano.MIGRACOES + etapas.MIGRACOES + estados.MIGRACOES + calendario.MIGRACOES + garimpo.MIGRACOES + triagem.MIGRACOES:
        x = re.match(r"ALTER TABLE (\w+) ADD COLUMN IF NOT EXISTS (\w+)", m)
        if x and (x.group(1), x.group(2)) in existentes:
            continue
        conn.execute(m)
    if not conn.execute("SELECT 1 FROM config WHERE chave='robo_token'").fetchone():
        import secrets
        set_cfg(conn, "robo_token", secrets.token_urlsafe(18))
    if conn.execute("SELECT count(*) FROM documentos").fetchone()[0] == 0:
        for i, (cat, nome) in enumerate(DOCS_PADRAO):
            conn.execute("INSERT INTO documentos(nome, categoria, ordem) VALUES (%s,%s,%s)", (nome, cat, i))
    modulos.carregar(conn)
    portais.carregar(conn)
    if conn.execute("SELECT count(*) FROM itens_catalogo").fetchone()[0] == 0:
        seed = (RAIZ / "db" / "seed.sql").read_text()
        seed = "\n".join(l for l in seed.splitlines() if l.strip() not in ("BEGIN;", "COMMIT;"))
        conn.execute(seed)
    conn.commit()
    estados.carregar_municipios(conn)


def cfg(conn):
    c = dict(PADRAO)
    for k, v in conn.execute("SELECT chave, valor FROM config").fetchall():
        c[k] = v
    for k in ("imposto_pct", "frete_pct", "margem_min_pct", "taxas_pct", "desconto_sem_historico_pct"):
        c[k] = float(c[k])
    return c


def registrar_fonte(conn, nome, ok, txt, coleta_id=None):
    """Grava como uma fonte (PNCP, M2A, Licitaweb...) se saiu na rodada; sem id, vale a rodada mais recente."""
    conn.execute("""UPDATE coletas SET fontes = fontes || jsonb_build_object(%s::text, jsonb_build_object('ok', %s, 'txt', %s::text))
                    WHERE id = coalesce(%s, (SELECT max(id) FROM coletas))""", (nome, bool(ok), str(txt)[:300], coleta_id))


def set_cfg(conn, chave, valor):
    conn.execute("""INSERT INTO config(chave, valor, atualizado) VALUES (%s, %s::jsonb, now())
                    ON CONFLICT (chave) DO UPDATE SET valor = excluded.valor, atualizado = now()""",
                 (chave, json.dumps(valor, ensure_ascii=False)))


def marcar_buscada(conn, uf, quando, chave="ufs_buscadas"):
    """Anota que a lista do estado ficou completa (soma na config sem apagar o que a tela mudou no meio da rodada)."""
    conn.execute("""INSERT INTO config(chave, valor, atualizado) VALUES (%s, jsonb_build_object(%s::text, %s::text), now())
                    ON CONFLICT (chave) DO UPDATE SET valor = config.valor || excluded.valor, atualizado = now()""",
                 (chave, uf, quando.isoformat(timespec="seconds")))


def data_pncp(s):
    return datetime.fromisoformat(s) if s else None


def distancias(conn, base_ibge, so=None):
    """{ibge: km até a cidade-base} para todos os municípios do Brasil, ou só os pedidos em `so`."""
    rows = conn.execute("SELECT ibge, lat, lon FROM municipios WHERE %s::text[] IS NULL OR ibge = ANY(%s)", (None if so is None else [base_ibge, *so],) * 2).fetchall()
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
