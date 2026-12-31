"""Portais de compras onde a empresa se cadastra para receber avisos e disputar (M2A, SilGov, Estado do CE, SICAF...).

Para cada portal: situação do cadastro, com que login se entra (nunca a senha), próximo passo e quais documentos do
cofre (tabela documentos) o portal pede e quais já foram enviados. A validade vem do cofre: renovou a certidão lá,
o painel avisa em quais portais ela precisa ser reenviada.
"""
from datetime import date

SITUACOES = [("pronto", "Pronto"), ("andamento", "Em andamento"), ("nao_iniciado", "Não iniciado")]
SITUACAO_NOME = dict(SITUACOES)

MIGRACOES = [
    """CREATE TABLE IF NOT EXISTS portais (
         id serial PRIMARY KEY, nome text NOT NULL UNIQUE, url text, login text,
         situacao text NOT NULL DEFAULT 'nao_iniciado', proximo text, obs text, ordem int NOT NULL DEFAULT 100,
         atualizado timestamptz NOT NULL DEFAULT now())""",
    # linha existe = o portal pede o documento; enviado_em preenchido = já está anexado lá
    """CREATE TABLE IF NOT EXISTS portal_docs (
         portal_id int NOT NULL REFERENCES portais(id) ON DELETE CASCADE,
         documento_id int NOT NULL REFERENCES documentos(id) ON DELETE CASCADE,
         enviado_em date, PRIMARY KEY (portal_id, documento_id))""",
    # validade do documento que foi anexado no portal (a do cofre muda quando a certidão é renovada)
    "ALTER TABLE portal_docs ADD COLUMN IF NOT EXISTS validade_enviada date",
]

# Documentos de habilitação que todo portal pede (nomes exatos do cofre).
_BASICOS = ["Contrato social (última alteração consolidada)", "Cartão CNPJ",
            "Documento de identidade do sócio administrador",
            "Certidão negativa de débitos federais e dívida ativa da União (Receita/PGFN)",
            "Certificado de regularidade do FGTS (CRF)", "Certidão negativa de débitos trabalhistas (CNDT)",
            "Certidão negativa de débitos estaduais (SEFAZ-CE)", "Certidão negativa de débitos municipais (Fortaleza)",
            "Certidão negativa de falência e recuperação judicial", "Balanço patrimonial do último exercício"]
_ENVIO = "2026-12-21"

# Estado em 21/12/2026 (cadastros feitos com o Lucas). Só entra quando a tabela está vazia; depois se edita na tela.
PADRAO = [
    dict(nome="M2A", url="https://compras.m2atecnologia.com.br/", login="CNPJ só números", situacao="pronto",
         proximo="Anexar estadual, falência, balanço, DRE, alvará e inscrição municipal quando tirar",
         obs="Plano gratuito: avisos + CRC. Participação avulsa R$ 129,90 por processo. Assinatura ICP pede e-CNPJ A1. "
             "No formulário de documento, a data tem que ser digitada de verdade, senão o anexo fica pendente.",
         pede=_BASICOS + ["Atestado de capacidade técnica", "Alvará de funcionamento"],
         enviados=_BASICOS[:6] + ["Certidão negativa de débitos municipais (Fortaleza)"]),
    dict(nome="SilGov", url="https://app.silgov.com.br/", login="lucas@ficoupronto.com", situacao="pronto",
         proximo="Nada urgente: cadastro validado em 21/12, já pode participar",
         obs="A validação exige um documento com assinatura gov.br (assinador.iti.br): foi o contrato social.",
         pede=_BASICOS[:3], enviados=_BASICOS[:3]),
    dict(nome="Estado do Ceará (CRC / S2GPR)", url="https://s2gpr.sefaz.ce.gov.br/", login="gov.br do Lucas",
         situacao="andamento",
         proximo="Esperar a SEPLAG incluir o CEP 60875-633 e refazer o pré-cadastro",
         obs="Travou no endereço (CEP não existe na base). Pedido feito por WhatsApp (85 3125-8055) e e-mail "
             "atendimento@seplag.ce.gov.br em 21/12. Lista de documentos a conferir quando destravar.",
         pede=_BASICOS + ["Certidão simplificada da JUCEC (prova de ME)"], enviados=[]),
    dict(nome="SICAF (Compras.gov.br)", url="https://www.gov.br/compras/pt-br/sicaf", login="gov.br do Lucas",
         proximo="Fazer o credenciamento com a conta gov.br (prata ou ouro)",
         obs="Cadastro federal; também serve de prova de habilitação em muitos editais municipais.",
         pede=_BASICOS + ["Certidão simplificada da JUCEC (prova de ME)"], enviados=[]),
    dict(nome="BR Conectado", url=None, login=None, proximo="Cadastrar (um site por município, ex.: comprasassare.com.br)",
         pede=_BASICOS, enviados=[]),
    dict(nome="Licita+Brasil", url="https://licitamaisbrasil.com.br/", login=None, proximo="Cadastrar",
         pede=_BASICOS, enviados=[]),
    dict(nome="BLL Compras", url="https://bll.org.br/", login=None, proximo="Cadastrar",
         pede=_BASICOS, enviados=[]),
]


def carregar(conn):
    """Cria os portais padrão na primeira vez. Não mexe em nada depois que a tabela tem linhas."""
    if conn.execute("SELECT count(*) FROM portais").fetchone()[0]:
        return 0
    docs = {n: (i, v) for n, i, v in conn.execute("SELECT nome, id, validade FROM documentos").fetchall()}
    for i, p in enumerate(PADRAO):
        pid = conn.execute(
            """INSERT INTO portais(nome, url, login, situacao, proximo, obs, ordem) VALUES (%s,%s,%s,%s,%s,%s,%s)
               RETURNING id""",
            (p["nome"], p.get("url"), p.get("login"), p.get("situacao", "nao_iniciado"), p.get("proximo"),
             p.get("obs"), i)).fetchone()[0]
        for nome in p["pede"]:
            if nome in docs:
                env = nome in p["enviados"]
                conn.execute("""INSERT INTO portal_docs(portal_id, documento_id, enviado_em, validade_enviada)
                                VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                             (pid, docs[nome][0], _ENVIO if env else None, docs[nome][1] if env else None))
    return len(PADRAO)


def cadastro(conn, nome):
    """(situação, frase) do cadastro da LCC no portal da disputa, pelo nome de rotulos.portal. None = portal não informado."""
    if not nome:
        return None
    chave = "SICAF" if nome == "Compras.gov.br" else nome
    r = conn.execute("SELECT situacao FROM portais WHERE nome ILIKE %s ORDER BY ordem LIMIT 1", (chave.replace("%", "") + "%",)).fetchone()
    s = r[0] if r else "nao_iniciado"
    return s, {"pronto": "a LCC tem cadastro", "andamento": "cadastro da LCC em andamento"}.get(s, "a LCC ainda não tem cadastro lá")


def estado_doc(doc, hoje):
    """Situação de um documento pedido por um portal.
    doc: dict com enviado_em, validade_enviada (a do arquivo que está no portal), validade (a do cofre hoje) e
    falta (o documento ainda não foi tirado)."""
    if doc["falta"]:
        return "tirar"  # nem temos o documento ainda
    if not doc["enviado_em"]:
        return "enviar"  # temos, falta anexar no portal
    no_portal, cofre = doc.get("validade_enviada"), doc["validade"]
    if no_portal and cofre and cofre > no_portal:
        return "renovado"  # o cofre já tem uma certidão mais nova que a do portal
    v = no_portal or cofre
    if v and v < hoje:
        return "vencido"  # o que está lá venceu: renovar e reenviar
    if v and (v - hoje).days <= 15:
        return "vence"
    return "ok"


def resumo(docs, hoje: date):
    """Conta por situação os documentos de um portal."""
    r = {"pede": len(docs), "ok": 0, "vence": 0, "vencido": 0, "renovado": 0, "enviar": 0, "tirar": 0}
    for d in docs:
        r[estado_doc(d, hoje)] += 1
    r["enviados"] = r["ok"] + r["vence"] + r["vencido"] + r["renovado"]
    return r


def falta_tirar(obs, tem_arquivo, validade):
    """Documento que ainda não existe: a observação do cofre começa com "Falta" (convenção da página Documentos)."""
    return bool(obs and obs.strip().lower().startswith("falta")) and not tem_arquivo and not validade
