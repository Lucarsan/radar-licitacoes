"""Quanto entra por mês se a gente ganhar, no valor máximo do órgão.

Ordem de confiança:
1. os itens dizem: linha cobrada por mês (unidade "mês", ou a quantidade é o número de meses do contrato). Implantação,
   treinamento e o que mais vier fora da mensalidade ficam à parte;
2. o valor do PNCP é o de um mês só (valor_edital_tipo = 'meses'): ele já é a mensalidade;
3. total dividido pela vigência lida no edital, sempre dito como média;
Sem prazo lido, ou quando é serviço pago por entrega, não inventa mensalidade: diz o motivo.
"""
import re

from . import vencer
from .fmt import brl
from .normaliza import norm

SIMBOLICO = 100   # R$ 3 ou R$ 5,52 no PNCP é percentual ou taxa, não o valor do contrato
_UN_MES = re.compile(r"\bMES(ES)?\b|\bMENSA(L|IS)\b")
_RECORRE = re.compile(r"LICENC|LOCACAO|CESSAO|HOSPEDAGEM|SUPORTE|MANUTENCAO|ASSINATURA|MENSA(L|IS)\b|SAAS|SOFTWARE COMO SERVICO|DIREITO DE USO|CONTINUAD")
_SO_UMA_VEZ = re.compile(r"\b(IMPLANTACAO|INSTALACAO|MIGRACAO|TREINAMENTO|CONFIGURACAO|CAPACITACAO|CONVERSAO)\b")
_SE_PEDIREM = re.compile(r"BANCO DE HORAS|\bHORAS? (TECNIC|DE )|SOB DEMANDA|\bEVENTUA(L|IS)\b|ORDEM DE SERVICO")
_ENTREGA = re.compile(r"RECADASTRAMENTO|AEROLEVANTAMENTO|LEVANTAMENTO|DIGITALIZACAO|PERPETU|PARCELA UNICA|PAGAMENTO UNICO")
_PRAZO = re.compile(r"\b(\d{1,2}) ?(?:\([A-Z ]+\) ?)?MESES\b")
_ANOS = {12, 24, 36, 48, 60}


def _meses_do_item(qtd, un, desc, meses):
    """Em quantos meses este item é pago; None = não é mensalidade."""
    if not qtd or qtd != int(qtd):
        return None
    q = int(qtd)
    if re.search(r"\bHORAS?\b", un):
        return None
    por_mes = bool(_UN_MES.search(un))
    if meses and q >= meses and q % meses == 0 and (q == meses > 1 or por_mes or "POSTO" in un):
        return meses   # 384 postos em 48 meses = 8 postos por mês
    if por_mes and q <= 60:
        return q
    if q in _ANOS and _RECORRE.search(desc) and not _SO_UMA_VEZ.match(desc):
        return q
    return None


def calcular(valor, itens=(), meses=None, objeto="", tipo=None, meses_edital=None, totais=(), todo_mes=False):
    """valor = o do PNCP; itens = [(descrição, quantidade, unidade, valor unitário, valor total)]; meses = vigência lida no edital.
    Devolve dict(valor: por mês ou None, nota: a linha pequena da coluna, explica: a frase inteira, parte: o que fica fora da mensalidade,
    extras: uma linha para cada valor de fora, dizendo o que é e quando se recebe)."""
    valor, obj = float(valor or 0), norm(objeto or "")
    m = _PRAZO.search(obj)
    meses = meses or (int(m.group(1)) if m and int(m.group(1)) > 1 else None)

    def sem(nota, explica):
        return dict(valor=None, nota=nota, explica=explica, parte=0)

    if not valor:
        return sem("órgão não divulgou", "O órgão não divulgou o valor.")
    if valor < SIMBOLICO:
        return sem("valor simbólico", "O valor publicado é simbólico: costuma ser disputa por percentual ou taxa.")
    if tipo == "meses" and meses_edital:
        return dict(valor=valor, nota=f"em {meses_edital} meses", explica=f"O valor publicado no PNCP já é o de um mês. O contrato é de {meses_edital} meses.", parte=0)

    por_mes, fora = 0.0, dict(implantacao=0.0, pedido=0.0, outro=0.0)
    prazos = set()
    for desc, qtd, un, vu, vt in itens:
        qtd, vu, vt = float(qtd or 0), float(vu or 0), float(vt or 0)
        vt = vt or qtd * vu
        if not vt:
            continue
        n = _meses_do_item(qtd, norm(un or ""), norm(desc or ""), meses)
        if n:
            por_mes += vt / n
            prazos.add(n)
        else:
            d = norm(desc or "")
            k = "pedido" if re.search(r"\bHORAS?\b", norm(un or "")) or _SE_PEDIREM.search(d) else "implantacao" if _SO_UMA_VEZ.search(d) else "outro"
            fora[k] += vt
    parte = sum(fora.values())
    if por_mes:
        if prazos == {1}:
            prazo = f"em {meses} meses" if meses else "prazo não lido"
        else:
            prazo = f"em {max(prazos)} meses"
        r = dict(valor=por_mes, nota=prazo, explica=f"Mensalidade somada dos itens do órgão, {prazo}.", parte=parte)
        if parte:
            r["extras"] = []
            for k, linha, frase in (
                    ("implantacao", "+ {} uma vez, pela implantação", "{} pela implantação (instalar, migrar os dados, treinar): recebe uma vez só, depois de entregar."),
                    ("pedido", "+ até {}, só se pedirem horas ou serviços", "Até {} em horas ou serviços avulsos: só recebe o que o órgão pedir, e pode não pedir nada."),
                    ("outro", "+ {} em itens que não são mensais", "{} em outros itens que não são mensais: veja no edital quando cada um é pago.")):
                if fora[k]:
                    r["extras"].append(linha.format(brl(fora[k], 0)))
                    r["explica"] += " " + frase.format(brl(fora[k], 0))
    elif todo_mes and meses and meses > 1:
        r = dict(valor=valor / meses, nota=f"em {meses} meses", parte=0, explica=f"O edital manda pagar todo mês: é o total dividido pelos {meses} meses do contrato.")
    elif _ENTREGA.search(obj) and not _RECORRE.search(obj):
        return sem("pago por entrega", "É serviço pago conforme a entrega, não por mês.")
    elif not meses or meses < 2:
        return sem("prazo não lido", "O radar ainda não achou no edital por quantos meses é o contrato, então não divide o valor.")
    else:
        r = dict(valor=valor / meses, nota=f"média de {meses} meses", parte=0,
                 explica=f"Média: o total dividido pelos {meses} meses do contrato. O órgão não separa mensalidade e implantação, e pode pagar de outro jeito.")
    outros = vencer.outros_totais({"totais": list(totais or [])}, valor)
    if len(outros) == 1 and not r["parte"]:   # vários totais soltos são de lotes ou de anexos; um só é um segundo teto
        menor = r["valor"] * outros[0]["valor"] / valor
        r["nota"] = f"ou {brl(menor, 0)}: dois tetos"
        r["explica"] += f" O edital também traz {brl(outros[0]['valor'])} como total (página {outros[0]['pagina']}): por ele, seriam {brl(menor)} por mês."
    return r


def marcar(conn, lista):
    """Põe o["mensal"] em cada licitação da lista."""
    ids = [o["id"] for o in lista]
    itens = {}
    for cid, *i in conn.execute("""SELECT compra_id, descricao, quantidade, unidade, valor_unit_est, valor_total FROM compra_itens
                                   WHERE compra_id = ANY(%s) ORDER BY compra_id, numero""", (ids,)).fetchall():
        itens.setdefault(cid, []).append(i)
    lidas = {r[0]: r[1:] for r in conn.execute("""SELECT compra_id, (dados->'disputa'->'vigencia'->>'meses')::int, dados->'disputa'->'totais',
                                                         dados->'pagamento'->'mensal' = 'true'::jsonb
                                                  FROM exigencias_lidas WHERE compra_id = ANY(%s)""", (ids,)).fetchall()}
    for o in lista:
        meses, totais, todo_mes = lidas.get(o["id"], (None, None, False))
        publicado = o.get("valor_pncp", o.get("valor"))
        # a página da licitação recebe o valor cru; sem ele, vale a soma dos itens, como na lista
        publicado = publicado or sum(float(i[4] or 0) or float(i[1] or 0) * float(i[3] or 0) for i in itens.get(o["id"], []))
        o["mensal"] = calcular(publicado, itens.get(o["id"], []), meses, o.get("objeto"), o.get("valor_edital_tipo"),
                               o.get("valor_edital_meses"), totais, todo_mes)
