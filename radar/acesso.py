"""Prova de que dava para entrar numa dispensa "Não se aplica" (sem modo de disputa no PNCP).

Regra (Lucas, 16/12/2026): uma dispensa só aparece no radar com PROVA de que era aberta. Sem prova, fica escondida.
O título do arquivo não serve de prova, nem para um lado nem para o outro: o SILGOV/UMUPP chama de
"DISPENSA SEM CONCORRENCIA" tanto o aviso aberto (Coreaú: 2 propostas no período de 06 a 12/05) quanto o que só foi
para o PNCP junto com o resultado (Groaíras: publicado no PNCP em 08/12 já com a Licilink vencedora).

Prova = o documento convida os interessados ("torna público para o conhecimento dos interessados", "os fornecedores
interessados deverão apresentar suas propostas") E traz o prazo das propostas (data). Além disso o aviso precisa ter
chegado ao PNCP antes do prazo acabar: se o órgão só publicou no PNCP depois, ninguém de fora viu a tempo.

Resultado em acesso_provas.acesso:
  aviso      convite + prazo, publicado no PNCP antes do fim do prazo: dava para disputar
  lances     idem, com fase de lances ("dispensa eletrônica com disputa")
  tarde      convite + prazo, mas o PNCP só recebeu depois do prazo: não dava (para quem acompanha o PNCP)
  sem_prova  nenhum documento lido traz convite com prazo (ou não deu para ler): escondida

    python -m radar.acesso                 # lê as pendentes (o coletor chama)
    python -m radar.acesso --todas         # relê todas as dispensas "Não se aplica" de sistemas
    python -m radar.acesso --ver ID        # mostra o que achou numa licitação
"""
import argparse
import re
import time
from datetime import datetime, timedelta

from . import db
from . import julgamento as J
from .normaliza import norm

MIGRACOES = [
    """CREATE TABLE IF NOT EXISTS acesso_provas (
         compra_id text PRIMARY KEY REFERENCES compras(id) ON DELETE CASCADE, acesso text NOT NULL,
         prazo timestamp, convite text, trecho_prazo text, fonte text, lido_em timestamptz NOT NULL DEFAULT now())""",
]

# folga entre o fim do prazo e a publicação no PNCP (fuso, publicação no mesmo dia)
FOLGA = timedelta(days=1)

_CONVITE = re.compile(
    r"TORNA(?:-SE)? ?PUBLICO[^.]{0,160}?INTERESSAD"
    r"|(?:FORNECEDORES|EMPRESAS|LICITANTES)? ?INTERESSAD[AO]S (?:EM PARTICIPAR[^.]{0,80}?)?(?:DEVERAO|PODERAO) "
    r"(?:APRESENTAR|ENVIAR|ENCAMINHAR|CADASTRAR|REGISTRAR|INSERIR)[^.]{0,30}?PROPOSTA"
    r"|CONVIDA(?:MOS)? (?:OS |AS )?(?:EMPRESAS|INTERESSADOS|FORNECEDORES)[^.]{0,120}?PROPOSTA")
_LANCES = re.compile(r"DISPENSA ?ELETRONICA ?COM ?DISPUTA|FASE ?DE ?LANCES|ETAPA ?DE ?LANCES|DISPUTA ?DE ?LANCES")
# onde o documento diz o prazo das propostas; a data vem logo depois
_ANCORA = re.compile(
    r"(?:PERIODO|PRAZO|DATA|LIMITE|RECEBIMENTO|ENVIO|APRESENTACAO|ENTREGA|CADASTRAMENTO|INSERCAO|ACOLHIMENTO|ENCAMINHAMENTO)"
    r"[^.]{0,40}?PROPOSTAS?"
    r"|ENDERECO (?:DO )?PORTAL"          # cabeçalho do SILGOV: ENDEREÇO PORTAL <link> DATA 30/03/2026 HORÁRIO 15:00
    r"|SESSAO PUBLICA|ABERTURA DA SESSAO")
_MESES = {"JANEIRO": 1, "FEVEREIRO": 2, "MARCO": 3, "ABRIL": 4, "MAIO": 5, "JUNHO": 6, "JULHO": 7, "AGOSTO": 8,
          "SETEMBRO": 9, "OUTUBRO": 10, "NOVEMBRO": 11, "DEZEMBRO": 12}
_DATA = re.compile(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](20\d\d)\b"
                   r"|\b(\d{1,2}) DE (" + "|".join(_MESES) + r") DE (20\d\d)\b")
_HORA = re.compile(r"^[^0-9]{0,25}?(\d{1,2}) ?(?:[:H]) ?(\d{2})?")
_JANELA = 260


def _data(m, resto):
    if m.group(1):
        d, mes, a = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        d, mes, a = int(m.group(4)), _MESES[m.group(5)], int(m.group(6))
    h = _HORA.match(resto)
    hh, mm = (int(h.group(1)), int(h.group(2) or 0)) if h else (23, 59)
    try:
        return datetime(a, mes, d, hh if hh < 24 else 23, mm if mm < 60 else 0)
    except ValueError:
        return None


def prazo(t):
    """(datetime do fim do prazo das propostas, trecho) no texto normalizado, ou (None, None).
    Com "DE ... ATÉ ...", vale a data depois do ATÉ."""
    for a in _ANCORA.finditer(t):
        jan = t[a.end():a.end() + _JANELA]
        datas = list(_DATA.finditer(jan))
        if not datas:
            continue
        m = datas[0]
        if len(datas) > 1 and re.search(r"\bATE\b:? ?(?:O DIA |DIA )?$", jan[datas[0].end():datas[1].start()][-40:]):
            m = datas[1]   # "DE 27/04 ... ATÉ: 04/05": vale o fim
        quando = _data(m, jan[m.end():m.end() + 40])
        if quando:
            return quando, t[max(0, a.start() - 20):a.end() + m.end() + 25].strip()
    return None, None


def analisar(texto):
    """dict(convite, lances, prazo, trecho_prazo) de um documento."""
    t = norm(texto)
    c = _CONVITE.search(t)
    quando, trecho = prazo(t)
    return dict(convite=t[max(0, c.start() - 60):c.end() + 60].strip() if c else None,
                lances=bool(_LANCES.search(t)), prazo=quando, trecho_prazo=trecho)


def decidir(achados, publicado):
    """achados = [analisar(...)] dos documentos; publicado = data de publicação no PNCP. Devolve (acesso, prova)."""
    convite = next((a["convite"] for a in achados if a["convite"]), None)
    com_prazo = [a for a in achados if a["prazo"]]
    if not convite or not com_prazo:
        return "sem_prova", dict(convite=convite, prazo=com_prazo[0]["prazo"] if com_prazo else None,
                                 trecho_prazo=com_prazo[0]["trecho_prazo"] if com_prazo else None)
    p = max(com_prazo, key=lambda a: a["prazo"])
    prova = dict(convite=convite, prazo=p["prazo"], trecho_prazo=p["trecho_prazo"])
    if publicado and publicado > p["prazo"] + FOLGA:
        return "tarde", prova
    return ("lances" if any(a["lances"] for a in achados) else "aviso"), prova


# ------------------------------------------------------------------ leitura dos arquivos
def _texto(dados, ocr):
    from .valor_edital import _texto as so_texto
    t = so_texto(dados)
    if J._escaneado(t) and ocr and J.ocr_disponivel():
        t = J._ocr(dados, 4)
    return t


def ler(conn, cid, ocr=True, max_arquivos=4, mostrar=False):
    """Lê os arquivos de uma licitação e grava a prova. Devolve (acesso, prova, fonte).
    mostrar: imprime o começo do texto de cada documento (para conferir à mão)."""
    pub = conn.execute("SELECT publicado FROM compras WHERE id=%s", (cid,)).fetchone()[0]
    arqs = conn.execute("SELECT titulo, tipo, url FROM compra_arquivos WHERE compra_id=%s ORDER BY seq", (cid,)).fetchall()
    conn.commit()
    achados, fontes = [], []
    for titulo, tipo, url in arqs[:max_arquivos]:
        try:
            dados = J.baixar(url)
        except Exception:  # noqa: BLE001
            continue
        if not dados or len(dados) > J.MAX_PDF:
            continue
        for nome, pdf in J._pdfs(dados, titulo or tipo or "arquivo"):
            texto = _texto(pdf, ocr)
            if J._escaneado(texto):
                continue
            a = analisar(texto)
            if mostrar:
                print(f"===== {nome}\n{texto[:6000]}\n----- {a}", flush=True)
            achados.append(a)
            fontes.append(nome)
            if a["convite"] and a["prazo"]:
                break
    acesso, prova = decidir(achados, pub)
    fonte = (" | ".join(fontes) or ("nenhum arquivo legível" if arqs else "nenhum arquivo no PNCP"))[:300]
    conn = J._viva(conn)
    conn.execute("""INSERT INTO acesso_provas (compra_id, acesso, prazo, convite, trecho_prazo, fonte, lido_em)
                    VALUES (%s,%s,%s,%s,%s,%s,now())
                    ON CONFLICT (compra_id) DO UPDATE SET acesso=EXCLUDED.acesso, prazo=EXCLUDED.prazo,
                      convite=EXCLUDED.convite, trecho_prazo=EXCLUDED.trecho_prazo, fonte=EXCLUDED.fonte, lido_em=now()""",
                 (cid, acesso, prova["prazo"], (prova["convite"] or "")[:400] or None,
                  (prova["trecho_prazo"] or "")[:400] or None, fonte))
    conn.commit()
    return acesso, prova, fonte


# dispensas sem modo de disputa no PNCP, de sistemas, que o radar não viu abertas
_ALVO = """c.modalidade_id = 8 AND c.historico AND c.eh_sistema AND c.duplicata_de IS NULL
           AND coalesce(c.disputa, '') NOT ILIKE '%%com disputa%%'"""


def pendentes(conn, todas=False):
    extra = "" if todas else "AND NOT EXISTS (SELECT 1 FROM acesso_provas p WHERE p.compra_id = c.id)"
    return [r[0] for r in conn.execute(f"SELECT c.id FROM compras c WHERE {_ALVO} {extra} ORDER BY c.publicado DESC").fetchall()]


def rodar(conn, ids, segundos=None, ocr=True):
    inicio, cont = time.time(), {}
    for i, cid in enumerate(ids):
        if segundos and time.time() - inicio > segundos:
            break
        try:
            acesso, prova, fonte = ler(conn, cid, ocr=ocr)
        except Exception as ex:  # noqa: BLE001
            print("falhou", cid, ex, flush=True)
            conn = J._viva(conn)
            continue
        cont[acesso] = cont.get(acesso, 0) + 1
        print(f"{i + 1}/{len(ids)} {cid} {acesso} prazo={prova['prazo']} | {fonte[:80]}", flush=True)
    print("resumo:", cont, flush=True)
    return cont


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--todas", action="store_true")
    ap.add_argument("--ver")
    ap.add_argument("--texto", action="store_true")
    ap.add_argument("--segundos", type=int, default=240)
    a = ap.parse_args()
    cx = db.conectar()
    for m in MIGRACOES:
        cx.execute(m)
    cx.commit()
    if a.ver:
        print(ler(cx, a.ver, mostrar=a.texto))
    else:
        rodar(cx, pendentes(cx, a.todas), None if a.todas else a.segundos)
