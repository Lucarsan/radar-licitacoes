"""Estados que o radar olha.

O Ceará é coletado sempre (é a base: M2A, Licitaweb, histórico). Os outros só entram quando são marcados na tela de
oportunidades, e só as licitações de sistemas deles vão para o banco: as demais ficam anotadas em `compras_vistas`,
para não baixar os itens de novo a cada rodada.

  config "ufs"           o que aparece nas telas (padrão: só CE)
  config "ufs_telegram"  de quais estados os alertas e o resumo da manhã falam (padrão: só CE)
  config "ufs_buscadas"  {UF: quando a lista dela ficou completa pela última vez}
  config "ufs_tentadas"  {UF: quando o robô começou a ler a lista dela pela última vez, tenha terminado ou não}
"""
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from . import db, pncp, servicos

BASE = "CE"
NOMES = {"AC": "Acre", "AL": "Alagoas", "AP": "Amapá", "AM": "Amazonas", "BA": "Bahia", "CE": "Ceará", "DF": "Distrito Federal",
         "ES": "Espírito Santo", "GO": "Goiás", "MA": "Maranhão", "MT": "Mato Grosso", "MS": "Mato Grosso do Sul",
         "MG": "Minas Gerais", "PA": "Pará", "PB": "Paraíba", "PR": "Paraná", "PE": "Pernambuco", "PI": "Piauí",
         "RJ": "Rio de Janeiro", "RN": "Rio Grande do Norte", "RS": "Rio Grande do Sul", "RO": "Rondônia", "RR": "Roraima",
         "SC": "Santa Catarina", "SP": "São Paulo", "SE": "Sergipe", "TO": "Tocantins"}
VIZINHOS_CE = ["CE", "PB", "PE", "PI", "RN"]
NORDESTE = ["AL", "BA", "CE", "MA", "PB", "PE", "PI", "RN", "SE"]   # os que a lista pública da M2A cobre
REGIOES = [("Nordeste", NORDESTE), ("Norte", ["AC", "AP", "AM", "PA", "RO", "RR", "TO"]),
           ("Centro-Oeste", ["DF", "GO", "MT", "MS"]), ("Sudeste", ["ES", "MG", "RJ", "SP"]), ("Sul", ["PR", "RS", "SC"])]
ATALHOS = [("Só Ceará", ["CE"]), ("Ceará e vizinhos", VIZINHOS_CE), ("Nordeste", NORDESTE)]

INTERVALO_MIN = 55       # os outros estados são relidos a cada hora (o Ceará, a cada rodada)
MAX_ITENS = 1500         # licitações de fora examinadas por rodada

MIGRACOES = [
    "ALTER TABLE municipios ADD COLUMN IF NOT EXISTS uf text",
    """CREATE TABLE IF NOT EXISTS compras_vistas (
         id text PRIMARY KEY, uf text NOT NULL, atualizado timestamp, encerramento timestamp)""",
]


def limpar(ufs, padrao=(BASE,)):
    """Só siglas válidas, sem repetir, com o Ceará na frente."""
    ok = {str(u).upper() for u in (ufs or [])} & set(NOMES)
    return sorted(ok, key=lambda u: (u != BASE, NOMES[u])) or list(padrao)


def marcados(cfg):
    return limpar(cfg.get("ufs"))


def telegram(cfg):
    """Estados que geram mensagem no Telegram; lista vazia salva = nenhum."""
    return limpar(cfg.get("ufs_telegram", [BASE]), padrao=())


def de_fora(cfg):
    """O que coletar além do Ceará: os marcados na tela e os que avisam no Telegram."""
    return [u for u in limpar(marcados(cfg) + telegram(cfg)) if u != BASE]


def resumo(ufs):
    """'Ceará', 'Ceará e Piauí', 'Ceará +4' para o botão da tela."""
    n = [NOMES[u] for u in ufs]
    return " e ".join(n) if len(" e ".join(n)) <= 18 and len(n) <= 2 else f"{n[0]} +{len(n) - 1}"


def extenso(ufs):
    n = [NOMES[u] for u in ufs]
    return n[0] if len(n) == 1 else ", ".join(n[:-1]) + " e " + n[-1] if n else ""


def carregar_municipios(conn):
    """Municípios do Brasil inteiro com a posição de cada um (a instalação antiga só tinha os 184 do Ceará)."""
    if conn.execute("SELECT count(*) FROM municipios WHERE uf IS NOT NULL").fetchone()[0] >= 5500:
        return
    linhas = [ln.split(";") for ln in (db.RAIZ / "db" / "municipios_br.csv").read_text(encoding="utf-8").splitlines()[1:]]
    with conn.cursor() as cur:
        cur.executemany("""INSERT INTO municipios(ibge, nome, uf, lat, lon) VALUES (%s,%s,%s,%s,%s)
                           ON CONFLICT (ibge) DO UPDATE SET uf = excluded.uf""", linhas)
    conn.commit()


# ------------------------------------------------------------------ coleta dos estados de fora
def _sistema(c):
    """True/False quando o objeto já resolve; None quando só os itens dizem (mesma regra do Ceará)."""
    cats = servicos.classificar(c.get("objetoCompra"), "")
    return True if servicos.SISTEMAS in cats else None


def _de_sistemas(lista, segundos):
    """Separa as licitações de sistemas. Devolve (sistemas, outras); o que não deu tempo ou falhou não entra em nenhuma."""
    sim, nao, duvida = [], [], []
    for c in lista:
        (sim if _sistema(c) else duvida).append(c)
    fim = time.time() + segundos

    def um(c):
        if time.time() > fim:
            return c, None
        try:
            its = pncp.itens(c["orgaoEntidade"]["cnpj"], c["anoCompra"], c["sequencialCompra"], tentativas=2)
        except Exception as ex:  # noqa: BLE001
            print("itens falhou", c.get("numeroControlePNCP"), ex, flush=True)
            return c, None
        return c, " | ".join(" ".join((i.get("descricao") or "").split()) for i in its)[:4000]

    with ThreadPoolExecutor(10) as ex:
        for c, itens in ex.map(um, duvida[:MAX_ITENS]):
            if itens is not None:
                (sim if servicos.SISTEMAS in servicos.classificar(c.get("objetoCompra"), itens) else nao).append(c)
    return sim, nao


def coletar(conn, cfg, mods, gravar, segundos=420):
    """Uma passada pelos estados de fora que estão vencidos, o que espera há mais tempo primeiro.
    O que falhou ou ficou pela metade vai para o fim da fila: um estado grande ou com problema não trava os outros.
    gravar(conn, lista) é o gravar_compras do coletor. Devolve (novas, texto por estado, quantos falharam) ou None."""
    conn = db.viva(conn)
    tentadas = cfg.get("ufs_tentadas") or {}
    buscadas = {u: q for u, q in (cfg.get("ufs_buscadas") or {}).items() if u in NOMES}
    agora = db.agora()
    fila = sorted((u for u in de_fora(cfg)
                   if u not in buscadas or datetime.fromisoformat(buscadas[u]) < agora - timedelta(minutes=INTERVALO_MIN)),
                  key=lambda u: max(buscadas.get(u, ""), tentadas.get(u, "")))
    if not fila:
        return None
    fim, novas, textos, falhas = time.time() + segundos, [], [], 0
    conn.execute("DELETE FROM compras_vistas WHERE encerramento < now() - interval '2 days'")
    conn.commit()
    for uf in fila:
        if time.time() > fim:
            textos.append(f"{uf} fica para a próxima rodada")
            continue
        conn = db.viva(conn)
        db.marcar_buscada(conn, uf, db.agora(), "ufs_tentadas")
        conn.commit()
        try:
            lista = pncp.abertas(uf, mods, tentativas=4)
        except RuntimeError as ex:
            print(f"lista do PNCP falhou para {uf}:", ex, flush=True)
            falhas += 1
            textos.append(f"{uf} falhou")
            continue
        conn = db.viva(conn)   # a lista de um estado grande leva minutos
        vistas = dict(conn.execute("SELECT id, atualizado FROM compras_vistas WHERE uf = %s", (uf,)).fetchall())
        ja = {r[0] for r in conn.execute("SELECT id FROM compras WHERE uf = %s", (uf,)).fetchall()}
        conn.commit()
        atual = lambda c: db.data_pncp(c.get("dataAtualizacaoGlobal") or c.get("dataAtualizacao"))
        conhecidas = [c for c in lista if c["numeroControlePNCP"] in ja]
        a_ver = [c for c in lista if c["numeroControlePNCP"] not in ja
                 and not (c["numeroControlePNCP"] in vistas and vistas[c["numeroControlePNCP"]] == atual(c))]
        sim, nao = _de_sistemas(a_ver, max(30, fim - time.time()))
        conn = db.viva(conn)
        n, _ = gravar(conn, conhecidas + sim)
        novas += n
        with conn.cursor() as cur:
            cur.executemany("""INSERT INTO compras_vistas VALUES (%s,%s,%s,%s) ON CONFLICT (id) DO UPDATE
                               SET atualizado = excluded.atualizado, encerramento = excluded.encerramento""",
                            [(c["numeroControlePNCP"], uf, atual(c), db.data_pncp(c.get("dataEncerramentoProposta"))) for c in nao])
        faltam = len(a_ver) - len(sim) - len(nao)
        # completa quando sobrou no máximo um resto de itens que o PNCP não devolveu; senão continua na próxima rodada
        if faltam <= max(5, len(lista) // 50):
            db.marcar_buscada(conn, uf, agora)
        conn.commit()
        textos.append(f"{uf} {len(lista)} abertas, {len(conhecidas) + len(sim)} de sistemas"
                      + (f" ({faltam} por ler)" if faltam else ""))
        print("outros estados:", textos[-1], flush=True)
    return novas, "; ".join(textos), falhas
