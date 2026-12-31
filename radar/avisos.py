"""Avisos que mudam a decisão e não são tela nem documento.

- tecnologia: o edital exige banco de dados ou linguagem que não é a nossa (Python com PostgreSQL).
- capa: data da sessão e número escritos no edital, para comparar com o que o órgão publicou no PNCP.
"""
import re
from datetime import date

from . import vencer

NOSSA = "O nosso sistema é feito em Python com banco PostgreSQL"
_OUTRAS = [("SQL Server", r"SQL ?SERVER"), ("Oracle", r"\bORACLE\b"), ("MySQL", r"\bMYSQL\b"), ("Firebird", r"\bFIREBIRD\b"), ("Java", r"\bJ2EE\b|\bJEE\b|\bJAVA\b(?! ?SCRIPT)"),
           (".NET", r"(?<![A-Z0-9])\.NET\b|DOT ?NET|\bASP\.NET\b"), ("PHP", r"\bPHP\b"), ("Delphi", r"\bDELPHI\b"), ("C#", r"\bC#")]
_OUTRAS = [(n, re.compile(r)) for n, r in _OUTRAS]
_SITE = re.compile(r"(HTTPS?:|WWW\.)\S+(\s\S*(PHP|ASP)\S*)?|\S+\.(PHP|ASPX?|NET(\.BR)?)\b\S*", re.I)
_OBRIGA = re.compile(r"\bDEVE(M|RA|RAO)?\b|OBRIGATORI|\bSER DESENVOLVID|UTILIZAR|COMPATIVEL COM SGBD|\bEXIGID")
_ACEITA = re.compile(r"POSTGRE|PYTHON|\bOU OUTR|DENTRE OUTR|ENTRE OUTR|POR EXEMPLO|\bEX\.|SIMILAR|EQUIVALENTE|SOFTWARE LIVRE|LEVANTAMENTO|ATUALMENTE|LEGADO|MIGRA|CONVERS|IMPORTA|EXPORTA|INTEGRA(R|CAO)|CONSUM|EVIDENCIA|PROFISSIONA|CERTIFICAD|VARREDURA|VULNERABILIDADE|NAO (SE )?LIMITA")


def tecnologia(cls):
    """A exigência, no formato de exigencias.SERVICOS, ou None. O mesmo edital costuma falar do banco num item e da linguagem em outro."""
    achou, onde = [], []
    for c in cls:
        n = c["n"]
        # linha enorme de pontilhado trava a regra do endereço de site: filtrar antes
        if len(n) > 900 or not any(r.search(n) for _, r in _OUTRAS) or not _OBRIGA.search(n) or _ACEITA.search(n):
            continue
        n = _SITE.sub(" ", n)
        novas = [nome for nome, r in _OUTRAS if r.search(n) and nome not in achou]
        if novas:
            achou += novas
            onde.append(c)
    if not achou:
        return None
    c = onde[0]
    return dict(tipo="Tecnologia diferente da nossa", situacao="falta", detalhe=", ".join(achou[:5]), pagina=c["p"], doc=c["d"],
                texto=" / ".join(re.sub(r"\s+", " ", x["t"]).strip()[:260] for x in onde[:2]),
                como=f"{NOSSA}. Perguntar ao órgão, antes da proposta, se aceita equivalente." + (f" Também na pág. {onde[1]['p']}." if len(onde) > 1 and onde[1]["p"] != c["p"] else ""))


_SESSAO = re.compile(r"(?:ABERTURA DA SESSAO|DATA D[AE] (?:SESSAO|ABERTURA|DISPUTA|REALIZACAO)|INICIO DA (?:SESSAO|DISPUTA)|SESSAO PUBLICA|ABERTURA DAS PROPOSTAS)[^;]{0,60}?\b" + vencer._DATA)
_NUMERO = re.compile(r"(?:PREGAO|DISPENSA|CONCORRENCIA|\bPE\b)(?: ELETRONIC[AO])?[ ,-]*(?:N[Oº°.]* ?)?0*(\d{1,4})/(20\d\d)")


def capa(cls):
    """{sessao: [[data, página]], titulo: [número, ano], numeros: {número/ano: página}} do que está escrito nos arquivos."""
    datas, numeros, titulo = {}, {}, None
    for c in cls:
        for m in _SESSAO.finditer(c["n"]):
            d = vencer._data(m.groups())
            if d:
                datas.setdefault(d.isoformat(), c["p"])
        for m in _NUMERO.finditer(c["n"]):
            k = f"{int(m.group(1))}/{m.group(2)}"
            numeros.setdefault(k, c["p"])
            if not titulo and c["p"] == 1:
                titulo = k
    return dict(sessao=[[d, p] for d, p in datas.items()][:8], titulo=titulo, numeros=dict(list(numeros.items())[:12]))


def diferencas(cp, encerramento, numero, ano):
    """Frases do que o edital diz e o PNCP publicou diferente."""
    out = []
    if not cp:
        return out
    if cp["sessao"] and encerramento:
        fim = encerramento.date()
        if all(abs((date.fromisoformat(d) - fim).days) > 2 for d, _ in cp["sessao"]):
            d, p = max(cp["sessao"])
            out.append(f"Data: a pág. {p} do edital marca a sessão para {date.fromisoformat(d):%d/%m/%Y} e o PNCP diz {fim:%d/%m/%Y}. Pode ter sido adiada")
    m = re.fullmatch(r"\D*0*(\d{1,4})(?:/20\d\d)?", (numero or "").strip())
    if m and cp["titulo"]:
        n, a = cp["titulo"].split("/")
        # só quando o próprio edital usa os dois números: o PNCP às vezes tem numeração do portal
        if n != m.group(1) and f"{m.group(1)}/{a}" in cp["numeros"]:
            out.append(f"Número: a capa do edital diz {n}/{a} e a pág. {cp['numeros'][m.group(1) + '/' + a]} e o PNCP dizem {m.group(1)}/{a}")
    return out
