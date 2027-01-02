"""Garimpo: o parecer de cada licitação nova (vale disputar ou não, por quê e o que falta).

Quem lê o edital e grava o parecer é a rotina do Claude, de manhã e à tarde nos dias úteis e toda noite; ela escreve direto no
banco. Aqui ficam as tabelas, o que a tela mostra e a conta que diz se uma rodada deixou de acontecer.
"""
from datetime import datetime, time, timedelta

from . import db, modulos, rotulos

MIGRACOES = [
    # veredito: vale | agora_nao (serve, mas pede o que a LCC ainda não tem, como ir ao local antes de ganhar) | nao |
    # sem_leitura (o edital não abriu: a rotina tenta de novo)
    """CREATE TABLE IF NOT EXISTS garimpo (
         compra_id text PRIMARY KEY REFERENCES compras(id) ON DELETE CASCADE,
         veredito text NOT NULL CHECK (veredito IN ('vale', 'nao', 'sem_leitura')), porque text NOT NULL,
         falta jsonb NOT NULL DEFAULT '[]'::jsonb, ordem int NOT NULL DEFAULT 100, conferido_em timestamptz NOT NULL DEFAULT now())""",
    """CREATE TABLE IF NOT EXISTS garimpo_rodadas (
         id serial PRIMARY KEY, quando timestamptz NOT NULL DEFAULT now(), lidas int NOT NULL DEFAULT 0, valem int NOT NULL DEFAULT 0)""",
    """DO $$ BEGIN
         IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = 'garimpo'::regclass AND conname = 'garimpo_veredito_check'
                        AND pg_get_constraintdef(oid) LIKE '%agora_nao%') THEN
           ALTER TABLE garimpo DROP CONSTRAINT IF EXISTS garimpo_veredito_check;
           ALTER TABLE garimpo ADD CONSTRAINT garimpo_veredito_check CHECK (veredito IN ('vale', 'agora_nao', 'nao', 'sem_leitura'));
         END IF;
       END $$""",
]
HORAS = (8, 14, 20)      # horário de Fortaleza, de segunda a sexta
FIM_DE_SEMANA = (20,)    # sábado e domingo: só a da noite
TOLERANCIA = 2           # horas até dizer que a rodada não aconteceu


def esperada(agora):
    """Horário da última rodada que já devia ter terminado."""
    limite = agora - timedelta(hours=TOLERANCIA)
    dia = limite.date()
    while True:
        for h in reversed(HORAS if dia.weekday() < 5 else FIM_DE_SEMANA):
            if datetime.combine(dia, time(h)) <= limite:
                return datetime.combine(dia, time(h))
        dia -= timedelta(days=1)


def atrasado(ultima, agora):
    """A rodada mais recente não aconteceu? Sem nenhuma rodada ainda, não há o que cobrar."""
    return bool(ultima) and ultima < esperada(agora)


def ler(conn, agora):
    """dict(valem=[...], agora_nao=[...], ultima, lidas): só as abertas que você ainda não selecionou nem descartou."""
    grupos = {"vale": [], "agora_nao": []}
    for veredito, cid, objeto, orgao, unidade, mun, uf, fim, porque, falta in conn.execute("""
            SELECT g.veredito, c.id, c.objeto, c.orgao, c.unidade, c.municipio, c.uf, c.encerramento, g.porque, g.falta
            FROM garimpo g JOIN compras c ON c.id = g.compra_id LEFT JOIN acompanhamento a ON a.compra_id = c.id
            WHERE g.veredito IN ('vale', 'agora_nao') AND c.encerramento > %s AND NOT c.descartada AND NOT c.selecionada AND a.compra_id IS NULL
              AND c.duplicata_de IS NULL AND coalesce(c.situacao, '') NOT IN ('Revogada', 'Anulada', 'Suspensa')
            ORDER BY g.ordem, c.encerramento""", (agora,)).fetchall():
        grupos[veredito].append(dict(id=cid, titulo=rotulos.compra(objeto, [m for m in modulos.modulos_pedidos(objeto, "") if m != modulos.FORA]), quem=rotulos.orgao(orgao, unidade, mun, uf), fim=fim,
                          porque=porque, falta=falta or []))
    r = conn.execute("SELECT quando, lidas FROM garimpo_rodadas ORDER BY id DESC LIMIT 1").fetchone()
    return dict(valem=grupos["vale"], agora_nao=grupos["agora_nao"], ultima=r[0].astimezone(db.TZ).replace(tzinfo=None) if r else None, lidas=r[1] if r else 0)
