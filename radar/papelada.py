"""Tudo o que o edital pede para habilitar, item por item, com a página: documentos, consultas a cadastros de
punidos, declarações e prazos. E a situação da empresa em cada um, na data da disputa.

- `ler(cls)` acha os itens no texto (roda dentro de exigencias.analisar e fica em exigencias_lidas.dados["papelada"]).
- `montar` cruza com o cofre (tabela documentos), com o que habilitacao.py leu e com a tabela `consultas`.
- `consultas` guarda a última conferência em cada cadastro. O robô (radar/sancoes.py) preenche os que publicam a lista
  inteira; os que pedem captcha ou CPF o Lucas confere no site oficial e marca na tela. Nunca guardamos CPF.
"""
import re
from datetime import timedelta

from . import habilitacao as H

MIGRACOES = [
    """CREATE TABLE IF NOT EXISTS consultas (
         cadastro text NOT NULL, alvo text NOT NULL, consta boolean NOT NULL, detalhe text, fonte text NOT NULL,
         conferido_em timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (cadastro, alvo))""",
]
VALE_DIAS = 30   # certidão do TCU vale 30 dias: depois disso a tela pede para conferir de novo


def preparar(conn):
    for m in MIGRACOES:
        conn.execute(m)
    conn.commit()


CONSOLIDADA = "https://certidoes-apf.apps.tcu.gov.br/"
# cadastro: (nome, site onde a pessoa confere)
CADASTROS = {
    "ceis": ("CEIS (empresas inidôneas e suspensas, CGU)", "https://portaldatransparencia.gov.br/sancoes/consulta"),
    "cnep": ("CNEP (empresas punidas, CGU)", "https://portaldatransparencia.gov.br/sancoes/consulta"),
    "cnj": ("Improbidade administrativa (CNJ)", "https://www.cnj.jus.br/improbidade_adm/consultar_requerido.php"),
    "tcu": ("Inidôneos do TCU", "https://portal.tcu.gov.br/responsabilizacao-publica/licitantes-inidoneos/"),
}
_CADASTRO_RE = [
    ("ceis", re.compile(r"\bCEIS\b|EMPRESAS INIDONEAS E SUSPENSAS")),
    ("cnep", re.compile(r"\bCNEP\b|CADASTRO NACIONAL D[EAO]S? EMPRESAS PUNIDAS")),
    ("cnj", re.compile(r"CONDENACOES CIVEIS|IMPROBIDADE_ADM|\bCNIA\b|\bCNCIAI\b|CADASTRO[^.;]{0,60}IMPROBIDADE")),
    ("tcu", re.compile(r"(LISTA|RELACAO|CADASTRO|CERTIDAO)[^.;]{0,40}INIDONE[^.;]{0,80}(TCU|TRIBUNAL DE CONTAS DA UNIAO)|LICITANTES INIDONEOS")),
]
_CONSOLIDADA = re.compile(r"CONSULTA CONSOLIDADA|CERTIDOES-APF")
_SOCIO = re.compile(r"SOCIOS? MAJORITARI")

# documento: (nome, regra no edital, regra no cofre)
DOCS = [
    ("contrato_social", "Contrato social", r"ATO CONSTITUTIVO|CONTRATO SOCIAL|ESTATUTO SOCIAL|REGISTRO COMERCIAL", r"^CONTRATO SOCIAL"),
    ("cnpj", "Cartão CNPJ", r"(INSCRICAO|COMPROVANTE|CARTAO|PROVA)[^.;]{0,60}(CADASTRO NACIONAL D[AE] PESSOAS? JURIDICAS?|\bCNPJ\b)", r"^CARTAO CNPJ"),
    ("identidade", "Identidade do sócio", r"(CEDULA|DOCUMENTO|CARTEIRA) DE IDENTIDADE|DOCUMENTO (OFICIAL )?DE IDENTIFICACAO", r"IDENTIDADE DO SOCIO"),
    ("federal", "Certidão federal", r"(FAZENDA|TRIBUTOS?|DEBITOS|CREDITOS)[^;]{0,60}(FEDERA(L|IS)|NACIONAL)|PGFN|DIVIDA ATIVA DA UNIAO", r"^CERTIDAO.*FEDERAIS"),
    ("fgts", "FGTS (CRF)", r"\bFGTS\b|FUNDO DE GARANTIA", r"FGTS"),
    ("cndt", "Certidão trabalhista (CNDT)", r"\bCNDT\b|DEBITOS (INADIMPLIDOS|TRABALHISTAS)|PERANTE A JUSTICA DO TRABALHO", r"TRABALHISTAS"),
    ("estadual", "Certidão estadual", r"(FAZENDAS?|TRIBUTOS?|DEBITOS|REGULARIDADE)[^;]{0,60}(ESTADUA(L|IS)|DO ESTADO)", r"ESTADUAIS"),
    ("municipal", "Certidão municipal", r"(FAZENDAS?|TRIBUTOS?|DEBITOS|REGULARIDADE)[^;]{0,60}MUNICIPA(L|IS)", r"MUNICIPAIS"),
    ("inscricao", "Inscrição municipal ou estadual", r"INSCRICAO[^.;]{0,30}CADASTROS? DE CONTRIBUINTES?", None),
    ("simplificada", "Certidão simplificada da Junta (prova de ME)", r"CERTIDAO SIMPLIFICADA", r"SIMPLIFICADA"),
    ("alvara", "Alvará de funcionamento", r"ALVARA DE (LOCALIZACAO|FUNCIONAMENTO|LICENCA)", r"ALVARA"),
]
DOCS = [(k, n, re.compile(r), c) for k, n, r, c in DOCS]
# o que habilitacao.py já decide se é exigido mesmo: aqui só se acha a página
_DE_LA = [("atestado", "Atestado de capacidade técnica", H._ATESTADO, "atestado"), ("balanco", "Balanço patrimonial", H._BALANCO, "balanco"),
          ("falencia", "Certidão de falência", H._FALENCIA, "falencia"), ("conselho", "Registro em conselho (CRA/CREA)", H._CONSELHO, "conselho"),
          ("crc_ce", "Cadastro de fornecedor do Estado (CRC)", H._CRC_CE, "crc_ce"),
          ("patrimonio", "Patrimônio ou capital mínimo", H._PATRIMONIO, None)]

DECLARA = [
    ("menor", "Não emprega menor em trabalho proibido", r"MENOR(ES)? DE (18|16|DEZOITO|DEZESSEIS)|ART[^.;]{0,20}7[^;]{0,30}XXXIII"),
    ("pcd", "Cumpre a cota de pessoas com deficiência", r"RESERVA DE CARGOS[^;]{0,60}DEFICIENCIA"),
    ("me", "É microempresa (LC 123)", r"(DECLAR|CUMPRE OS REQUISITOS)[^;]{0,200}(123,? DE|LEI COMPLEMENTAR N? ?\W{0,3}123)"),
    ("impedido", "Não tem impedimento para contratar", r"FATOS? (IMPEDITIVOS?|SUPERVENIENTES?)|INEXISTENCIA DE FATO"),
    ("custos", "O preço cobre os direitos trabalhistas", r"INTEGRALIDADE DOS CUSTOS"),
    ("escravo", "Não usa trabalho degradante ou forçado", r"DECLAR[^;]{0,120}TRABALHO (DEGRADANTE|FORCADO|ESCRAVO)"),
    ("independente", "Proposta feita sem combinar com concorrente", r"ELABORACAO INDEPENDENTE"),
]
DECLARA = [(k, n, re.compile(r)) for k, n, r in DECLARA]
_VINCULO = re.compile(r"(CONJUGE|COMPANHEIRO)[^.;]{0,60}PARENTE|PARENTESCO[^.;]{0,100}(SERVIDOR|DIRIGENTE|AGENTE PUBLICO)")

_N = r"(\d{1,3}) ?(?:\([^)]{0,30}\) ?)?"
PRAZOS = [
    ("assinar", "Assinar o contrato em", re.compile(r"PRAZO DE (?:ATE )?" + _N + r"DIAS?( UTEIS)?[^;]{0,170}(?:ASSINAR|ASSINATURA|ACEITAR)[^.;]{0,40}(?:CONTRATO|INSTRUMENTO|\bATA\b)")),
    ("validade", "Manter a proposta por", re.compile(r"VALIDADE DA PROPOSTA[^;]{0,60}?" + _N + r"DIAS?( UTEIS)?")),
]
_PARTE = re.compile(r"HABILIT|PARTICIPA|REGULARIDADE|QUALIFICACAO|SANCAO|DECLARA|DOCUMENT")
_OUTRO = re.compile(r"PAGAMENTO|EMPENHO|NOTA FISCAL|FISCAL DO CONTRATO|MICROEMPREENDEDOR INDIVIDUAL|SUBCONTRATAD")


def ler(cls):
    """cls = cláusulas de exigencias.analisar. [{chave, grupo, trecho, pagina, doc[, valor]}], um por chave."""
    achou = {}

    def por(chave, grupo, regra, evita=_OUTRO):
        """A melhor cláusula é a da parte de habilitação; a de pagamento só serve se não houver outra."""
        melhor = None
        for c in cls:
            m = regra.search(c["n"])
            if not m:
                continue
            nota = 2 * (not evita.search(c["n"])) + bool(_PARTE.search(c["ti_n"]) or _PARTE.search(c["n"]))
            if melhor is None or nota > melhor[0]:
                melhor = (nota, c, m)
            if nota == 3:
                break
        if melhor and (grupo != "documento" or melhor[0] >= 2):
            _, c, m = melhor
            achou[chave] = dict(chave=chave, grupo=grupo, trecho=re.sub(r"\s+", " ", c["t"]).strip()[:300], pagina=c["p"], doc=c["d"])
        return melhor

    cls = [dict(c, ti_n=H.norm(c.get("ti") or "")) for c in cls]
    por("sicaf", "consulta", re.compile(r"\bSICAF\b"))
    for k, regra in _CADASTRO_RE:
        por(k, "consulta", regra)
    if any(k in achou for k in CADASTROS):
        por("consolidada", "consulta", _CONSOLIDADA)
        por("socio", "consulta", _SOCIO)
    for k, _, regra, _ in DOCS:
        por(k, "documento", regra)
    for k, _, regra, _ in _DE_LA:
        por(k, "documento", regra)
    por("abertura", "aceita", re.compile(r"BALANCO( PATRIMONIAL)? DE ABERTURA|CONSTITUIDAS?[^.;]{0,60}EXERCICIO[^;]{0,120}ABERTURA"), re.compile(r"VEDAD|NAO SERA"))
    for k, _, regra in DECLARA:
        por(k, "declaracao", regra)
    por("vinculo", "declaracao", _VINCULO)
    for k, _, regra in PRAZOS:
        r = por(k, "prazo", regra, re.compile(r"MULTA|PRORROGAD"))
        if r:
            n = int(r[2].group(1))
            achou[k]["valor"] = f"{n} {'dia' if n == 1 else 'dias'}{' úteis' if r[2].group(2) else ''}"
    return list(achou.values())


# ------------------------------------------------------------------ a situação da empresa
SITUACAO = {"ok": "Ok", "falta": "Falta", "conferir": "Conferir", "declarar": "Você declara", "prazo": "Prazo"}


def consultas(conn):
    """{(cadastro, alvo): (consta, detalhe, conferido_em)}"""
    return {(c, a): (x, d, q) for c, a, x, d, q in conn.execute(
        "SELECT cadastro, alvo, consta, detalhe, conferido_em AT TIME ZONE 'America/Fortaleza' FROM consultas").fetchall()}


def anotar(conn, cadastro, alvo, consta, fonte, detalhe=None):
    conn.execute("""INSERT INTO consultas(cadastro, alvo, consta, detalhe, fonte, conferido_em) VALUES (%s,%s,%s,%s,%s,now())
                    ON CONFLICT (cadastro, alvo) DO UPDATE SET consta=EXCLUDED.consta, detalhe=EXCLUDED.detalhe,
                      fonte=EXCLUDED.fonte, conferido_em=now()""", (cadastro, alvo, consta, detalhe, fonte))


def dados(conn):
    """O que montar precisa do banco (uma vez para a lista toda)."""
    return dict(cofre=[(H.norm(n), obs or "", val) for n, obs, val in conn.execute("SELECT nome, obs, validade FROM documentos").fetchall()],
                consultas=consultas(conn), tem=H.empresa(conn))


def _do_cofre(regra, cofre, quando, hoje):
    achado = next(((obs, val) for n, obs, val in cofre if re.search(regra, n)), None)
    if not achado or achado[0].strip().lower().startswith("falta"):
        return "falta", "Ainda não temos."
    val = achado[1]
    if val is None:
        return "ok", "Temos no cofre."
    if val < hoje:
        return "falta", f"Venceu em {val:%d/%m/%Y}: tirar de novo."
    if val < quando:
        return "falta", f"Vence em {val:%d/%m/%Y}, antes da disputa: renovar."
    return "ok", f"Vale até {val:%d/%m/%Y}."


def _da_consulta(cadastro, alvo, cons, agora):
    r = cons.get((cadastro, alvo))
    if not r:
        return "conferir", "Ainda não conferido."
    consta, detalhe, quando = r
    if consta:
        return "falta", f"Consta registro ({detalhe or 'ver no site'}). Conferido em {quando:%d/%m/%Y}."
    if agora - quando > timedelta(days=VALE_DIAS):
        return "conferir", f"Nada consta em {quando:%d/%m/%Y}: conferir de novo."
    return "ok", f"Nada consta{f' ({detalhe})' if detalhe else ''}. Conferido em {quando:%d/%m/%Y}."


def montar(itens, exige, d, quando, agora):
    """[{grupo, nome, situacao, diz, trecho, pagina, doc[, link, cadastro, alvo]}] para a tela, na ordem de leitura.

    itens = ler(); exige = habilitacao_lida.exige; d = dados(conn); quando = data da disputa."""
    por, hoje, out = {i["chave"]: i for i in itens}, agora.date(), []
    quando = quando.date() if quando else hoje
    base = lambda i: dict(trecho=i.get("trecho"), pagina=i.get("pagina"), doc=i.get("doc"))  # noqa: E731

    if "sicaf" in por:
        sit, diz = _do_cofre(r"SICAF", d["cofre"], quando, hoje)
        out.append(dict(base(por["sicaf"]), grupo="consulta", nome="SICAF", situacao=sit, diz=diz if sit == "falta" else "Credenciada. " + diz))
    for k, (nome, link) in CADASTROS.items():
        if k not in por:
            continue
        for alvo in ("empresa", "socio") if "socio" in por else ("empresa",):
            sit, diz = _da_consulta(k, alvo, d["consultas"], agora)
            out.append(dict(base(por["socio"] if alvo == "socio" else por[k]), grupo="consulta", nome=nome + (": empresa" if alvo == "empresa" else ": você, como sócio"),
                            situacao=sit, diz=diz, cadastro=k, alvo=alvo, link=CONSOLIDADA if alvo == "empresa" else link))
    for k, nome, _, cofre in DOCS:
        if k in por:
            sit, diz = _do_cofre(cofre, d["cofre"], quando, hoje) if cofre else ("conferir", "Ver se o edital pede a sua inscrição.")
            out.append(dict(base(por[k]), grupo="documento", nome=nome, situacao=sit, diz=diz, chave=k))
    for k, nome, _, tem in _DE_LA:
        if k in (exige or {}):
            sit = "conferir" if tem is None else "ok" if d["tem"].get(tem) else "falta"
            out.append(dict(base(por.get(k, dict(trecho=str(exige[k])[:300]))), grupo="documento", nome=nome, situacao=sit,
                            diz={"ok": "Temos no cofre.", "falta": "Ainda não temos.", "conferir": "O patrimônio da LCC é R$ 50 mil. Comparar com o mínimo pedido."}[sit]))
            if k == "balanco" and "abertura" in por and sit == "falta":
                out[-1]["diz"] = f"Ainda não temos. Este edital aceita o balanço de abertura para empresa nova (pág. {por['abertura']['pagina']})."
    for k, nome, _ in DECLARA:
        if k in por:
            out.append(dict(base(por[k]), grupo="declaracao", nome=nome, situacao="declarar", diz=""))
    if "vinculo" in por:
        out.append(dict(base(por["vinculo"]), grupo="declaracao", nome="Não tem parente nem vínculo com quem decide no órgão", situacao="declarar", diz=""))
    for k, nome, _ in PRAZOS:
        if k in por:
            out.append(dict(base(por[k]), grupo="prazo", nome=f"{nome} {por[k]['valor']}", situacao="prazo", diz=""))
    return out


def frase_consultas(lista):
    """(classe, frase) das consultas de sanção, para o quadro de decisão. None = o edital não cita."""
    cons = [x for x in lista if x["grupo"] == "consulta" and x.get("cadastro")]
    if not cons:
        return None
    ruim = [x["nome"] for x in cons if x["situacao"] == "falta"]
    if ruim:
        return "ruim", "Consta registro em " + ", ".join(ruim)
    abertas = [x["nome"].split(" (")[0].split(":")[0] + (" (sócio)" if x["alvo"] == "socio" else "") for x in cons if x["situacao"] == "conferir"]
    if abertas:
        return "talvez", "Falta conferir " + ", ".join(abertas)
    return "bom", "Nada consta contra a LCC" + (" nem contra você" if any(x["alvo"] == "socio" for x in cons) else "")
