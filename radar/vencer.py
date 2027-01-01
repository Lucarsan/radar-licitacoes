"""Como vencer cada licitação: preço mínimo, por quanto fecharam as parecidas, os passos com data e as dúvidas para o órgão.

- `ler` tira do edital as regras da disputa (lances, prazos, valores, e-mail). Roda junto da leitura das exigências
  (exigencias.analisar) e fica em exigencias_lidas.dados["disputa"].
- `conta` faz o preço mínimo com as premissas. PREMISSAS são estimativas; os valores do dono ficam só no banco
  (config "premissas_preco" e a tabela vencer_dados), porque este repositório é público.
- `parecidas` procura, nas licitações de sistemas com resultado, as de texto e tamanho parecidos.
- `passos` e `duvidas` são regras sem banco: dá para testar com um dict. `montar` junta tudo para a tela.
"""
import json
import math
import re
import time
from collections import Counter
from datetime import date, timedelta

from . import db, respostas, rotulos
from .fmt import brl
from .normaliza import norm

MIGRACOES = [
    """CREATE TABLE IF NOT EXISTS vencer_dados (
         compra_id text PRIMARY KEY REFERENCES compras(id) ON DELETE CASCADE, premissas jsonb NOT NULL DEFAULT '{}',
         perguntado_em date)""",
]


def preparar(conn):
    for m in MIGRACOES:
        conn.execute(m)
    conn.commit()


# ------------------------------------------------------------------ o que o edital diz da disputa
_MES = {m: i for i, m in enumerate("JANEIRO FEVEREIRO MARCO ABRIL MAIO JUNHO JULHO AGOSTO SETEMBRO OUTUBRO NOVEMBRO DEZEMBRO".split(), 1)}
_DATA = r"(?:(\d{1,2})[Oº]? DE (" + "|".join(_MES) + r") DE (20\d\d)|(\d{1,2})/(\d{1,2})/(20\d\d))"
_HORARIO = re.compile(r"LANCES[^.;]{0,40}?(\d{1,2})[:H](\d{2})?\s*H?(?:ORAS|MIN)? ?(?:AS|ATE|A) (?:AS )?(\d{1,2})[:H]?(\d{2})?")
_SEM_PRORROGAR = re.compile(r"LANCES[^;]{0,260}SEM (QUALQUER )?(POSSIBILIDADE DE )?PRORROGA")
_ROBO = re.compile(r"PARAMETRIZA\w+ (DE|O|DO) (SEU )?VALOR (FINAL )?MINIMO|VALOR FINAL MINIMO")
_CRITERIO = [("técnica e preço", re.compile(r"(CRITERIO|JULGAMENTO|TIPO)[^.;]{0,60}TECNICA E PRECO")),
             ("maior desconto", re.compile(r"CRITERIO DE JULGAMENTO[^.;]{0,25}MAIOR DESCONTO")),
             ("menor preço por lote", re.compile(r"MENOR PRECO,? (GLOBAL )?(POR|DO) (LOTE|GRUPO)")),
             ("menor preço por item", re.compile(r"MENOR PRECO,? (POR|DO) ITEM")),
             ("menor preço total", re.compile(r"MENOR PRECO,? GLOBAL|CRITERIO DE JULGAMENTO[^.;]{0,30}MENOR PRECO"))]
_ASSINAR = re.compile(r"(?:PRAZO DE|DENTRO DO PRAZO DE|EM|ATE) (?:ATE )?0?(\d{1,2}) ?(?:\([A-Z]+\) ?)?DIAS?( UTEIS)?")
_E_ASSINAR = re.compile(r"(ADJUDICATARI|CONVOCA|VENCEDOR)[^;]{0,220}ASSINA")
_NAO_ASSINAR = re.compile(r"GARANTIA|DIVULGA|PUBLICA(CAO|DO)|DEVOLVID|ATA DE REGISTRO")
_IMPLANTAR = re.compile(r"(IMPLANTAC|MIGRAC|INICIO DA (EXECUCAO|PRESTACAO))[^;]{0,160}?\b(?:DE|EM|ATE|IMPLANTACAO:) (?:ATE )?0?(\d{1,3}) ?(?:\([A-Z ]+\) ?)?DIAS( UTEIS| CORRIDOS)?")
_FUNCAO = re.compile(r"^\W*[\d.,) ]*(O SISTEMA |A FERRAMENTA |O MODULO )?(DEVE(RA)? )?PERMIT|POSSIBILIT")
_ATE_DIA = re.compile(r"(MIGRAC|IMPLANTAC|TRANSIC)[^;]{0,230}?\bATE (?:O DIA |DIA )?" + _DATA)
_COMECA = re.compile(r"(VIGENCIA|EXECUCAO|PRESTACAO DOS SERVICOS)[^;]{0,130}?\b(?:A PARTIR DE|INICIARA EM|INICIO EM) " + _DATA)
_VIGENCIA = re.compile(r"VIGENCIA[^;]{0,90}?\b(\d{1,2}) ?(?:\([A-Z ]+\) ?)?MESES")
_AJUSTADA = re.compile(r"(\d{1,2}) ?(?:\([A-Z]+\) ?)?HORAS?[^;]{0,120}(PROPOSTA|DOCUMENTOS DE HABILITACAO)|PROPOSTA[^;]{0,160}(?:PRAZO DE|EM ATE) 0?(\d{1,2}) ?(?:\([A-Z]+\) ?)?HORAS?")
_PLANTAO = re.compile(r"(ATENDIMENTO|SUPORTE|PLANTAO|CHAMADO)[^;]{0,160}(24 ?[X/] ?0?7|24 HORAS POR DIA|SABADOS, DOMINGOS E FERIADOS)|24 ?[X/] ?0?7[^;]{0,60}(ATENDIMENTO|SUPORTE)")
_NAO_PLANTAO = re.compile(r"NAO DISPOE|JUSTIFICA|DISPONIVEL E OPERANTE|ACESSO REMOTO")
_GARANTIA = re.compile(r"GARANTIA D[EA] PROPOSTA|GARANTIA DE PARTICIPACAO")
_SEM_GARANTIA = re.compile(r"NAO (SERA|HAVERA|SE)[^;]{0,40}(EXIG|GARANTIA)|DISPENSAD")
_PCT = re.compile(r"(\d(?:[.,]\d+)?) ?%")
_METADE = re.compile(r"INEXEQU|50 ?%[^;]{0,80}(ORCAD|ESTIMAD)")
_TOTAL = re.compile(r"\b(?:CUSTO|VALOR|PRECO)\b(?: (?:TOTAL|GLOBAL|MAXIMO|ESTIMADO|ANUAL|DA|DE|DO|PARA|A|PRESENTE|ESTA|CONTRATACAO|LICITACAO|SERVICO|OBJETO)){1,9}[ :,]*(?:E|SERA)?(?: DE)?[: ]*R\$ ?(\d{1,3}(?:\.\d{3})*,\d{2})")
_ESCLARECE = re.compile(r"ESCLARECIMENTO|\bDUVIDAS?\b|IMPUGNA")
_SO_PORTAL = re.compile(r"(DEVERAO|SOMENTE|EXCLUSIVAMENTE|DIRETAMENTE|NAO SERAO CONHECID|DEVENDO PROTOCOLAR)[^;]{0,260}(PLATAFORMA|CHAT|CAMPO|SISTEMA ELETRONICO|LICITANET)")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_DE_PLATAFORMA = re.compile(r"licitamaisbrasil|bll|bnc|licitanet|portaldecompraspublicas|m2a|bbmnet|serpro|licitardigital|brconectado", re.I)
_LIMITE = re.compile(r"ATE (?:AS [^;]{0,20})?0?(\d) ?(?:\([A-Z]+\) ?)?(?:DIAS? UTE?IS|DIA UTIL|DIAS?) (?:ANTES|ANTERIOR)")
_AMBIENTE = re.compile(r"\d ?(GB|TB)\b|WORDPRESS|JOOMLA|DRUPAL|VISITAS MENSAIS|ACESSOS MENSAIS")


def _data(g):
    try:
        return date(int(g[2]), _MES[g[1]], int(g[0])) if g[0] else date(int(g[5]), int(g[4]), int(g[3]))
    except (ValueError, KeyError):
        return None


def _num(s):
    return float(s.replace(".", "").replace(",", "."))


def ler(cls):
    """cls = [{t, n, p, d}] (exigencias.analisar). Só o que foi achado aparece; cada achado traz a página."""
    r = {}

    def por(k, c, **v):
        r.setdefault(k, dict(v, pagina=c["p"]))

    totais, emails, fortes, criterio, ambiente = {}, Counter(), Counter(), {}, False
    for i, c in enumerate(cls):
        n = c["n"]
        if len(n) > 1500:
            continue
        for k, regra in _CRITERIO:
            if regra.search(n) and not re.search(r"QUANDO ADOTADO|CASO O CRITERIO|CONFORME O CASO", n):
                criterio.setdefault(k, c)
                break
        m = _HORARIO.search(n)
        if m and int(m.group(1)) < 24 and int(m.group(1)) < int(m.group(3)) < 24:
            por("lances", c, inicio=f"{int(m.group(1))}h{(m.group(2) or '').replace('00', '')}", fim=f"{int(m.group(3))}h{(m.group(4) or '').replace('00', '')}")
        if _SEM_PRORROGAR.search(n):
            por("sem_prorrogar", c)
        if _ROBO.search(n):
            por("robo", c)
        if _E_ASSINAR.search(n) and not _NAO_ASSINAR.search(n):
            m = _ASSINAR.search(n)
            if m:
                por("assinar", c, dias=int(m.group(1)), uteis=bool(m.group(2)))
        if not _FUNCAO.search(n):
            for m in _IMPLANTAR.finditer(n):
                # o prazo da reunião, do cronograma ou do projeto não é o da implantação
                if 0 < int(m.group(3)) <= 365 and not re.search(r"CRONOGRAMA|REUNIAO|PLANO DE|DIAGNOSTICO|PROJETO", n[max(0, m.start() - 60):m.end()]):
                    k = "comecar" if m.group(2) or re.search(r"\bINICIAR\b", n) else "implantar"
                    por(k, c, dias=int(m.group(3)), uteis=(m.group(4) or "").strip() == "UTEIS")
        m = _ATE_DIA.search(n)
        if m and _data(m.groups()[1:]):
            por("ate_dia", c, dia=_data(m.groups()[1:]).isoformat())
        m = _COMECA.search(n)
        if m and _data(m.groups()[1:]):
            por("comeca", c, dia=_data(m.groups()[1:]).isoformat())
        m = _VIGENCIA.search(n)
        if m and 1 <= int(m.group(1)) <= 60 and "GARANTIA" not in n and "CERTIFICAD" not in n:
            por("vigencia", c, meses=int(m.group(1)))
        if re.search(r"ULTIMO LANCE|MAIS BEM CLASSIFICADO|PRIMEIRO LUGAR", n):
            m = _AJUSTADA.search(n)
            if m:
                por("ajustada", c, horas=int(m.group(1) or m.group(3)))
        if _PLANTAO.search(n) and not _NAO_PLANTAO.search(n) and not _FUNCAO.search(n):
            por("plantao", c)
        if _GARANTIA.search(n):
            if _SEM_GARANTIA.search(n):
                r["sem_garantia"] = True
            elif re.search(r"\bDEVERA|SERA (PRESTADA|EXIGIDA|DE)|FIXADA|OBRIGAT|PERCENTUAL", n):
                p = _PCT.search(n)
                if "garantia" not in r or p and not r["garantia"]["pct"]:
                    r["garantia"] = dict(pct=float(p.group(1).replace(",", ".")) if p else None, pagina=c["p"])
        if _METADE.search(n):
            por("exequibilidade", c, metade="50" in n)
        if n.count("R$") == 1 and not re.search(r"\b(LOTE|ITEM|GRUPO) N?0*\d|GARANTIA|LIMITE|EXCLUSIV|MICROEMPRESA|MENSA(L|IS)\b.{0,12}R\$", n):
            for m in _TOTAL.finditer(n):
                totais.setdefault(_num(m.group(1)), c["p"])
        ambiente = ambiente or bool(_AMBIENTE.search(n))
        # e-mail para perguntar: o que está na frase de dúvidas vale mais que o do rodapé
        falou = _ESCLARECE.search(n)
        for e in _EMAIL.findall(c["t"]):
            e = e.strip(".-_").lower()
            if not _DE_PLATAFORMA.search(e.split("@")[1]):
                emails[e] += 1
                fortes[e] += bool(falou)
                if falou or e not in r.get("_pag", {}):
                    r.setdefault("_pag", {})[e] = c["p"]
        if falou and re.search(r"PEDIDO|SOLICITA|PETIC|IMPUGNA", n):
            m = _LIMITE.search(n)
            if m:
                por("perguntar_ate", c, dias=int(m.group(1)), uteis="UTE" in m.group(0) or "UTIL" in m.group(0) or "UTIS" in m.group(0))
            m = re.search(r"\bATE " + _DATA, n)
            if m and _data(m.groups()):
                por("perguntar_dia", c, dia=_data(m.groups()).isoformat())
            if _SO_PORTAL.search(n) and not _EMAIL.search(c["t"]):
                por("so_portal", c)
    pags = r.pop("_pag", {})
    if emails:
        e = max(emails, key=lambda e: (fortes[e], bool(re.match(r"licita|cpl|compras|pregao", e)), emails[e]))
        r["email"] = dict(endereco=e, pagina=pags[e], certo=bool(fortes[e]))
        if fortes[e]:
            r.pop("so_portal", None)
    if r.pop("sem_garantia", False):
        r.pop("garantia", None)
    if criterio:   # o primeiro que o edital declara; técnica e preço vence porque muda tudo
        k = "técnica e preço" if "técnica e preço" in criterio else next(iter(criterio))
        r["criterio"] = dict(nome=k, pagina=criterio[k]["p"])
    r["totais"] = [dict(valor=v, pagina=p) for v, p in totais.items()][:8]
    r["ambiente"] = ambiente
    return r


# ------------------------------------------------------------------ dias úteis
def _pascoa(ano):
    a, b, c = ano % 19, ano // 100, ano % 100
    d, e = b // 4, b % 4
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    L = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * L) // 451
    return date(ano, (h + L - 7 * m + 114) // 31, (h + L - 7 * m + 114) % 31 + 1)


def util(d):
    """Dia útil no país inteiro (feriado local não entra)."""
    p = _pascoa(d.year)
    moveis = {p - timedelta(days=x) for x in (48, 47, 2)} | {p + timedelta(days=60)}
    return d.weekday() < 5 and d not in moveis and (d.month, d.day) not in {
        (1, 1), (4, 21), (5, 1), (9, 7), (10, 12), (11, 2), (11, 15), (11, 20), (12, 25)}


def soma_uteis(d, n):
    passo = 1 if n > 0 else -1
    while n:
        d += timedelta(days=passo)
        if util(d):
            n -= passo
    return d


# ------------------------------------------------------------------ a conta do preço mínimo
# (chave, rótulo, explicação). Os números iniciais são estimativas, para trocar na tela.
CAMPOS = [("servidor", "Servidor e cópia de segurança, por mês", "Plano de US$ 50 no Render com banco, dólar a R$ 5,68"),
          ("horas_mes", "Horas de suporte por mês", "4 horas e mais 2 por módulo pedido além do primeiro"),
          ("valor_hora", "Quanto vale sua hora", "Estimativa"),
          ("horas_inicio", "Horas para implantar", "16 horas e mais 12 por módulo pedido além do primeiro"),
          ("plantao", "Plantonista contratado, por mês", "Zero se você mesmo atender"),
          ("outros_mes", "Outros gastos por mês", ""),
          ("outros_inicio", "Outros gastos uma vez só", "Viagem, equipamento, garantia"),
          ("imposto", "Imposto (%)", "O mesmo dos Ajustes; confirme com o contador"),
          ("margem", "Lucro mínimo (%)", "O mesmo dos Ajustes")]
PREMISSAS = dict(servidor=300, valor_hora=60, plantao=0, outros_mes=0, outros_inicio=0)
# um terço da hora de um salário de R$ 3.000 nas 554 horas do mês fora do expediente (sobreaviso), sem encargos
PLANTONISTA = 2500


def premissas(cfg, modulos=1, suas=None):
    extra = max(0, min(modulos, 12) - 1)
    p = dict(PREMISSAS, horas_mes=4 + 2 * extra, horas_inicio=16 + 12 * extra, imposto=cfg["imposto_pct"] + cfg["taxas_pct"], margem=cfg["margem_min_pct"])
    p.update(cfg.get("premissas_preco") or {})
    p.update(suas or {})
    return {k: float(v) for k, v in p.items() if k != "teto"}


def conta(p, meses):
    """empata = sem lucro nem prejuízo; minimo = com o lucro mínimo. Valores do contrato inteiro."""
    mes = p["servidor"] + p["horas_mes"] * p["valor_hora"] + p["plantao"] + p["outros_mes"]
    inicio = p["horas_inicio"] * p["valor_hora"] + p["outros_inicio"]
    custo = mes * meses + inicio
    sobra = 1 - p["imposto"] / 100
    com_lucro = sobra - p["margem"] / 100
    if com_lucro <= 0.01:
        return None
    return dict(custo=custo, empata=math.ceil(round(custo / sobra, 2)), minimo=math.ceil(round(custo / com_lucro, 2)), mes=mes, inicio=inicio)


# ------------------------------------------------------------------ por quanto fecharam as parecidas
_CACHE = dict(quando=0, base=None)
VALE_POR = 3600


# palavras que todo edital de sistema tem: não dizem do que é a compra
_COMUNS = set("""TIC PARA COM QUE DO DA UMA POR PELO PELA NO NA AO SEM SISTEM SOFTWA MODULO SOLUCA FERRAM CONFOR TODO CONTRA EMPRES ESPECI SERVIC
    PRESTA MANUTE PREVEN CORRET EVOLUT SUPORT TECNIC ATENDE NECESS SECRET MUNICI CAMARA TECNOL INFORM CONTIN IMPLAN TREINA PREFEI LICENC USO LOCACA
    OUTRO JUNTO FORNEC GESTAO DESTIN INCLUI OBJETO CEARA ELETRO ESTADO INTEGR OPERAC DEMAI UTILIZ DADO WEB CONFIG MES CESSAO DIREIT DISPON VISAND
    ASSIM PUBLIC COMUNI EXECUC DESENV MIGRAC SEGURA GARANT ASSEGU""".split())


def _assunto(t):
    """Radicais que dizem do que é a compra ('sites' e 'sítio' viram SITE)."""
    r = {w.rstrip("S")[:6] for w in re.findall(r"[A-Z0-9]{3,}", norm(t[:1500])) if not w.isdigit()}
    return {"SITE" if w == "SITIO" else w for w in r} - _COMUNS


def _base(conn):
    """Licitações de sistemas com resultado: texto em radicais, estimado e fechado dos mesmos itens."""
    if _CACHE["base"] and time.time() - _CACHE["quando"] < VALE_POR:
        return _CACHE["base"]
    out = []
    for cid, uf, mod, obj, itens, orgao, muni, enc, est, hom in conn.execute("""
            SELECT c.id, c.uf, c.modalidade_id, c.objeto, left(string_agg(i.descricao, ' | ' ORDER BY i.numero), 900), c.orgao, c.municipio,
                   c.encerramento, sum(coalesce(nullif(i.valor_total, 0), i.quantidade * i.valor_unit_est)), sum(r.total)
            FROM compras c JOIN compra_itens i ON i.compra_id = c.id
            JOIN (SELECT compra_id, item, min(valor_total) AS total FROM compra_resultados
                  WHERE coalesce(ordem, 1) = 1 AND coalesce(situacao, '') NOT ILIKE 'cancel%%' AND valor_total > 0
                  GROUP BY 1, 2) r ON r.compra_id = c.id AND r.item = i.numero
            WHERE c.eh_sistema AND c.duplicata_de IS NULL GROUP BY c.id""").fetchall():
        est, hom = float(est or 0), float(hom or 0)
        if est > 0 and 0.05 <= hom / est <= 1.02:
            out.append(dict(id=cid, uf=uf, modalidade=mod, objeto=obj, orgao=orgao, municipio=muni, quando=enc, estimado=est, fechou=hom,
                            fica=min(1, hom / est), r=_assunto(f"{obj} {itens or ''}")))
    vezes = Counter(w for x in out for w in x["r"])
    peso = {w: math.log(1 + len(out) / n) for w, n in vezes.items()}
    for x in out:
        x["norma"] = math.sqrt(sum(peso[w] ** 2 for w in x["r"])) or 1
    _CACHE.update(quando=time.time(), base=(out, peso))
    return _CACHE["base"]


SEMELHANTE, POUCAS = 0.125, 3


def parecidas(conn, cid, texto, teto):
    """dict(lista, fica) com até 8 de assunto parecido e valor entre um quarto e quatro vezes o desta.

    fica = mediana do quanto sobrou do teto depois da disputa (0,8 = fechou 20% abaixo)."""
    base, peso = _base(conn)
    r = _assunto(texto)
    norma = math.sqrt(sum(peso.get(w, 0) ** 2 for w in r)) or 1
    achadas, vistas = [], set()
    for x in base:
        if x["id"] == cid or teto and not teto / 4 <= x["estimado"] <= teto * 4:
            continue
        nota = sum(peso[w] ** 2 for w in r & x["r"]) / (norma * x["norma"])
        if nota >= SEMELHANTE:
            achadas.append((nota, x))
    out = []
    achadas = [a for a in achadas if a[0] >= max(b[0] for b in achadas) / 2]
    for nota, x in sorted(achadas, key=lambda a: -a[0]):
        chave = (x["orgao"], round(x["estimado"]), round(x["fechou"]))   # o mesmo órgão repetindo a mesma compra conta uma vez
        if chave not in vistas:
            vistas.add(chave)
            out.append(dict(x, nota=nota))
    out = out[:8]
    fica = sorted(x["fica"] for x in out)
    n = len(fica)
    meio = None if n < POUCAS else (fica[n // 2] if n % 2 else (fica[n // 2 - 1] + fica[n // 2]) / 2)
    return dict(lista=out, fica=meio)


# ------------------------------------------------------------------ dúvidas para o órgão
def _dia(iso):
    return date.fromisoformat(iso)


def _uteis(x):
    n = x["dias"]
    return f"{n} {'dia' if n == 1 else 'dias'}" + ((" útil" if n == 1 else " úteis") if x.get("uteis") else "")


def outros_totais(d, valor):
    """Totais do edital que não batem com o do PNCP (nem são o valor de um mês, nem de N meses)."""
    valor = float(valor or 0)
    out = []
    for t in d.get("totais", []):
        k = t["valor"] / valor if valor else 0
        if 0.3 <= k <= 3 and abs(k - 1) > 0.005 and abs(k - 2) > 0.01:
            out.append(t)
    return out


def pedir_equivalente(ex):
    """(curta, assunto, pergunta) quando o edital exige banco ou linguagem que não é a nossa (avisos.tecnologia), ou None."""
    x = next((i for i in (ex or {}).get("exigencias", []) if i.get("tipo") == "Tecnologia diferente da nossa"), None)
    if not x:
        return None
    citas = []
    for t in x["texto"].split(" / "):
        m = re.match(r"\W*(\d+(?:\.\d+)*)[.)]?\s+(.+)", t)
        citas.append(f"o item {m.group(1)} diz \"{m.group(2).strip(' .')}\"" if m else f"consta \"{t.strip(' .')}\"")
    onde = f"Na página {x['pagina']}" + (f" ({x['doc']})" if x.get("doc") else "")
    mais = re.search(r"Também na pág\. (\d+)", x.get("como") or "")
    return (f"Exige {x['detalhe']}, e o nosso sistema usa Python com PostgreSQL", "Tecnologia equivalente",
            f"{onde}, {' e '.join(citas)}{f' (este na página {mais.group(1)})' if mais else ''}."
            "\nSerá aceita tecnologia equivalente, no nosso caso Python com banco de dados PostgreSQL, desde que o sistema atenda a todas as funções e aos requisitos "
            "de segurança, desempenho e integração? O acesso é pelo navegador, e a linguagem e o banco de dados não mudam as funções entregues nem geram custo de licença para o órgão."
            "\nSe não for aceita, qual é a justificativa técnica e em que parte do Estudo Técnico Preliminar ela consta? "
            "Se a exigência não for indispensável, pedimos incluir \"ou tecnologia equivalente\" no texto, "
            "já que o art. 41, I, da Lei nº 14.133/2021 só admite indicar marca com justificativa formal.")


# contradição de presença: (assunto, pergunta) pelo nome que exigencias.MOMENTOS dá a cada momento
_A_DISTANCIA = {
    "Implantação": ("Implantação", "A implantação poderá ser feita à distância?"),
    "Treinamento": ("Treinamento", "O treinamento poderá ser feito à distância?"),
    "Suporte": ("Suporte técnico", "O suporte poderá ser prestado à distância?"),
    "Todo o serviço no local": ("Local da execução", "Os serviços poderão ser prestados à distância?"),
    "Alguém nosso no local toda semana": ("Presença no local", "Será preciso manter alguém no local toda semana?"),
}


def _prazo(t):
    """'30 dias útil' e 'até o 10º dia úteis' na concordância certa."""
    t = re.sub(r"\bdias útil\b", "dias úteis", re.sub(r"º dia úteis\b", "º dia útil", t.strip()))
    return re.sub(r"\b1 dias( úteis)?\b", lambda m: "1 dia" + (" útil" if m.group(1) else ""), t)


def _paginas(a, b, diz_a, diz_b):
    return f"A página {a} {diz_a} e a mesma página {diz_b}" if a == b else f"A página {a} {diz_a} e a página {b} {diz_b}"


def perguntar_diferenca(f):
    """(assunto, pergunta) para o órgão, da frase de contradição que o radar mostra. Nenhum comentário nosso vai junto."""
    m = re.match(r"Data: a pág\. (\d+) do edital marca a sessão para ([\d/]+) e o PNCP diz ([\d/]+)", f)
    if m:
        return DATA_EM_DUVIDA, f"A página {m[1]} do edital marca a sessão para {m[2]} e o PNCP informa {m[3]}. Qual é a data correta?"
    m = re.match(r"Número: a capa do edital diz (\S+) e a pág\. (\d+) e o PNCP dizem (\S+)", f)
    if m:
        return "Número da licitação", f"A capa do edital traz o número {m[1]}. A página {m[2]} e o PNCP trazem {m[3]}. Qual é o número correto?"
    m = re.match(r"Pagamento: a pág\. (\d+) diz (.+) e a pág\. (\d+) diz (.+)", f)
    if m:
        return "Prazo de pagamento", _paginas(m[1], m[3], f"prevê {_prazo(m[2])}", f"prevê {_prazo(m[4])}") + ". Qual é o prazo correto?"
    m = re.match(r"(.+): a pág\. (\d+) exige presença e a pág\. (\d+) aceita à distância", f)
    if m:
        assunto, pergunta = _A_DISTANCIA.get(m[1], (m[1], "Poderá ser à distância?"))
        return assunto, _paginas(m[2], m[3], "exige presença", "admite atendimento à distância ou presença só quando necessário") + f". {pergunta}"
    m = re.match(r"Prova de conceito: a pág\. (\d+) (pede .+) e (?:a mesma página|a pág\. (\d+)) (pede \d+%)", f)
    if m:
        return "Prova de conceito", _paginas(m[1], m[3] or m[1], m[2], m[4]) + ". Qual é o percentual mínimo correto?"
    assunto, _, resto = f.partition(": ")
    resto = (resto or f).replace("pág.", "página")
    return (assunto if _ else "Divergência no edital"), resto[0].upper() + resto[1:].rstrip(".") + ". Qual informação está correta?"


DATA_EM_DUVIDA = "Data da disputa"


def duvidas(d, valor, fim, ex=None, objeto=""):
    """[(curta, assunto, pergunta)]: o que o edital deixa em aberto e muda o preço ou o prazo. `curta` é para a tela do radar."""
    out = []
    ex = ex or {}
    tec = pedir_equivalente(ex)
    if tec:   # vem primeiro: sem resposta positiva não dá para participar
        out.append(tec)
    outros = outros_totais(d, valor)
    if outros:
        t = outros[0]
        out.append((f"Dois valores máximos: {brl(valor)} e {brl(t['valor'])}", "Valor máximo",
                    f"O PNCP informa {brl(valor)} e a página {t['pagina']} do edital informa {brl(t['valor'])}. Qual é o valor máximo aceito para a proposta?"))
    sessao = fim.date() if fim else None
    com = d.get("comeca")
    if com and sessao and _dia(com["dia"]) < sessao:
        out.append((f"O contrato começaria em {_dia(com['dia']):%d/%m}, antes da disputa", "Início do contrato",
                    f"A página {com['pagina']} indica início em {_dia(com['dia']):%d/%m/%Y}, data anterior à disputa, marcada para {sessao:%d/%m/%Y}. "
                    "O início e os 12 meses passam a contar da assinatura do contrato?".replace("os 12 meses", "a vigência")))
    ate = d.get("ate_dia")
    if ate and sessao and sessao <= _dia(ate["dia"]) <= sessao + timedelta(days=15):
        ass = d.get("assinar")
        out.append((f"Só {(_dia(ate['dia']) - sessao).days} dias entre a disputa e o fim da migração", "Prazo da migração",
                    f"A página {ate['pagina']} pede a transição concluída até {_dia(ate['dia']):%d/%m/%Y}. Como a disputa é em {sessao:%d/%m/%Y}"
                    + (f" e o prazo para assinar o contrato é de {_uteis(ass)}" if ass else "")
                    + ", essa data será mantida ou contará da assinatura?"))
    if re.search(r"HOSPEDAGEM|MIGRACAO", norm(objeto)) and re.search(r"\bSITES?\b|SITIO|PORTAL", norm(objeto)) and not d.get("ambiente"):
        out.append(("O edital não diz o tamanho nem a tecnologia do site", "Site atual",
                    "Em qual tecnologia o site atual foi feito, quanto espaço em disco ele ocupa e quantos acessos recebe por mês?"))
    out += [(f, *perguntar_diferenca(f)) for f in ex.get("contradicoes", [])]
    if any(m["momento"] == "poc" and m["nivel"] == "nao_diz" for m in (ex.get("presenca") or {}).get("momentos", [])):
        out.append(("Não diz se a demonstração é à distância", "Demonstração do sistema", "A demonstração do sistema poderá ser feita à distância, por videoconferência?"))
    return out


def limite_perguntar(d, fim, modalidade):
    """(último dia para perguntar, de onde veio)."""
    if d.get("perguntar_dia"):
        return _dia(d["perguntar_dia"]["dia"]), "edital"
    if not fim:
        return None, None
    if d.get("perguntar_ate"):
        q = d["perguntar_ate"]
        return (soma_uteis(fim.date(), -q["dias"]) if q["uteis"] else fim.date() - timedelta(days=q["dias"])), "edital"
    return (soma_uteis(fim.date(), -3), "lei") if modalidade != 8 else (None, None)


def email(c, perguntas, empresa):
    """Assunto e texto prontos. perguntas = [(assunto, pergunta)]. Só vai o que é preciso para o órgão saber quem pergunta."""
    tipo = "Dispensa" if c.get("modalidade_id") == 8 else (c.get("modalidade") or "Licitação").split(" - ")[0]
    qual = f"{tipo} nº {c['numero']}/{c['ano']}" if c.get("numero") and "/" not in str(c["numero"]) else f"{tipo} nº {c.get('numero') or ''}".strip()
    de = "do" if norm(tipo).startswith(("PREG", "LEIL", "CREDENC", "CONCURSO", "DIALOGO")) else "da"
    proc = f"processo {c['processo']}" if c.get("processo") else ""
    um = len(perguntas) == 1
    itens = "\n\n".join(f"{titulo}\n{p}" if um else f"{i}. {titulo}\n{p}" for i, (titulo, p) in enumerate(perguntas, 1))
    fim = c.get("encerramento")
    # a data não entra no fecho quando é ela que está em dúvida
    fecho = (f"Agradecemos se puderem responder antes da disputa, marcada para {fim:%d/%m/%Y}."
             if fim and all(t != DATA_EM_DUVIDA for t, _ in perguntas) else "Agradecemos se puderem responder antes da disputa.")
    quem = "\n".join(x for x in (empresa.get("representante"), empresa.get("razao_social"),
                                 f"CNPJ {empresa['cnpj']}" if empresa.get("cnpj") else None, empresa.get("telefone")) if x)
    return (f"Pedido de esclarecimento: {qual}" + (f", {proc}" if proc else ""),
            f"Olá,\n\nTemos interesse em participar {de} {qual}{f' ({proc})' if proc else ''} e pedimos {'um esclarecimento' if um else 'os esclarecimentos abaixo'} "
            f"antes de enviar a proposta.\n\n{itens}\n\n{fecho}\n\nAtenciosamente,\n{quem}\n\nReferência no PNCP: {c['id']}")


# ------------------------------------------------------------------ os passos
def _lances(c, d):
    """(título, texto) de como são os lances."""
    disputa, dia = norm(c.get("disputa") or ""), f"{c['encerramento']:%d/%m}" if c.get("encerramento") else ""
    if c.get("modalidade_id") == 8:
        if "COM DISPUTA" not in disputa and not d.get("lances"):
            return "Caprichar no preço da proposta", ("Não achei fase de lances: a proposta já é o seu preço final." if d else
                                                      "O edital ainda não foi lido: confira se há lances. Se não houver, a proposta já é o preço final.")
        h = d.get("lances")
        t = (f"Dia {dia}, das" if dia else "Das") + f" {h['inicio']} às {h['fim']}." if h else f"Começa em {dia}, quando fecha o envio." if dia else "O órgão ainda vai marcar a data."
        if d.get("sem_prorrogar"):
            t += f" Acaba {'às ' + h['fim'] if h else 'na hora marcada'} em ponto, sem prorrogar: os minutos finais decidem."
        return "Dar lances", t
    regra = {"ABERTO": "Lances por 10 minutos, e cada lance no fim dá mais 2 minutos.",
             "ABERTO-FECHADO": "Lances por 15 minutos e mais até 10 de surpresa. Depois, os melhores mandam um último preço fechado em 5 minutos.",
             "FECHADO-ABERTO": "Só as melhores propostas iniciais vão para os lances: comece com preço já competitivo.",
             "FECHADO": "Sem lances: a proposta já é o seu preço final."}.get(disputa.replace(" ", ""), "")
    return ("Caprichar no preço da proposta" if disputa == "FECHADO" else "Dar lances"), (f"Sessão a partir de {dia}. {regra}" if dia else f"O órgão ainda vai marcar a data. {regra}").strip()


def passos(c, d, preco, hab=None, ex=None, perguntas=(), ate=None, hoje=None, andamento=None):
    """[{titulo, texto, alerta}] na ordem em que acontecem."""
    out, ex, hab = [], ex or {}, hab or {}
    fim, portal = c.get("encerramento"), rotulos.portal(c.get("plataforma"), c.get("link")) or "portal da disputa"

    def por(titulo, texto, alerta=False):
        out.append(dict(titulo=titulo, texto=texto, alerta=alerta))

    if andamento:
        por("Tirar as dúvidas com o órgão", andamento)
    elif perguntas:
        passou = ate and hoje and hoje > ate
        por("Tirar as dúvidas com o órgão", "O texto está pronto abaixo." + (
            f" O prazo para perguntar acabou em {ate:%d/%m}." if passou else f" Pergunte até {ate:%d/%m}." if ate else " Quanto antes, melhor."), bool(passou))
    if hab.get("juntar"):
        por("Juntar o que falta", "Falta " + ", ".join(hab["juntar"]) + ". Sem isso a LCC é inabilitada, mesmo com o menor preço.", True)
    elif hab.get("juntar") is None:
        por("Conferir os documentos pedidos", "O robô não achou a lista de documentos. Abra o edital.")
    for m in (ex.get("presenca") or {}).get("momentos", []):
        if m["momento"] == "visita" and m["nivel"] == "obriga":
            por("Fazer a visita técnica", f"É obrigatória antes da proposta (pág. {m['pagina']}).", True)
    t = f"No {portal}, até {fim:%d/%m} às {fim:%H:%M}." if fim else f"No {portal}."
    com_lances = _lances(c, d)[0] == "Dar lances"
    if preco.get("inicial"):
        t += f" Comece em {brl(preco['inicial'], 0)}" + (", o teto, e baixe nos lances." if com_lances and preco["inicial"] == preco.get("teto") else ".")
    if preco.get("minimo") and d.get("robo"):
        t += f" Deixe {brl(preco['minimo'], 0)} como valor mínimo: o sistema baixa os lances sozinho até ele."
    por("Mandar a proposta", t)
    g = d.get("garantia")
    if g:
        v = f" ({brl(preco['teto'] * g['pct'] / 100, 0)})" if g["pct"] and preco.get("teto") else ""
        por("Pagar a garantia da proposta", f"{('%g' % g['pct']).replace('.', ',')}% do valor{v}, junto com a proposta (pág. {g['pagina']})." if g["pct"]
            else f"O edital pede (pág. {g['pagina']}).", True)
    presencial = any(m["momento"] == "sessao" and m["nivel"] == "obriga" for m in (ex.get("presenca") or {}).get("momentos", []))
    if (d.get("criterio") or {}).get("nome") == "técnica e preço":
        por("Montar a proposta técnica", f"Não ganha só o menor preço: a técnica também dá pontos (pág. {d['criterio']['pagina']}).", True)
    titulo, t = _lances(c, d)
    por(titulo, ("A disputa é no local. " if presencial else "") + t + (f" Não desça de {brl(preco['minimo'], 0)}." if preco.get("minimo") and com_lances else ""), presencial)
    aj = d.get("ajustada")
    t = f"Se ficar em primeiro, em até {aj['horas']} {'hora' if aj['horas'] == 1 else 'horas'} depois de chamado (pág. {aj['pagina']})." if aj else "Só depois da disputa, se ficar em primeiro. Fique de olho no chat."
    metade = preco.get("teto") and preco.get("minimo") and preco["minimo"] < preco["teto"] / 2
    if metade:
        t += f" Abaixo de {brl(preco['teto'] / 2, 0)}, metade do teto, separe a planilha de custos: o órgão pode pedir prova de que o preço se paga."
    por("Enviar os documentos", t)
    for m in (ex.get("presenca") or {}).get("momentos", []):
        if m["momento"] == "poc":
            por("Demonstrar o sistema", f"O edital pede demonstração (pág. {m['pagina']}). Ensaie o roteiro antes.", True)
    ass, imp, ate_dia = d.get("assinar"), d.get("implantar"), d.get("ate_dia")
    t = [f"Contrato em {_uteis(ass)} depois de chamado" if ass else "", f"implantação até {_dia(ate_dia['dia']):%d/%m}" if ate_dia else f"implantação em {_uteis(imp)}" if imp else ""]
    t = " e ".join(x for x in t if x)
    curto = bool(ate_dia and fim and (_dia(ate_dia["dia"]) - fim.date()).days <= 15 or imp and imp["dias"] <= 10)
    por("Assinar e entregar", (t[0].upper() + t[1:] + "." if t else "O prazo não apareceu na leitura: confira no edital.") + (" Ensaie a implantação antes da disputa." if curto else ""), curto)
    return out


# ------------------------------------------------------------------ o que a tela usa
def montar(conn, c, cfg, itens="", hab=None, ex=None, modulos=(), hoje=None):
    """Tudo do quadro "Como vencer". c = web._compra; hab = habilitacao.situacao; ex = exigencias.resumo da licitação."""
    from . import valor_edital
    linha = conn.execute("SELECT dados->'disputa' FROM exigencias_lidas WHERE compra_id=%s", (c["id"],)).fetchone()
    d = (linha[0] if linha else None) or {}
    suas, perguntado = conn.execute("SELECT premissas, perguntado_em FROM vencer_dados WHERE compra_id=%s", (c["id"],)).fetchone() or ({}, None)
    publicado = float(valor_edital.melhor(c.get("valor"), c.get("valor_edital"), c.get("valor_edital_tipo")) or 0)
    outros = outros_totais(d, publicado)
    # na dúvida vale o menor: proposta acima do teto é desclassificada
    teto = float(suas.get("teto") or 0) or min([publicado] + [t["valor"] for t in outros] if publicado else [0])
    meses = (d.get("vigencia") or {}).get("meses") or c.get("valor_edital_meses") or 12
    p = premissas(cfg, len(modulos) or 1, suas)
    k = conta(p, meses)
    minimo = k["minimo"] if k else None
    par = parecidas(conn, c["id"], f"{c['objeto']} {itens}", teto)
    costuma = round(teto * par["fica"]) if teto and par["fica"] else None
    com_lances = _lances(c, d)[0] == "Dar lances" and norm(c.get("disputa") or "") != "FECHADO-ABERTO"
    # sem lances a proposta é o preço final: entra no preço que costuma vencer, sem descer do mínimo
    inicial = teto if com_lances else min(teto, max(costuma or teto, minimo or 0))
    nao_cabe = bool(teto and minimo and minimo > teto)   # os passos não mandam dar lance num preço que não se paga
    preco = dict(teto=teto, minimo=None if nao_cabe else minimo, inicial=None if nao_cabe else inicial or None)
    ds = duvidas(d, publicado, c.get("encerramento"), ex, c["objeto"])
    if suas.get("teto"):
        ds = [x for x in ds if not x[0].startswith("Dois valores")]
    enviados = respostas.ler(conn, [c["id"]], {c["id"]: c.get("encerramento")}, db.agora()).get(c["id"], [])
    if enviados:
        perguntado = enviados[0]["enviado_em"]
    ate, fonte = limite_perguntar(d, c.get("encerramento"), c.get("modalidade_id"))
    hoje = hoje or db.agora().date()
    fora = [i.get("tipo") for i in (ex or {}).get("exigencias", []) if i["situacao"] == "falta" and i.get("tipo") and not (d.get("plantao") and "plantao" in norm(i["tipo"]).lower())]
    construir = sum(1 for i in (ex or {}).get("exigencias", []) if i["situacao"] == "falta" and not i.get("tipo"))
    contratado = conta(dict(p, plantao=PLANTONISTA), meses) if d.get("plantao") and not p["plantao"] else None
    assunto, texto = email(c, [x[1:] for x in ds], cfg.get("empresa") or {}) if ds else ("", "")
    return dict(lido=bool(d), d=d, p=p, conta=k, meses=meses, teto=teto, inicial=preco["inicial"], publicado=publicado, teto_menor=bool(outros) and not suas.get("teto"),
                minimo=minimo, costuma=costuma, parecidas=par["lista"], fica=par["fica"], veredito=veredito(teto, k, costuma, contratado),
                contratado=contratado, fora=fora, construir=construir, folga=bool(teto and minimo and teto > 8 * minimo),
                passos=passos(c, d, preco, hab, ex, ds, ate, hoje, enviados[0]["frase"] if enviados else f"Perguntado em {perguntado:%d/%m}. Esperando a resposta." if perguntado else None), duvidas=ds, assunto=assunto, texto=texto,
                emails=enviados, para=(d.get("email") or {}), so_portal=bool(d.get("so_portal")), perguntado=perguntado, campos=CAMPOS, suas=suas,
                ate=ate, ate_fonte=fonte, perguntar_passou=bool(ate and hoje > ate))


def veredito(teto, k, costuma, contratado=None):
    """(tom, frase) que abre o quadro."""
    if not k:
        return "ruim", "Imposto e lucro somam 100% ou mais: corrija a conta."
    if not teto:
        return "neutro", "O órgão não divulgou o teto. Use o seu mínimo como limite."
    if k["empata"] > teto:
        return "ruim", f"Não se paga: só para empatar você precisa de {brl(k['empata'], 0)}, acima do teto."
    if k["minimo"] > teto:
        return "ruim", "Empata, mas não dá o lucro mínimo nem no teto."
    if costuma and k["minimo"] > costuma:
        return "talvez", "Cabe no teto, mas as parecidas fecharam abaixo do seu mínimo."
    if contratado and contratado["empata"] > teto:
        return "talvez", "Só se paga se você mesmo fizer o plantão de 24 horas."
    if costuma:
        return "bom", "O preço que costuma vencer paga a sua conta."
    return "neutro", "Cabe no teto. Não achei licitações parecidas suficientes para dizer por quanto costuma fechar."


def salvar(conn, cid, valores, padrao=False):
    """valores = {chave: número ou None}. Com padrao, viram o ponto de partida das outras licitações (menos horas e teto)."""
    limpos = {k: v for k, v in valores.items() if v is not None and v >= 0 and k in {x[0] for x in CAMPOS} | {"teto"}}
    conn.execute("""INSERT INTO vencer_dados (compra_id, premissas) VALUES (%s, %s::jsonb)
                    ON CONFLICT (compra_id) DO UPDATE SET premissas = excluded.premissas""", (cid, json.dumps(limpos)))
    if padrao:   # horas, plantão e gastos extras mudam de licitação para licitação
        db.set_cfg(conn, "premissas_preco", {k: limpos[k] for k in ("servidor", "valor_hora", "imposto", "margem") if k in limpos})


def perguntei(conn, cid, sim=True):
    conn.execute("""INSERT INTO vencer_dados (compra_id, perguntado_em) VALUES (%s, %s)
                    ON CONFLICT (compra_id) DO UPDATE SET perguntado_em = excluded.perguntado_em""", (cid, db.agora().date() if sim else None))
