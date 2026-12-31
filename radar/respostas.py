"""E-mails enviados aos órgãos e as respostas deles, ligados à licitação.

  Quem lê o Gmail é a tarefa agendada do projeto (o radar não tem acesso à caixa). Ela grava aqui o que saiu, o que
  chegou, o resumo e os próximos passos. O radar mostra na licitação e nas Etapas, avisa no Telegram e cobra quando a
  disputa se aproxima sem resposta. Tudo só no banco: este repositório é público."""
MIGRACOES = [
    """CREATE TABLE IF NOT EXISTS emails_orgao (
         gmail_thread text PRIMARY KEY, compra_id text NOT NULL REFERENCES compras(id) ON DELETE CASCADE,
         para text, assunto text, link text, enviado_em timestamp NOT NULL,
         estado text NOT NULL DEFAULT 'esperando' CHECK (estado IN ('esperando', 'respondido', 'voltou')),
         respondido_em timestamp, resumo text, passos jsonb NOT NULL DEFAULT '[]',
         conferido_em timestamp, avisado boolean NOT NULL DEFAULT false, visto_em timestamp)""",
    "CREATE INDEX IF NOT EXISTS emails_orgao_compra ON emails_orgao(compra_id)",
]
_COLS = ["gmail_thread", "compra_id", "para", "assunto", "link", "enviado_em", "estado", "respondido_em", "resumo", "passos",
         "conferido_em", "visto_em"]
COBRAR_ANTES = 2   # dias úteis antes da disputa em que a falta de resposta vira aviso


def preparar(conn):
    for m in MIGRACOES:
        conn.execute(m)
    conn.commit()


def avaliar(e, fim, agora):
    """(tom, frase, precisa de você?) de um e-mail. tom: esperando, atrasado, respondido ou voltou."""
    from .vencer import soma_uteis
    if e["estado"] == "voltou":
        return "voltou", "O e-mail voltou sem ser entregue. Confira o endereço ou ligue para o órgão.", not e["visto_em"]
    if e["estado"] == "respondido":
        quando = f" em {e['respondido_em']:%d/%m}" if e["respondido_em"] else ""
        return "respondido", f"O órgão respondeu{quando}.", not e["visto_em"]
    if fim and agora < fim and agora.date() >= soma_uteis(fim.date(), -COBRAR_ANTES):
        return "atrasado", f"O órgão ainda não respondeu e a disputa é em {fim:%d/%m}. Ligue para cobrar.", True
    return "esperando", f"Enviado em {e['enviado_em']:%d/%m às %H:%M}. Esperando a resposta.", False


def ler(conn, ids, prazos, agora):
    """{compra_id: [e-mails, do mais novo ao mais antigo]}; prazos = {compra_id: encerramento}."""
    out = {}
    for r in conn.execute(f"SELECT {', '.join(_COLS)} FROM emails_orgao WHERE compra_id = ANY(%s) ORDER BY enviado_em DESC", (list(ids),)).fetchall():
        e = dict(zip(_COLS, r))
        e["tom"], e["frase"], e["voce"] = avaliar(e, prazos.get(e["compra_id"]), agora)
        out.setdefault(e["compra_id"], []).append(e)
    return out


def no_passo(emails, passo, voce):
    """O próximo passo das Etapas, com o recado do órgão na frente quando ele pede ação."""
    e = next((x for x in emails or [] if x["voce"]), None)
    if not e:
        return passo, voce
    recado = e["frase"] + (f" {e['resumo']}" if e["tom"] == "respondido" and e["resumo"] else "")
    return f"{recado} {passo}", True


def visto(conn, cid):
    conn.execute("UPDATE emails_orgao SET visto_em = now() AT TIME ZONE 'America/Fortaleza' WHERE compra_id=%s AND estado <> 'esperando'", (cid,))


def avisar(conn, enviar):
    """Telegram: uma mensagem por resposta (ou e-mail devolvido) nova. Devolve quantas mandou."""
    from html import escape
    n = 0
    for t, estado, resumo, passos, orgao in conn.execute("""
            SELECT e.gmail_thread, e.estado, e.resumo, e.passos, c.orgao FROM emails_orgao e JOIN compras c ON c.id = e.compra_id
            WHERE e.estado <> 'esperando' AND NOT e.avisado ORDER BY e.respondido_em""").fetchall():
        linhas = [f"<b>{'O e-mail voltou' if estado == 'voltou' else 'O órgão respondeu'}: {escape(orgao or '')}</b>", escape(resumo or "")]
        linhas += [f"{i}. {escape(str(p))}" for i, p in enumerate(passos or [], 1)]
        enviar(conn, "\n".join(x for x in linhas if x))
        conn.execute("UPDATE emails_orgao SET avisado = true WHERE gmail_thread=%s", (t,))
        n += 1
    return n
