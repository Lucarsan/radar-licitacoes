"""Proposta pronta para enviar: montada conforme o edital, conferida item por item e só liberada depois de aprovada.

- `ler` tira do edital como a proposta é entregue (portal, e-mail), a validade, as declarações e os modelos em anexo.
  Roda junto da leitura das exigências e fica em exigencias_lidas.dados["proposta"].
- `montar` junta tudo para a tela: preços, o que conferir, arquivos e o que ainda impede.
- `aprovar` guarda a marca do que foi conferido. Preço, prazo, arquivo do edital ou declaração mudou: a aprovação cai.
- Nada sai sem aprovação. Só o e-mail sai daqui; portal nenhum tem entrada para sistema de fornecedor.
"""
import hashlib
import io
import json
import math
import os
import re
from collections import Counter

from . import db, documentos
from .fmt import brl
from .normaliza import norm
from .rotulos import frase

MIGRACOES = [
    """CREATE TABLE IF NOT EXISTS propostas (
         compra_id text PRIMARY KEY REFERENCES compras(id) ON DELETE CASCADE, itens jsonb NOT NULL DEFAULT '[]',
         conferidos jsonb NOT NULL DEFAULT '[]', email_para text, hab_ok boolean NOT NULL DEFAULT false,
         aprovada_em timestamp, aprovada_marca text, enviada_em timestamp, enviada_como text, comprovante text,
         total_enviado numeric, atualizado timestamptz NOT NULL DEFAULT now())""",
    # arquivo que você assinou (gov.br) e pôs no lugar do gerado; vale só para a versão que foi aprovada
    """CREATE TABLE IF NOT EXISTS proposta_assinados (
         compra_id text NOT NULL REFERENCES compras(id) ON DELETE CASCADE, chave text NOT NULL, marca text NOT NULL,
         dados bytea NOT NULL, criado timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (compra_id, chave))""",
]


def preparar(conn):
    for m in MIGRACOES:
        conn.execute(m)
    conn.commit()


# ------------------------------------------------------------------ o que o edital diz da proposta
# (chave, frase curta, como o edital escreve, por que dá para declarar)
DECLARACOES = [
    ("fatos", "Nada impede a habilitação da empresa", r"(INEXIST\w+|NAO (HA|EXISTE\w*))[^.;]{0,40}FATOS? |FATOS? (SUPERVENIENTES? )?IMPEDITIV",
     "Você avisa o órgão se isso mudar."),
    ("habilitacao", "A empresa cumpre todos os requisitos de habilitação", r"(CUMPR\w+|ATEND\w+|PREENCH\w+)[^.;]{0,30}REQUISITOS[^.;]{0,50}HABILITACAO|ENCONTRA-SE HABILITADA",
     "Vale para todos os documentos que o edital pede."),
    ("me_epp", "A empresa é ME e pode usar as vantagens da lei", r"LEI COMPLEMENTAR N?[^A-Z]{0,8}123|MICRO ?EMPRESA",
     "A LCC é ME. Confira se o faturamento e a participação em outras empresas seguem dentro da lei."),
    ("ciente", "Conhece e aceita as condições do edital", r"(CIENTE|CONCORDA|CONHEC|ACEITA)[^;]{0,90}(CONDICOES|EDITAL|AVISO|REGRAS)",
     "Leia o edital antes de marcar."),
    ("transacoes", "Responde pelo que for feito no sistema com a sua senha", r"RESPONSABILIDADE PELAS TRANSACOES|RESPONSA[^.;]{0,30}TRANSACOES", ""),
    ("pcd", "Cumpre a reserva de vagas para pessoa com deficiência", r"RESERVA DE CARGOS|PESSOAS? COM DEFICIENCIA[^.;]{0,60}REABILITAD",
     "A cota só obriga empresa com 100 empregados ou mais."),
    ("menor", "Não emprega menor fora do que a lei permite", r"MENOR(ES)? DE (18|DEZOITO|16|DEZESSEIS)|INCISO XXXIII|XXXIII,? DO ART", ""),
    ("custos", "O preço cobre todos os custos trabalhistas", r"INTEGRALIDADE DOS CUSTOS", ""),
    ("escravo", "Não usa trabalho degradante ou forçado", r"DEGRADANTE|TRABALHO FORCADO|CADEIA PRODUTIVA|ANALOG\w+ A[S]? DE ESCRAVO", ""),
    ("vedacoes", "Não está impedida nem proibida de contratar com o governo",
     r"(DES)?IMPEDID\w+ (DE|PARA) (LICITAR|CONTRATAR|PARTICIPAR)|INIDONEA|NAO (INCORRE|INCIDE|SE ENQUADRA)[^;]{0,70}VEDAC|SANCAO[^.;]{0,40}IMPE",
     "Vale também para vínculo ou parentesco com quem decide no órgão."),
    ("independente", "O preço não foi combinado com concorrente", r"DE (MANEIRA|FORMA) INDEPENDENTE|NAO FOI DISCUTIDA|PROPOSTA INDEPENDENTE", ""),
]
_DECL = [(k, re.compile(r)) for k, _, r, _ in DECLARACOES]
DECL_NOME = {k: (n, a) for k, n, _, a in DECLARACOES}
# o que a IN SEGES 67/2021 (art. 8º) manda declarar em toda dispensa eletrônica
PADRAO = ["fatos", "me_epp", "ciente", "transacoes", "pcd", "menor"]
TEXTO_PADRAO = {
    "fatos": "inexistem fatos impeditivos para sua habilitação no certame, ciente da obrigatoriedade de declarar ocorrências posteriores",
    "habilitacao": "cumpre plenamente os requisitos de habilitação exigidos no edital",
    "me_epp": "cumpre os requisitos do art. 3º da Lei Complementar nº 123/2006 e está apta a usufruir do tratamento favorecido nela estabelecido",
    "ciente": "está ciente e concorda com as condições contidas no edital e em seus anexos",
    "transacoes": "assume a responsabilidade pelas transações efetuadas em seu nome no sistema, como firmes e verdadeiras",
    "pcd": "cumpre as exigências de reserva de cargos para pessoa com deficiência e para reabilitado da Previdência Social (art. 93 da Lei nº 8.213/1991)",
    "menor": "não emprega menor de 18 anos em trabalho noturno, perigoso ou insalubre e não emprega menor de 16 anos, salvo na condição de aprendiz, "
             "a partir de 14 anos (art. 7º, XXXIII, da Constituição Federal)",
    "custos": "sua proposta compreende a integralidade dos custos para atendimento dos direitos trabalhistas assegurados na Constituição Federal, "
              "nas leis, nas normas infralegais, nas convenções coletivas e nos termos de ajustamento de conduta vigentes na data de entrega da proposta",
    "escravo": "não possui em sua cadeia produtiva empregados executando trabalho degradante ou forçado",
    "vedacoes": "não está impedida de licitar ou contratar com a Administração Pública nem incorre nas vedações do art. 14 da Lei nº 14.133/2021",
    "independente": "sua proposta foi elaborada de maneira independente, sem acordo com outro participante",
}
_ABRE = re.compile(r"DECLAR[^;]{0,220}:$")
_NAO_DECL = re.compile(r"DECLARACAO (OU DOCUMENTACAO )?FALSA|FALSIDADE|INIDONEIDADE PARA|DECLARAD[AO] (O )?VENCEDOR|CONTRATAD[AO] DEVERA|DURANTE A EXECUCAO|OBRIGACOES D[AO] CONTRATAD"
                      r"|FINANCIADOS POR AGENCIA|NAO TERAO DIREITO|SERA(O)? APLICAD")
_ENVIAR = re.compile(r"\b(ENCAMINH|ENVIA|ENVIO|ENTREG|REMET|APRESENTA|PROTOCOL|RECEBI)")
_POR_EMAIL = re.compile(r"E-?MAIL|CORREIO ELETRONICO|ENDERECO ELETRONICO|@")
_NAO_CANAL = re.compile(r"ESCLARECIMENTO|IMPUGNA|\bDUVIDAS?\b|ULTIMO LANCE|ADEQUAD|READEQUAD|AJUSTAD|CONVOCA|NOTA FISCAL|RECURSO|VENCEDOR|ASSINATURA D[OE] CONTRATO|FONE|TELEFONE")
_SO_SISTEMA = re.compile(r"PROPOSTA[^;]{0,200}EXCLUSIVAMENTE[^;]{0,60}(SISTEMA|PLATAFORMA|PORTAL)|EXCLUSIVAMENTE[^;]{0,60}(SISTEMA|PLATAFORMA|PORTAL)[^;]{0,60}PROPOSTA")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_VALIDADE = [re.compile(r"VALIDADE[^;]{0,110}?PROPOSTA[^;]{0,90}?\b(\d{2,3}) ?(?:\([A-Z ]+\) ?)?DIAS"),
             re.compile(r"PROPOSTA[^;]{0,60}VALIDADE[^;]{0,60}?\b(\d{2,3}) ?(?:\([A-Z ]+\) ?)?DIAS"),
             re.compile(r"PROPOSTA[^;]{0,40}PRAZO (MINIMO )?DE (\d{2,3}) ?(?:\([A-Z ]+\) ?)?DIAS")]
_SEM_VOLTA = re.compile(r"(ENVIAD|APRESENTAD|CADASTRAD)A A PROPOSTA[^;]{0,90}NAO[^;]{0,25}(RETIRA|SUBSTITU|MODIFICA|DESIST)")
_DOCS_JUNTO = re.compile(r"(DOCUMENT\w+|HABILITACAO)[^;]{0,120}(JUNT[OA]|JUNTAMENTE|CONCOMITANTEMENTE|ANEXAD\w+)[^;]{0,50}PROPOSTA"
                         r"|PROPOSTA[^;]{0,140}(ACOMPANHAD\w+|JUNTAMENTE|CONCOMITANTEMENTE|E DEMAIS)[^;]{0,60}(DOCUMENT\w+ (DE|PARA) HABILITACAO|HABILITACAO)")
_DOCS_DEPOIS = re.compile(r"DOCUMENT[^;]{0,120}(SOLICITAD|EXIGID|ENVIAD)[^;]{0,90}(MAIS BEM CLASSIFICAD|PRIMEIRO (LUGAR|COLOCAD)|VENCEDOR)")
_BANCO = re.compile(r"DADOS BANCARIOS|CONTA CORRENTE|AGENCIA[^.;]{0,30}CONTA|BANCO D[AO] LICITANTE")


def ler(cls, docs=()):
    """cls = cláusulas de exigencias.analisar; docs = [(arquivo, [texto de cada página])], para achar os modelos."""
    r, abre, decl = {}, None, {}
    for i, c in enumerate(cls):
        n = c["n"]
        if len(n) > 1500:
            continue
        # declaração: a frase diz "declara", ou está na lista que se abre com "declarações:"
        if _ABRE.search(n.strip()):
            abre = i
        perto = abre is not None and 0 < i - abre <= 14 and c["d"] == cls[abre]["d"]
        if (perto or "DECLAR" in n) and not _NAO_DECL.search(n):
            for k, regra in _DECL:
                if k not in decl and regra.search(n) and not (k == "me_epp" and not re.search(r"DECLAR|CUMPRE|ENQUADR|USUFRUIR", n)):
                    decl[k] = dict(texto=_limpo(c["t"]), pagina=c["p"])
        if "PROPOSTA" in n:
            for regra in _VALIDADE:
                m = regra.search(n)
                # o edital às vezes fala em dois prazos: o maior atende aos dois
                if m and 10 <= int(m.groups()[-1]) <= 365 and int(m.groups()[-1]) > r.get("validade", {}).get("dias", 0):
                    r["validade"] = dict(dias=int(m.groups()[-1]), pagina=c["p"])
            if _SEM_VOLTA.search(n):
                r.setdefault("sem_volta", dict(pagina=c["p"]))
            if _SO_SISTEMA.search(n) and not _NAO_CANAL.search(n):
                r.setdefault("so_portal", dict(pagina=c["p"]))
            if _ENVIAR.search(n) and _POR_EMAIL.search(n) and not _NAO_CANAL.search(n):
                # o endereço às vezes cai na frase seguinte
                m = next((m for x in cls[i:i + 2] for m in [_EMAIL.search(x["t"])] if m), None)
                if m:
                    r.setdefault("email", dict(endereco=m.group(0).strip(".-_").lower(), pagina=c["p"]))
        if _DOCS_JUNTO.search(n) and not re.search(r"NAO (SERA|SERAO|HAVERA|PRECISA)", n):
            r.setdefault("docs_junto", dict(pagina=c["p"]))
        if _DOCS_DEPOIS.search(n):
            r.setdefault("docs_depois", dict(pagina=c["p"]))
        if _BANCO.search(n) and "PROPOSTA" in norm(c.get("ti") or "") + n:
            r.setdefault("banco", dict(pagina=c["p"]))
    if "so_portal" in r:
        r.pop("email", None)
    r["declaracoes"] = [dict(chave=k, **decl[k]) for k, *_ in DECLARACOES if k in decl]
    r["modelos"] = modelos(docs)
    if any(_BANCO.search(norm(m["texto"])) for m in r["modelos"] if m["tipo"] == "proposta"):
        r.setdefault("banco", dict(pagina=next(m["pagina"] for m in r["modelos"] if m["tipo"] == "proposta")))
    return r


def _limpo(t):
    t = re.sub(r"^\W*(\d{1,3}(\.\d{1,3})*|[a-zA-Z]|[IVXivx]{1,5})\s?[.)\-–]+\s*(\d+\.)*\s*", "", t).strip()
    return t[:600]


_ANEXO = re.compile(r"^\W*ANEXO\s+([IVXLC]{1,6}|\d{1,2}|[A-Z])\b(.*)$")
_BRANCO = re.compile(r"_{3,}|\.{4,}|…{2,}|(?:\.\s){5,}|\bX{4,}\b")
_NAO_MODELO = re.compile(r"MINUTA|CONTRATO|TERMO DE REFERENCIA|ESTUDO TECNICO|\bATA\b|PROCURACAO|CREDENCIAMENTO|PROJETO BASICO|MAPA DE RISCO|ORDEM DE")


def modelos(docs):
    """[{anexo, titulo, tipo, pagina, doc, texto}] dos modelos em branco que o edital manda preencher."""
    out = []
    for nome, pags in docs:
        linhas = [(i, x.strip()) for i, p in enumerate(pags, 1) for x in p.splitlines()]
        vezes = Counter(re.sub(r"\d+", "#", x) for _, x in linhas if x)
        fora = {k for k, v in vezes.items() if v >= max(4, 0.4 * len(pags))} if len(pags) > 3 else set()   # cabeçalho e rodapé
        linhas = [(i, x) for i, x in linhas if re.sub(r"\d+", "#", x) not in fora]
        marcos = [(j, _ANEXO.match(norm(x))) for j, (_, x) in enumerate(linhas) if len(x) < 140]
        marcos = [(j, m) for j, m in marcos if m]
        for q, (j, m) in enumerate(marcos):
            fim = marcos[q + 1][0] if q + 1 < len(marcos) else len(linhas)
            bloco = [x for i, x in linhas[j:fim] if i <= linhas[j][0] + 3]
            cheias = [x for x in bloco if x]
            cab = norm(" ".join(cheias[:7]))
            titulo = next((x for x in cheias[:7] if re.search(r"DECLARACAO|MODELO|PROPOSTA", norm(x)) and not re.fullmatch(r"\W*MODELO\W*", norm(x))), "")
            if not titulo or _NAO_MODELO.search(norm(titulo)) or not re.search(r"MODELO|DECLARACAO|CARTA|PROPOSTA", cab) or len(cheias) < 6:
                continue
            texto = "\n".join(bloco[1:]).strip()
            if not _BRANCO.search(texto) and "[" not in texto:
                continue
            tipo = "proposta" if "PROPOSTA" in norm(titulo) and "DECLARACAO" not in norm(titulo) else "declaracao"
            k = cheias.index(titulo)
            if titulo.isupper() and k + 1 < len(cheias) and cheias[k + 1].isupper() and re.search(r"( [A-Z]{1,3}|,|INCISO|ECONOMICA)$", norm(titulo)):
                titulo += " " + cheias[k + 1]   # título em duas linhas
            titulo = re.sub(r"^\W*anexo\s+\w+\W*", "", titulo, flags=re.I).strip() or titulo
            out.append(dict(anexo=f"Anexo {m.group(1)}", titulo=titulo[:120], tipo=tipo, pagina=linhas[j][0], doc=nome, texto=texto[:7000]))
    return out[:12]


# ------------------------------------------------------------------ preencher o modelo do órgão
def _dados(emp):
    end = ", ".join(x for x in (emp.get("endereco"), emp.get("cidade_uf"), f"CEP {emp['cep']}" if emp.get("cep") else "") if x)
    return dict(rs=(emp.get("razao_social"), "razão social"), cnpj=(emp.get("cnpj"), "CNPJ"), end=(end, "endereço"),
                rep=(emp.get("representante"), "representante"), cpf=(emp.get("cpf_representante"), "CPF"), rg=(None, "RG"),
                fone=(emp.get("telefone"), "telefone"), mail=(emp.get("email"), "e-mail"), nac=(None, "nacionalidade"), casa=(None, "endereço do representante"), civil=(None, "estado civil"),
                cargo=(emp.get("cargo"), "cargo"))


# a dica entre parênteses logo depois do espaço vale mais que o texto de antes
_DEPOIS = [("rs", r"(NOME|RAZAO SOCIAL|DENOMINACAO)[^)]{0,12}(EMPRESA|LICITANTE|PROPONENTE)?\)?$|RAZAO SOCIAL|NOME DA (EMPRESA|LICITANTE)"),
           ("rep", r"NOME DO REPRESENTANTE|REPRESENTANTE LEGAL"), ("end", r"\bRUA\b|ENDERECO"), ("nac", r"NACIONALIDADE"), ("civil", r"ESTADO CIVIL"), ("cargo", r"CARGO")]
_ANTES = [("cnpj", r"CNPJ[^,;]{0,30}$"), ("cpf", r"\bCPF[^,;]{0,25}$"), ("rg", r"(\bRG\b|IDENTIDADE)[^,;]{0,30}$"), ("mail", r"E-?MAIL[^,;]{0,6}$"),
          ("fone", r"(TELEFONE|FONE)[^,;]{0,8}$"), ("rep", r"(REPRESENTANTE LEGAL|REPRESENTADA POR|SR\.? ?\(?A?\)?\.?)[^,;]{0,18}$"),
          ("end", r"(SEDE|ENDERECO|ESTABELECIDA|DOMICILI|RESIDENTE)[^,;]{0,30}$"), ("rs", r"(EMPRESA|LICITANTE|PROPONENTE|RAZAO SOCIAL)[^,;]{0,8}$")]
_LUGAR_DATA = re.compile(r"[_\- \t]{4,}(?:/ *[_.]+)?, *[_.]{2,} *de *[_.]{3,} *de *(?:20)?[_.\d]{2,}", re.I)
_NOME_DENTRO = re.compile(r"\((nome|raz[ãa]o social) (da )?(empresa|licitante)?[ .…_]*\)", re.I)


def preencher(texto, emp):
    """[(trecho, 'texto' | 'posto' | 'falta')]: o texto do modelo com os espaços da empresa preenchidos; o que não sei fica marcado."""
    d, out = _dados(emp), []
    texto = _LUGAR_DATA.sub(lambda m: "\n" + documentos.lugar_data(emp), texto)
    # "(Nome da Empresa.......)" sem espaço antes também é para preencher
    texto = _NOME_DENTRO.sub(lambda m: m.group(0) if _BRANCO.search(texto[max(0, m.start() - 12):m.start()]) else "____ (nome da empresa)", texto)
    pos = 0
    for m in _BRANCO.finditer(texto):
        if m.start() < pos:
            continue
        linha = texto[texto.rfind("\n", 0, m.start()) + 1:(texto.find("\n", m.end()) + 1 or len(texto) + 1) - 1]
        if not re.sub(r"[_.\-\s…]", "", linha) and len(linha.strip()) >= 12:   # linha da assinatura
            continue
        out.append((texto[pos:m.start()], "texto"))
        dica = re.match(r"\s*\(([^)]{3,60})\)", texto[m.end():])
        antes = norm(re.sub(r"\s+", " ", "".join(t for t, _ in out)[-70:])).strip()
        k = next((k for k, r in _DEPOIS if dica and re.search(r, norm(dica.group(1)))), None) or next((k for k, r in _ANTES if re.search(r, antes)), None)
        if k == "end" and re.search(r"(RESIDENTE|DOMICILIAD[OA])[^,;]{0,40}$", antes):   # casa do sócio, não a sede
            k = "casa"
        valor, nome = d.get(k, (None, norm(dica.group(1)).lower() if dica else "este campo"))
        if k == "end" and valor and re.search(r"\bRUA$", antes):   # o modelo já escreveu "Rua"
            valor = re.sub(r"^rua\s+", "", valor, flags=re.I)
        if valor and re.search(r"\w$", out[-1][0]):
            valor = " " + valor
        out.append((valor, "posto") if valor else (f"[preencher {nome}]", "falta"))
        pos = m.end() + (dica.end() if dica and (k or not valor) else 0)
    out.append((texto[pos:], "texto"))
    return [x for x in out if x[0]]


def _titulo(t):
    return re.sub(r"\b(cf|me|epp|lgpd|x{0,3}(ix|iv|v?i{2,3}|vi)|x{2,3})\b", lambda m: m[0].upper(), frase(t), flags=re.I)


def _condicoes(modelo):
    """As declarações numeradas do modelo de proposta do órgão, para irem na nossa com as mesmas palavras."""
    from . import exigencias
    m = re.search(r"declar(a|amos|o)\b[^\n]{0,60}(que)?\s*:", modelo, re.I)
    if not m:
        return []
    fim = re.search(r"\n\W*(local e data|carimbo|assinatura|obs\.?)\b|\n\s*_{8,}", modelo[m.end():], re.I)
    corpo = modelo[m.end():m.end() + fim.start()] if fim else modelo[m.end():]
    frases = [_limpo(t) for _, t, _ in exigencias.clausulas([corpo])]
    return [re.sub(r"^\d+\s+", "", f) for f in frases if len(f) > 25 and not _BRANCO.search(f) and not re.search(r"BANCO|VALIDADE DA PROPOSTA:", norm(f))]


# ------------------------------------------------------------------ preços
def centavos(v, pra_cima=False):
    return (math.ceil if pra_cima else math.floor)(round(float(v) * 100, 4)) / 100


def sugerir(itens, inicial, minimo):
    """Divide o total entre os itens na proporção do valor estimado. itens = [(numero, descricao, qtd, un, unit, total)]."""
    peso = [float(i[5] or 0) or float(i[2] or 0) * float(i[4] or 0) for i in itens]
    soma = sum(peso)
    out = []
    for i, p in zip(itens, peso):
        q, parte = float(i[2] or 0) or 1, (p / soma if soma else 1 / len(itens))
        out.append(dict(n=i[0], ini=centavos(inicial * parte / q) if inicial else None,
                        min=centavos(minimo * parte / q, True) if minimo else None))
    return out


def totais(itens, precos):
    q = {i[0]: float(i[2] or 0) or 1 for i in itens}
    soma = lambda k: round(sum(round((p.get(k) or 0) * q.get(p["n"], 0), 2) for p in precos), 2)  # noqa: E731
    return soma("ini"), soma("min")


def erros_preco(precos, total, minimo, teto):
    e = []
    if not total:
        return ["Preencha o preço"]
    if teto and total > teto + 0.005:
        e.append(f"O total de {brl(total)} passa do teto de {brl(teto)}: a proposta seria desclassificada")
    if any(p.get("min") and p.get("ini") and p["min"] > p["ini"] for p in precos):
        e.append("O valor mínimo está maior que o preço inicial")
    return e


# ------------------------------------------------------------------ a conferência
def conferencias(d, juntar, hab_ok, ex=None):
    """[{k, titulo, texto, pagina, trava}] do que você marca antes de aprovar. trava = não dá para aprovar assim."""
    out = []

    def por(k, titulo, texto="", pagina=None, trava=None):
        out.append(dict(k=k, titulo=titulo, texto=texto, pagina=pagina, trava=trava))

    falta = None if hab_ok or not juntar else "Falta " + ", ".join(juntar) + "."
    por("precos", "Os preços acima estão certos", "O preço que você enviar vale como compromisso." + (
        f" Depois de enviada, a proposta não pode ser trocada (pág. {d['sem_volta']['pagina']})." if d.get("sem_volta") else ""))
    fora = sum(1 for i in (ex or {}).get("exigencias", []) if i["situacao"] == "falta")
    por("entrega", "A LCC consegue entregar tudo o que o edital pede", f"O radar marcou {fora} {'exigência' if fora == 1 else 'exigências'} como \"não temos\"." if fora else
        ("" if ex and ex.get("lida") else "O radar ainda não leu este edital: leia antes de marcar."))
    texto = "O radar não achou a lista de documentos: confira no edital." if juntar is None and not hab_ok else ""
    por("documentos", "Os documentos estão prontos", texto, trava=falta)
    lista = d.get("declaracoes") or [dict(chave=k, texto=TEXTO_PADRAO[k], pagina=None) for k in PADRAO]
    for x in lista:
        nome, ajuda = DECL_NOME[x["chave"]]
        por("d:" + x["chave"], nome, ajuda, x.get("pagina"), falta if x["chave"] in ("fatos", "habilitacao") else None)
    return out


def marca(precos, conf, d, encerramento, arquivos, para, canal):
    """Muda quando muda qualquer coisa que você conferiu."""
    base = [precos, [(x["k"], x["titulo"], x["pagina"]) for x in conf], [(x["chave"], x["texto"]) for x in d.get("declaracoes", [])],
            (d.get("validade") or {}).get("dias"), str(encerramento), arquivos, para, canal]
    return hashlib.sha1(json.dumps(base, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def canal(d, ex=None):
    if d.get("email"):
        return "email"
    if any(m["momento"] == "sessao" and m["nivel"] == "obriga" for m in (ex or {}).get("presenca", {}).get("momentos", [])):
        return "presencial"
    return "portal"


# ------------------------------------------------------------------ arquivos
def arquivos(c, itens, precos, d, cfg, canal_, conferidos=None):
    """[{chave, nome, docx, faltas}] na ordem em que vão."""
    emp, out = cfg.get("empresa") or {}, []
    por_n = {p["n"]: p for p in precos if p.get("ini")}
    part = [dict(numero=i[0], descricao=i[1], qtd=i[2] or 1, un=i[3], preco_inicial=por_n[i[0]]["ini"], preco_final=None, marca=None, modelo=None)
            for i in itens if i[0] in por_n]
    mods = d.get("modelos") or []
    cond = next((_condicoes(m["texto"]) for m in mods if m["tipo"] == "proposta"), [])
    dias = (d.get("validade") or {}).get("dias")

    def por(chave, nome, docx):
        out.append(dict(chave=chave, nome=nome, docx=docx, faltas=documentos.faltas(docx)))

    por("proposta", "Proposta", documentos.proposta(c, part, dict(cfg, validade_proposta_dias=dias or cfg.get("validade_proposta_dias")),
                                                     servico=True, condicoes=cond, pede_banco=bool(d.get("banco"))))
    if canal_ != "portal":   # no portal elas são marcadas na tela
        lista = d.get("declaracoes") or [dict(chave=k, texto=TEXTO_PADRAO[k]) for k in PADRAO]
        por("declaracoes", "Declarações", documentos.declarar(c, cfg, [TEXTO_PADRAO[x["chave"]] for x in lista]))
    for i, m in enumerate(mods):
        if m["tipo"] == "declaracao":
            por(f"modelo{i}", f"{m['anexo']} {_titulo(m['titulo'])}", documentos.modelo(c, m["titulo"], preencher(m["texto"], emp)))
    return out


# ------------------------------------------------------------------ banco e tela
_COLS = ["itens", "conferidos", "email_para", "hab_ok", "aprovada_em", "aprovada_marca", "enviada_em", "enviada_como", "comprovante", "total_enviado"]


def guardada(conn, cid):
    r = conn.execute(f"SELECT {', '.join(_COLS)} FROM propostas WHERE compra_id=%s", (cid,)).fetchone()
    return dict(zip(_COLS, r)) if r else dict.fromkeys(_COLS)


def montar(conn, c, cfg, itens, ven, hab, ex=None):
    """Tudo da página da proposta. ven = vencer.montar; hab = habilitacao.situacao; ex = exigencias.resumo."""
    r = conn.execute("SELECT dados->'proposta', arquivos FROM exigencias_lidas WHERE compra_id=%s", (c["id"],)).fetchone()
    d, assinatura = ((r[0] or {}), r[1]) if r else ({}, "")
    g = guardada(conn, c["id"])
    nao_cabe = ven["minimo"] and ven["teto"] and ven["minimo"] > ven["teto"]
    precos = g["itens"] or sugerir(itens, ven["inicial"], None if nao_cabe else ven["minimo"])
    total, minimo = totais(itens, precos)
    can = canal(d, ex)
    para = (g["email_para"] or (d.get("email") or {}).get("endereco") or "") if can == "email" else ""
    conf = conferencias(d, hab.get("juntar"), bool(g["hab_ok"]), ex)
    m = marca(precos, conf, d, c.get("encerramento"), assinatura, para, can)
    ate = c["encerramento"].date() if c.get("encerramento") else db.agora().date()
    docs = [dict(nome=n, validade=v, arquivo=a, vencido=bool(v and v < ate)) for n, v, a in conn.execute(
        "SELECT nome, validade, arquivo IS NOT NULL FROM documentos WHERE obs IS NULL OR obs NOT ILIKE 'falta%%' ORDER BY ordem, id").fetchall()]
    aprovada = bool(g["aprovada_em"]) and g["aprovada_marca"] == m
    marcados = set(g["conferidos"] or [])
    avisos = []
    if ven["minimo"] and total and total < ven["minimo"]:
        avisos.append(f"O preço inicial está abaixo do seu mínimo de {brl(ven['minimo'], 0)}")
    elif ven["minimo"] and minimo and minimo < ven["minimo"] - 1:
        avisos.append(f"O valor mínimo está abaixo do que paga a sua conta ({brl(ven['minimo'], 0)})")
    aberta = bool(not c.get("parada") and c.get("encerramento") and c["encerramento"] > db.agora())
    com_lances = any(p["titulo"] == "Dar lances" for p in ven["passos"])
    return dict(lido=bool(d), d=d, precos={p["n"]: p for p in precos}, lista_precos=precos, total=total, minimo=minimo, teto=ven["teto"], canal=can, para=para,
                conf=conf, marcados=marcados, marca=m, docs=docs, edital=marca([], conf, d, c.get("encerramento"), assinatura, "", can), aprovada=aprovada, caiu=bool(g["aprovada_em"]) and not aprovada and not g["enviada_em"], g=g,
                erros=erros_preco(precos, total, minimo, ven["teto"]), avisos=avisos, aberta=aberta, parada=c.get("parada"), com_lances=com_lances,
                automatico=bool(ven["d"].get("robo")), validade=(d.get("validade") or {}).get("dias") or cfg.get("validade_proposta_dias") or 60,
                salva=bool(g["itens"]))


def salvar(conn, cid, precos, conferidos, para, hab_ok):
    conn.execute("""INSERT INTO propostas (compra_id, itens, conferidos, email_para, hab_ok) VALUES (%s, %s::jsonb, %s::jsonb, %s, %s)
                    ON CONFLICT (compra_id) DO UPDATE SET itens=excluded.itens, conferidos=excluded.conferidos, email_para=excluded.email_para,
                      hab_ok=excluded.hab_ok, aprovada_em=NULL, aprovada_marca=NULL, atualizado=now()""",
                 (cid, json.dumps(precos), json.dumps(sorted(conferidos)), para or None, hab_ok))


def impede(p):
    """O que ainda não deixa aprovar, em frases."""
    out = list(p["erros"])
    if not p["aberta"]:
        out.append(f"O órgão marcou a licitação como {p['parada']}" if p.get("parada") else "O prazo de envio acabou")
    if not p["lido"]:
        out.append("O radar ainda não leu as regras da proposta neste edital")
    out += sorted({x["trava"].rstrip(".") for x in p["conf"] if x["trava"]})
    n = sum(1 for x in p["conf"] if x["k"] not in p["marcados"])
    if n:
        out.append(f"Falta conferir {n} {'ponto' if n == 1 else 'pontos'}")
    if p["canal"] == "email" and not _EMAIL.fullmatch(p["para"] or ""):
        out.append("Falta o e-mail do órgão")
    if p["canal"] == "email" and p["d"].get("docs_junto") and not any(x["arquivo"] and not x["vencido"] for x in p["docs"]):
        out.append("Os documentos vão junto com a proposta e o cofre está sem arquivos")
    return out


def aprovar(conn, cid, p):
    conn.execute("UPDATE propostas SET aprovada_em=%s, aprovada_marca=%s WHERE compra_id=%s AND enviada_em IS NULL", (db.agora(), p["marca"], cid))


def assinados(conn, cid, marca_):
    return {k: bytes(b) for k, b in conn.execute(
        "SELECT chave, dados FROM proposta_assinados WHERE compra_id=%s AND marca=%s", (cid, marca_)).fetchall()}


# ------------------------------------------------------------------ envio por e-mail
def email_ligado():
    return bool(os.environ.get("EMAIL_USUARIO") and os.environ.get("EMAIL_SENHA"))


def mensagem(c, p, emp, anexos, de):
    """EmailMessage com a proposta. anexos = [(nome, bytes)] em PDF."""
    from email.message import EmailMessage
    from email.utils import make_msgid
    ref = documentos._ref(c).replace(" · ", ", ")
    e = EmailMessage()
    e["From"], e["To"], e["Subject"] = de, p["para"], re.sub(r"\s+", " ", f"Proposta de preços: {ref}, {emp.get('razao_social') or ''}").strip(", ")
    e["Cc"] = emp.get("email") or de
    e["Message-ID"] = make_msgid(domain=de.split("@")[-1])
    quem = "\n".join(x for x in (emp.get("representante"), emp.get("razao_social"), f"CNPJ {emp['cnpj']}" if emp.get("cnpj") else None, emp.get("telefone")) if x)
    e.set_content(f"Olá,\n\nSegue a proposta da {emp.get('razao_social') or 'nossa empresa'} para a {ref}, no valor total de {brl(p['total'])}.\n\n"
                  f"Anexos:\n" + "\n".join(f"- {n}" for n, _ in anexos) + "\n\nPor favor, confirmem o recebimento.\n\nAtenciosamente,\n" + quem)
    for nome, dados in anexos:
        e.add_attachment(dados, maintype="application", subtype="pdf" if nome.lower().endswith(".pdf") else "octet-stream", filename=nome)
    return e


def despachar(msg):
    import smtplib
    with smtplib.SMTP_SSL(os.environ.get("EMAIL_SERVIDOR", "smtp.gmail.com"), 465, timeout=60) as s:
        s.login(os.environ["EMAIL_USUARIO"], os.environ["EMAIL_SENHA"])
        recusados = s.send_message(msg)
    if recusados:
        raise RuntimeError("o servidor recusou " + ", ".join(recusados))


def reservar(conn, cid, marca_, como, total, comprovante=None):
    """Marca como enviada uma vez só. Dois cliques não mandam duas propostas. Devolve se conseguiu."""
    return bool(conn.execute("""UPDATE propostas SET enviada_em=%s, enviada_como=%s, total_enviado=%s, comprovante=%s
                                WHERE compra_id=%s AND enviada_em IS NULL AND aprovada_marca=%s RETURNING compra_id""",
                             (db.agora(), como, total, comprovante, cid, marca_)).fetchone())


def soltar(conn, cid):
    conn.execute("UPDATE propostas SET enviada_em=NULL, enviada_como=NULL, total_enviado=NULL, comprovante=NULL WHERE compra_id=%s", (cid,))


# ------------------------------------------------------------------ Word em PDF
def pdf(docx):
    """O Word que o próprio radar gerou, em PDF (o servidor não tem LibreOffice). Só parágrafos e tabelas simples."""
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH as A
    from docx.table import Table
    from fpdf import FPDF
    from fpdf.fonts import FontFace
    lim = str.maketrans({"–": "-", "—": "-", "“": '"', "”": '"', "‘": "'", "’": "'", "…": "...", "•": "-", "\u00a0": " ", "\u2011": "-"})
    lat = lambda s: s.translate(lim).encode("latin-1", "replace").decode("latin-1")  # noqa: E731
    d, f = Document(io.BytesIO(docx)), FPDF(format="A4")
    f.set_margins(20, 20, 20)
    f.set_auto_page_break(True, 20)
    f.add_page()
    alin = {A.CENTER: "C", A.RIGHT: "R", A.JUSTIFY: "J"}
    for b in d.iter_inner_content():
        if isinstance(b, Table):
            larg = [c.width or 1 for c in b.rows[0].cells]
            f.set_font("Helvetica", size=8.5)
            with f.table(col_widths=larg, line_height=4.4, padding=1.2, headings_style=FontFace(emphasis="BOLD")) as t:
                for r in b.rows:
                    linha, vistas = t.row(), set()
                    for x in r.cells:
                        if x._tc in vistas:
                            continue
                        vistas.add(x._tc)
                        dire = x.paragraphs[0].alignment == A.RIGHT
                        linha.cell(lat(x.text), align="R" if dire else "L", colspan=sum(1 for y in r.cells if y._tc is x._tc))
            f.ln(3)
            continue
        if not b.text.strip():
            f.ln(3)
            continue
        tam = next((r.font.size.pt for r in b.runs if r.font.size), 10.5)
        partes = "".join(("**" + lat(r.text).replace("**", "") + "**") if r.bold and r.text.strip() else lat(r.text).replace("**", "") for r in b.runs)
        f.set_font("Helvetica", size=tam)
        so = set(b.text.strip()) <= {"_"}   # linha da assinatura: sem negrito nem sublinhado
        f.multi_cell(0, tam * 0.48, lat(b.text) if so or "__" in partes else partes, align=alin.get(b.alignment, "L"), markdown=not so and "__" not in partes,
                     new_x="LMARGIN", new_y="NEXT")
        f.ln((b.paragraph_format.space_after.pt if b.paragraph_format.space_after is not None else 4) * 0.35)
    return bytes(f.output())
