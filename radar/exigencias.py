"""Leitura do edital inteiro: presença física, pagamento e cada exigência do órgão, com a página de onde saiu.

O habilitacao.py diz quais documentos a empresa precisa juntar. Este módulo responde o resto do que decide a disputa:
- precisa ir até o local? em que momento (disputa, demonstração, implantação, treinamento, alguém fixo)? é antes de receber?
- em quanto tempo o órgão paga?
- o edital se contradiz?
- cada exigência: já temos, é serviço nosso, falta, ou precisa conferir; e como entregar.

Lê todas as páginas de todos os arquivos: a regra que derruba a proposta costuma estar no fim (no estudo técnico
preliminar, por exemplo). Fica gravado em exigencias_lidas. O que "já temos" é decidido na hora de mostrar, pelo
catálogo de requisitos (sis_requisitos.feito, que vem do manifesto do sistema): fez o requisito, a licitação muda sozinha.

    python -m radar.exigencias --segundos 180    # lê as abertas que faltam (o coletor chama)
    python -m radar.exigencias --arquivo edital.pdf   # lê um PDF e mostra, sem banco
"""
import argparse
import hashlib
import io
import json
import math
import re
import shutil
import subprocess
import tempfile
import time
import zipfile
from collections import Counter, defaultdict

from . import avisos, db, habilitacao, papelada, poc, proposta, vencer
from . import julgamento as J
from .normaliza import norm

VERSAO = 10   # suba quando a regra mudar: o robô relê as abertas

MIGRACOES = [
    """CREATE TABLE IF NOT EXISTS exigencias_lidas (
         compra_id text PRIMARY KEY REFERENCES compras(id) ON DELETE CASCADE, versao int NOT NULL,
         dados jsonb NOT NULL, arquivos text NOT NULL DEFAULT '', fonte text, lido_em timestamptz NOT NULL DEFAULT now())""",
]


def preparar(conn):
    for m in MIGRACOES:
        conn.execute(m)
    conn.commit()


# ------------------------------------------------------------------ do arquivo às cláusulas
MAX_PAGINAS = 600
OCR_PAGINAS = 60


def paginas_pdf(pdf):
    """Texto de cada página. pdftotext quando existe (mais rápido e lê melhor tabela); senão, pypdf."""
    if shutil.which("pdftotext"):
        with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
            f.write(pdf)
            f.flush()
            try:
                r = subprocess.run(["pdftotext", "-l", str(MAX_PAGINAS), f.name, "-"], capture_output=True, timeout=120)
                if r.returncode == 0:
                    return r.stdout.decode("utf-8", "replace").replace("\0", " ").split("\f")[:-1]
            except subprocess.TimeoutExpired:
                pass
    from pypdf import PdfReader
    try:
        return [(p.extract_text() or "").replace("\0", " ") for p in PdfReader(io.BytesIO(pdf)).pages[:MAX_PAGINAS]]
    except Exception:  # noqa: BLE001 — PDF quebrado: fica como sem texto
        return []


def paginas_docx(dados):
    from docx import Document
    try:
        d = Document(io.BytesIO(dados))
        linhas = [p.text for p in d.paragraphs] + [c.text for t in d.tables for r in t.rows for c in r.cells]
        return ["\n".join(linhas)]
    except Exception:  # noqa: BLE001
        return []


def documentos(dados, titulo):
    """[(nome, páginas)] de um arquivo publicado: PDF, DOCX ou ZIP com vários dentro."""
    if dados.startswith(b"%PDF"):
        pags = paginas_pdf(dados)
        if J._escaneado("".join(pags)) and J.ocr_disponivel():
            pags = J._ocr(dados, OCR_PAGINAS).split("\f")
        return [(titulo, pags)]
    if not dados.startswith(b"PK"):
        return []
    try:
        z = zipfile.ZipFile(io.BytesIO(dados))
    except zipfile.BadZipFile:
        return []
    nomes = z.namelist()
    if "word/document.xml" in nomes:
        return [(titulo, paginas_docx(dados))]
    out = []
    for n in sorted(n for n in nomes if n.lower().endswith((".pdf", ".docx")) and "__MACOSX" not in n)[:15]:
        if z.getinfo(n).file_size <= J.MAX_PDF and not habilitacao._NAO_LER.search(norm(n.rsplit("/", 1)[-1])):
            out += documentos(z.read(n), n.rsplit("/", 1)[-1])
    return out


_ENUM = re.compile(r"^\W{0,2}(?:\d{1,3}(?:[.,]\s?\d{1,3})*|[IVXLC]{1,7}|[a-zA-Z])\s?[.)\-–]\s*(?=\S|$)|^[•●▪\-–]\s*|^\d+(?:\.\d+)+\s+")
_FIM = re.compile(r"[.;:?]\s*(?:e|ou)?\s*$")
_CORTE = re.compile(r"(?<=[a-zà-ú0-9)%A-ZÀ-Ú]{3}[.;])\s+(?=[A-ZÀ-Ú“\"(0-9])")
_ABREV = re.compile(r"\b(art|arts|inc|n|nº|n°|sr|sra|dr|dra|av|fls?|cf|ex|obs|ltda|vol|pág|pag)\.$", re.I)
_RODAPE = re.compile(r"^\W*(P[áa]g(ina|\.)?\s*\d+|\d+\s*(/|de)\s*\d+|\d{1,4})\W*$", re.I)


def _repetidas(paginas):
    """Cabeçalho e rodapé: linhas que aparecem em pelo menos 40% das páginas (sem contar os números)."""
    if len(paginas) < 4:
        return set()
    vezes = Counter(k for p in paginas for k in {_sem_num(x) for x in p.splitlines()} if k)
    return {k for k, n in vezes.items() if n >= max(3, 0.4 * len(paginas))}


def _sem_num(x):
    return re.sub(r"[\W\d_]+", " ", x).strip().lower()


def clausulas(paginas):
    """[(página, texto, título da parte)] do documento, cada frase ou item numerado em separado, no texto original."""
    fora, out, titulo = _repetidas(paginas), [], ""
    buf, pag_buf = "", 1

    def fechar():
        nonlocal buf, titulo
        t = re.sub(r"\s+", " ", buf).strip()
        buf = ""
        if len(t) < 4:
            return
        letras = [c for c in t if c.isalpha()]
        if letras and len(t) < 160 and sum(c.isupper() for c in letras) > 0.8 * len(letras):
            titulo = t
        out.append((pag_buf, t, titulo))

    for i, p in enumerate(paginas, 1):
        for linha in p.splitlines():
            x = linha.strip()
            if not x or _RODAPE.match(x) and not _ENUM.match(x):
                continue
            if _sem_num(x) in fora or (len(x) <= 3 and not _ENUM.match(x)):
                continue
            # item novo, ou a frase anterior acabou
            m = _ENUM.match(x)
            if m and buf and not _FIM.search(buf) and x[m.end():][:1].islower() and x[:1].isdigit():
                x = x[m.end():]   # o número da coluna ao lado caiu no meio da frase
            maiuscula = x.isupper() and len(x) > 6
            if re.fullmatch(r"\d+(\.\d+)+[.;]?", x) and re.search(r"\b(e|ou|item|itens|subitem|subitens|cláusula|cláusulas)$|,$", buf.strip()):
                buf += " " + x   # "nos itens 1.3 e / 1.4.": é continuação, e não item novo
                continue
            if buf and (_ENUM.match(x) or (_FIM.search(buf) and not _ABREV.search(buf.strip()))
                        or maiuscula != (buf.strip().isupper() and len(buf.strip()) > 6)):
                fechar()
            for parte in _CORTE.split(x):
                if buf and _FIM.search(buf) and not _ABREV.search(buf.strip()) and parte is not x:
                    fechar()
                if not buf:
                    pag_buf = i
                buf += (" " if buf else "") + parte
            if len(buf) > 1500:
                fechar()
    if buf:
        fechar()
    return out


def _curto(t, n=330):
    t = _ENUM.sub("", t).strip()
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0] + "…"


# ------------------------------------------------------------------ presença física
MOMENTOS = [("sessao", "Disputa com lances no local"), ("visita", "Visita técnica antes da proposta"),
            ("poc", "Demonstração do sistema"), ("implantacao", "Implantação"), ("treinamento", "Treinamento"),
            ("fixo", "Alguém nosso no local toda semana"), ("geral", "Todo o serviço no local"),
            ("escritorio", "Escritório na região"), ("suporte", "Suporte"), ("reuniao", "Reunião no local"),
            ("preposto", "Representante no local do serviço")]
MOMENTO_NOME = dict(MOMENTOS)
_FRASE = dict(sessao="disputa", visita="visita técnica", poc="demonstração", implantacao="implantação", treinamento="treinamento",
              fixo="alguém fixo no local", geral="todo o serviço", escritorio="escritório na região", suporte="suporte",
              reuniao="reuniões", preposto="representante no local")

_LOCAL = re.compile(r"\bPRESENCIA(L|IS|LMENTE)\b|\bIN[- ]?LOCO\b|\bON[- ]?SITE\b|TECNICOS? RESIDENTES?|VEZES POR SEMANA"
                    r"|(EXECUTAD|REALIZAD|PRESTAD|MINISTRAD)[AO]S?[^.;]{0,60} (NAS (DEPENDENCIAS|INSTALACOES)|NA SEDE) D[AO]")
_REMOTO = re.compile(r"\bREMOT[AO]S?\b|\bREMOTAMENTE\b|VIDEOCONFERENCIA|\bON-?LINE\b|A DISTANCIA|\bVIRTUA(L|IS)\b")
_PROIBE_REMOTO = re.compile(r"VEDAD[AO][^.;]{0,60}(REMOT|A DISTANCIA)|(NAO SER[AO]O?|NAO SERA) (ACEIT|ADMITID|PERMITID)[^.;]{0,50}REMOT"
                            r"|EXCLUSIVAMENTE (DE FORMA )?PRESENCIA|OBRIGATORIAMENTE (DE FORMA )?PRESENCIA")
_ALTERNATIVA = re.compile(
    r"REMOT\w+,? ?(E/OU|OU|/|E|QUANTO) (DE FORMA |DE MANEIRA )?PRESENCIA|PRESENCIA\w+,? ?(E/OU|OU|/|E|QUANTO)( AINDA,?)? ?(DE FORMA |DE MANEIRA |DO MODO )?(REMOT|ON-?LINE|VIRTUA|A DISTANCIA)"
    r"|(ON-?LINE|VIRTUA\w+|DIGITAIS) (OU|E|E/OU) (DE FORMA )?PRESENCIA|HIBRID|OU,? (AINDA,? )?(DE FORMA )?REMOT|OU (DE FORMA )?(ON-?LINE|PRESENCIAL)")
_SE_PRECISAR = re.compile(r"\b(QUANDO|SE|CASO|SEMPRE QUE|CONFORME)( FOR| A| HOUVER| FOREM)* ?(NECESSARI|SOLICITAD|NECESSIDADE|REQUISITAD|DEMANDAD|REQUERID|DEMANDAREM|PRESENCIA)"
                          r"|PREFERENCIALMENTE|EVENTUA(L|IS)|QUE SE FIZER|\b(QUANDO|CASO|SE)\b[^.;]{0,60}PRESENCIA|A CRITERIO D|DE ACORDO COM A NECESSIDADE|PODERA(O)? SER")
_AGENDA = re.compile(r"PRESENCIAIS SERAO (PREVIAMENTE )?AGENDAD")
_ENXUGA = re.compile(r"(REDU[ZC]|EVITA|MINIMIZ|DIMINU|DESNECESS|SEM A? ?NECESSIDADE|SUBSTITUI)[^.;]{0,90}(PRESENCIA|DESLOCAMENTO)")
# o que o SISTEMA faz (agendar atendimento presencial, conduzir pregão presencial) não é presença nossa
_FUNCAO = re.compile(r"^\W*[\d.,) ]*(O SISTEMA |A FERRAMENTA |O MODULO |A SOLUCAO |A PLATAFORMA )?(DEVE(RA)? )?(PERMIT|POSSU|POSSIBILIT|GERENCIA|CADASTR"
                     r"|REGISTR|EMITI|GERAR|CONTROLA|DISPOR|REALIZAR (DE )?PREG|EXIBI|INFORMAR|CONTER|TER ROTINA|CONSULTA|OFERECER|APRESENTAR (O|A) )")
_NOSSO = re.compile(r"CONTRATAD|TREINAMENT|CAPACITAC|SUPORTE TECNICO|LICITANTE|FORNECEDOR|IMPLANTAC|PROVA DE CONCEITO")
_NAO_E_PRESENCA = re.compile(
    r"DILIGENCIA[^.;]{0,120}(SEDE|ENDERECO|INSTALACOES) (CADASTRAL )?D[AO] (EMPRESA|LICITANTE)|DOCUMENTO[^.;]{0,60}PRESENCIAL|PROVA PRESENCIAL"
    r"|(ENSINO|AULAS?|ALUNOS?|CURSOS?|DISCIPLINAS?|CONSULTAS?|PACIENTES?|CIDAD(AO|AOS)|MUNICIPES?|CONTRIBUINTES?|USUARIOS? EXTERNOS?)[^.;]{0,50}PRESENCIA"
    r"|PRESENCIA\w+[^.;]{0,40}(DOS ALUNOS|DO CIDADAO|DO PACIENTE|DOS VEREADORES|AOS CIDADAOS|AO CIDADAO)|PREG(AO|OES),? (NA FORMA )?PRESENCIA(L|IS)?,? (E|OU|/) ELETRONIC"
    r"|DEDICACAO EXCLUSIVA|(DECORRE|JUSTIFICA-SE)( TAMBEM)? (D|PEL)A NECESSIDADE D|DECORRE DA NECESSIDADE|ON.?SITE[^.;]{0,90}FABRICANTE|TABELA PADRONIZADA|FORMACAO D[OE] PRECO|FORMADOS CASO A CASO")

_SESSAO = re.compile(r"SESSAO PUBLICA,? PRESENCIAL|LANCES VERBAIS|(DISPENSA|PREGAO|CONCORRENCIA|LICITACAO|SESSAO|CERTAME)[^.;]{0,60}(NA |DE |SOB A )?FORMA PRESENCIAL"
                     r"|^\W*(PREGAO|DISPENSA) PRESENCIAL (N|ELE)")
_VISITOU = re.compile(r"DECLARACAO[^.;]{0,60}QUE VISITOU")
_VISITA = re.compile(r"VISITAS? TECNICAS?|QUE VISITOU O LOCAL|VISTORIA (TECNICA|PREVIA|DO LOCAL|DAS INSTALACOES|OBRIGATORIA)|(REALIZAR|REALIZACAO D[AE]|EXIGENCIA DE|EXIGIDA|EXIGIDO A) VISTORIA")
_VISITA_NAO = re.compile(r"NAO (SERA|HAVERA|HA|E|SE)[^.;]{0,60}(VISIT|VISTORIA|AVALIACAO PREVIA)|FACULTA|PODERA(O)? (SER )?(REALIZA|AGENDA)|OPCAO PELA NAO|INTERESSAD[AO]S? PODERA|CASO (O|A|OS|AS) (LICITANTE|INTERESSAD)[^.;]{0,30}OPT|NAO REALIZACAO|SUBSTITUI")
_POC = re.compile(r"PROVA ?DE CONCEITO|\bPOC\b|AVALIACAO DE CONFORMIDADE|\bA DEMONSTRACAO (PODERA|DEVERA|SERA)|DEMONSTRACAO FOR PRESENCIAL|DEMONSTRACAO (TECNICA|PRATICA|D[EOA]S? (SISTEMA|SOFTWARE|SOLUCAO|FUNCIONALIDADE))|SESSAO DE DEMONSTRACAO|TESTE DE CONFORMIDADE")
_POC_NAO = poc.NAO
_FIXO = re.compile(r"(\d{1,2}|UMA|DUAS|TRES|QUATRO|CINCO)\)? ?(\([A-Z]+\) ?)?(VEZES|DIAS) (POR|NA) SEMANA|TECNICOS? RESIDENTES?"
                   r"|(PROFISSIONA|FUNCIONARI|TECNICO|COLABORADOR|EQUIPE|POSTO)[^.;]{0,120}(A DISPOSICAO|ALOCAD|PERMANENTE|EM TEMPO INTEGRAL|DIARIAMENTE|40 ?(\([A-Z ]+\) ?)?HORAS SEMANAIS)")
_ESCRITORIO = re.compile(r"(MANTER|POSSUIR|POSSUAM?|DISPOR DE|INSTALAR|ABRIR)[^.;]{0,50}(ESCRITORIO|FILIAL|REPRESENTACAO|BASE OPERACIONAL|SEDE|UNIDADE DE ATENDIMENTO)[^.;]{0,90}(MUNICIPIO|CIDADE|REGIAO|KM|QUILOMETR|LOCAL)")
_PREPOSTO = re.compile(r"PREPOSTO[^.;]{0,60}NO LOCAL D[AOE]")
_ASSUNTO = [("poc", _POC), ("treinamento", re.compile(r"TREINAMENT|CAPACITAC|CAPACITAR|OFICINA")),
            ("fixo", _FIXO), ("reuniao", re.compile(r"REUNI(AO|OES)")),
            ("implantacao", re.compile(r"IMPLANTAC|INSTALACAO D|MIGRACAO|LEVANTAMENTO|PARAMETRIZAC|OPERACAO ASSISTIDA")),
            ("suporte", re.compile(r"SUPORTE|ATENDIMENTO|CHAMAD|ASSISTENCIA TECNICA|MANUTENCAO|CANAIS"))]
_TODO_SERVICO = re.compile(r"(TODOS OS SERVICOS|OS SERVICOS|EXECUCAO D[OA]S? (OBJETO|SERVICO)|SERVICOS (DESCRITOS|OBJETO|PRESENCIAIS)|LOCAL (DA|DE) (EXECUCAO|PRESTACAO))")
_HORAS = re.compile(r"(?:ATE|DE|EM|MAXIMO DE) (\d{1,3}) ?(?:\([A-Z ]+\) ?)?(HORAS?|DIAS?)( UTEIS)?")
_FORCA = {"obriga": 4, "depende": 3, "nao_diz": 2, "facultativa": 1, "remoto": 0, "nao": 0}


_WEB = re.compile(r"EXCLUSIVAMENTE,? POR MEIO D[OE] (UM )?SISTEMA (ELETRONICO|DE DISPENSA)|(DISPENSA|PREGAO|SESSAO)[^.;]{0,50}(FORMA |PUBLICA )?ELETRONIC[AO]|PORTAL DE COMPRAS DO GOVERNO FEDERAL")
_TR = re.compile(r"MODELO DE EXECUCAO|REQUISITOS DA CONTRATACAO|EXECUCAO D[OA] (OBJETO|SERVICO)|OBRIGACOES D[AO] CONTRATAD|DESCRICAO DA SOLUCAO")


def _presenca(cls):
    """Cada trecho do edital que fala de estar no local: [{momento, nivel, texto, pagina, doc}]."""
    out = []

    def por(momento, nivel, c):
        out.append(dict(momento=momento, nivel=nivel, trecho=_curto(c["t"], 420), pagina=c["p"], doc=c["d"]))

    for i, c in enumerate(cls):
        n = c["n"]
        ant = cls[i - 1]["n"][-160:] if i and cls[i - 1]["d"] == c["d"] else ""
        funcao = _FUNCAO.search(n) and not _NOSSO.search(n)
        if not funcao and _SESSAO.search(n) and not re.search(r"ELETRONICA?,? PRESENCIA|NAO (SERA|HAVERA)|JUSTIFIC|\bATA\b|CIRCUNSTANCIAD|LEIL(AO|OEIRO)|INTERATIVIDADE", n):
            por("sessao", "obriga", c)
            continue
        if not funcao and _VISITA.search(n):
            nivel = "nao" if re.search(r"(NAO (SERA|HAVERA|HA)|AUSENCIA DE|SEM EXIGENCIA)[^.;]{0,60}(VISIT|VISTORIA|AVALIACAO)", n) and "FACULT" not in n else \
                "facultativa" if _VISITA_NAO.search(n) else \
                "depende" if _SE_PRECISAR.search(n) else \
                "obriga" if _VISITOU.search(n) or re.search(r"OBRIGAT|DEVERA(O)? (REALIZAR|EFETUAR|FAZER|APRESENTAR)|SERA EXIGID|HAVERA EXIGENCIA", n) else None
            if nivel:
                por("visita", nivel, c)
            continue
        if _ESCRITORIO.search(n) and not funcao and not re.search(r"SITUAD|INSCRIT|SUA SEDE|SEDE LOCAL", n):
            por("escritorio", "depende" if _SE_PRECISAR.search(n) else "obriga", c)
            continue
        if _PREPOSTO.search(n):
            por("preposto", "depende", c)
            continue
        if _ENXUGA.search(n) or _NAO_E_PRESENCA.search(n) or funcao:
            if _ENXUGA.search(n) and _REMOTO.search(n) and not funcao:
                por("geral", "remoto", c)
            continue
        local, remoto = _LOCAL.search(n), _REMOTO.search(n)
        if not local and not (remoto and _NOSSO.search(n)):
            continue
        assunto = next((k for k, r in _ASSUNTO if r.search(n)), None)
        if _PROIBE_REMOTO.search(n) and assunto not in ("poc", "treinamento"):
            assunto = "geral"
        elif not assunto:
            assunto = "geral" if _TODO_SERVICO.search(n) else next((k for k, r in _ASSUNTO if r.search(ant)), None)
        if assunto == "poc" and not _POC.search(n) and "CONTRATADA" in n:
            assunto = "implantacao"   # herdou o assunto da frase de cima, mas fala de quem já foi contratado
        if not assunto:
            continue
        if not local:
            por(assunto, "remoto", c)
        elif _PROIBE_REMOTO.search(n):
            por(assunto, "obriga", c)
        elif _AGENDA.search(n) or _ALTERNATIVA.search(n) or _SE_PRECISAR.search(n) or remoto:
            por(assunto, "depende", c)
        else:
            por(assunto, "obriga", c)
    # demonstração exigida sem dizer onde é: vale perguntar antes
    if not any(o["momento"] == "poc" and o["nivel"] in ("obriga", "depende", "remoto") for o in out):
        c = next((c for c in cls if _POC.search(c["n"]) and not re.search(r"EVENTUAL|JUSTIFICATIVA|SOMENTE SE", c["n"]) and re.search(r"DEVERA|SERA (REALIZAD|EXIGID|CONVOCAD|SOLICITAD|SUBMETID)|CONVOCAD", c["n"])
                  and not _POC_NAO.search(c["n"])), None)
        if c and not any(_POC_NAO.search(x["n"]) for x in cls):
            por("poc", "nao_diz", c)
    return out


def _vezes(txt):
    m = re.search(r"(\d{1,2}) ?(?:\([A-Z]+\) ?)?(VEZES|DIAS) (?:POR|NA) SEMANA", norm(txt))
    return f"{int(m.group(1))} {'vezes' if m.group(2) == 'VEZES' else 'dias'} por semana" if m else ""


def _resumir_presenca(achados):
    por_momento = {}
    for a in achados:
        por_momento.setdefault(a["momento"], []).append(a)
    momentos = []
    for k, nome in MOMENTOS:
        lista = sorted(por_momento.get(k, []), key=lambda a: -_FORCA[a["nivel"]])
        if lista and lista[0]["nivel"] not in ("remoto", "nao"):
            a = lista[0]
            detalhe = _vezes(a["trecho"]) if k == "fixo" else ""
            if k == "suporte":
                h = next((m for x in lista for m in [_HORAS.search(norm(x["trecho"]))] if m and "PRESENCIA" in norm(x["trecho"])), None)
                detalhe = f"em até {int(h.group(1))} {h.group(2).lower()}{' úteis' if h.group(3) else ''}" if h else ""
            momentos.append(dict(a, nome=nome, detalhe=detalhe))
    obriga = [m for m in momentos if m["nivel"] == "obriga"]
    talvez = [m for m in momentos if m["nivel"] in ("depende", "nao_diz") and m["momento"] != "preposto"]
    remoto = [a for a in achados if a["nivel"] == "remoto"]

    def nomes(ms):
        ns = [_FRASE[m["momento"]] + (f" ({m['detalhe']})" if m["detalhe"] else "") for m in ms]
        return ", ".join(ns[:-1]) + " e " + ns[-1] if len(ns) > 1 else ns[0]

    if obriga:
        resposta, frase = "sim", f"Sim, antes de receber: {nomes(obriga)}"
    elif talvez:
        so_poc = all(m["nivel"] == "nao_diz" for m in talvez)
        resposta = "depende"
        frase = "O edital pede demonstração do sistema e não diz se é no local: perguntar" if so_poc else \
            f"Pode ser chamado: {nomes(talvez)}"
    elif remoto:
        resposta, frase = "nao", "Não: o edital aceita o serviço à distância"
    else:
        resposta, frase = "nao_achei", "Não achei exigência de presença no texto"
    return dict(resposta=resposta, frase=frase, momentos=momentos)


_SEM_PREPOSTO = re.compile(r"\bNAO (NECESSIT|PRECIS|SERA|E |HAVERA|HA )|DISPENSAD|DISPENSA-SE")


def _preposto_la(p):
    """O edital pede representante no local (e não diz que dispensa)."""
    return any(m["momento"] == "preposto" and not _SEM_PREPOSTO.search(norm(m["trecho"])) for m in p.get("momentos", []))


# o que o objeto compra diz se dá para fazer daqui, mesmo quando o edital não fala em presença
_NO_LOCAL = re.compile(r"\bAERONAVES?\b|AEROLEVANTAMENTO|TOPOGRAF|ROBOTICA EDUCACIONAL|RECADASTRAMENTO IMOBILIARIO|PESQUISA DE CAMPO|DADOS EM CAMPO"
                       r"|CONFERENCIA TECNICA EM CAMPO|EXECUCAO DAS OBRAS|DOCUMENTOS[/ A-Z]{0,12} FISICOS|MANUTENCAO[^;]{0,120}\bPECAS\b"
                       r"|MOBILIARIO URBANO")
_EQUIPAMENTO = re.compile(r"\bEQUIPAMENTOS?\b|RELOGIOS?\b|REGISTRADORES ELETRONICOS|\bHARDWARES?\b|\bTOTENS\b|\bSWITCHES\b|INFRAESTRUTURA DE REDE"
                          r"|RECONHECIMENTO FACIAL|CONTROLE DE ACESSO|\bMAQUINAS\b")
_PELA_INTERNET = re.compile(r"SOFTWARE|\bSISTEMAS? (DE|WEB|INFORMAT|INTEGRAD)|\bSAAS\b|PLATAFORMA|HOSPEDAGEM|NUVEM|LICENCA|INFORMACOES CADASTRAIS|\bAPI\b|ON-?LINE|PROTECAO AO CREDITO")


def _pelo_objeto(p, objeto):
    """Edital calado não é "tudo remoto": olha o que está sendo comprado."""
    o = norm(objeto or "")
    o = re.sub(r"SISTEMA DE REGISTRO DE( PRECOS?)?", " ", o)
    if not o or p["resposta"] == "sim":
        return p
    if _NO_LOCAL.search(o):
        return dict(p, resposta="sim", curto="o serviço é no local", frase="Sim: pelo objeto, o serviço é feito no local")
    if p["resposta"] == "nao" and _EQUIPAMENTO.search(o):
        return dict(p, resposta="depende", curto="tem equipamento", frase="Talvez: tem equipamento, e o edital não diz se precisamos ir instalar")
    if p["resposta"] == "nao" and "nada no edital" in p["frase"]:
        if _PELA_INTERNET.search(o):
            return dict(p, frase="Não: o edital não pede presença e o serviço é entregue pela internet")
        return dict(p, resposta="nao_achei", curto="o edital não diz", frase="O edital não diz se dá para fazer à distância: perguntar ao órgão")
    return p


def acertar_presenca(p, modalidade="", objeto=""):
    """O que foi lido, sem contradizer o resto: licitação presencial sempre exige ir, e "não" não vale quando o edital pede
    representante no local ou quando o próprio objeto é serviço no local."""
    p = _pelo_objeto(p, objeto)
    if "PRESENCIAL" in norm(modalidade or "") and not any(m["momento"] == "sessao" and m["nivel"] == "obriga" for m in p["momentos"]):
        resto = p["frase"].split("receber: ", 1)[1] if p["resposta"] == "sim" else ""
        return dict(p, resposta="sim", frase="Sim, antes de receber: a disputa é no local" + (f". Também {resto}" if resto else ""))
    if p["resposta"] == "nao" and _preposto_la(p):
        return dict(p, resposta="depende", frase="Pode ser chamado: representante no local")
    return p


PRESENCIAL = dict(nao="Não", depende="Talvez", sim="Sim", sem="Sem resposta", ler="Ainda não lido")
_MAIS_PESA = ("geral", "fixo", "escritorio", "sessao", "visita", "poc", "implantacao", "treinamento", "suporte", "reuniao", "preposto")


def presencial(p, lida, modalidade="", objeto=""):
    """Coluna Presencial da lista: (grau, resposta, detalhe curto, frase inteira). Só diz "Não" quando o edital foi lido e dá para
    fazer tudo remoto; p None = o robô ainda não leu."""
    no_local = "PRESENCIAL" in norm(modalidade or "")
    if (not p or not lida) and not no_local:
        g, curto, frase = ("sem", "abrir o edital", "Os arquivos são imagem e não deu para ler") if p else ("ler", "", "O robô ainda vai ler este edital")
        return g, PRESENCIAL[g], curto, frase
    p = acertar_presenca(p or dict(resposta="nao_achei", frase="", momentos=[]), modalidade, objeto)
    g = {"nao_achei": "sem"}.get(p["resposta"], p["resposta"])
    if g == "nao":
        curto = "tudo remoto"
    elif g == "sem":
        curto = p.get("curto") or "só tem o aviso"
    elif p.get("curto") and not no_local:
        curto = p["curto"]
    else:
        niveis = ("obriga",) if g == "sim" else ("depende", "nao_diz")
        ks = {m["momento"] for m in p["momentos"] if m["nivel"] in niveis and (m["momento"] != "preposto" or _preposto_la(p))}
        ks |= {"sessao"} if no_local else set()
        if len(ks) > 1:
            ks.discard("preposto")
        nomes = [_FRASE[k] for k in _MAIS_PESA if k in ks]
        curto = " e ".join(nomes) if len(nomes) < 3 else f"{nomes[0]}, {nomes[1]} e mais {len(nomes) - 2}"
    return g, PRESENCIAL[g], curto, p["frase"]


# ------------------------------------------------------------------ pagamento
_EXTENSO = dict(TRES=3, CINCO=5, SETE=7, OITO=8, DEZ=10, QUINZE=15, VINTE=20, TRINTA=30, QUARENTA=40, SESSENTA=60)
_PAGA = re.compile(r"\b(PAGAMENTOS?|PAG[AO]S?)\b(?:[^;]|; DA SEGUINTE){0,330}?\b(\d{1,3}|" + "|".join(_EXTENSO) + r")[Oº]? ?(?:\([^)]{0,30}\) ?)?DIAS?( UTEIS| UTIL| CORRIDOS)?( DO MES)?")
_PAGA_NAO = re.compile(r"MULTA|GARANTIA|APOLICE|REPOSICAO|PROVISORI|DEFESA|ATRASO|RESCI|EXTINCAO|DEVOLV|SUSPEN|IMPUGNA|GUIA|EMPREGAD|SALARI|TRIBUTO|LANCAMENTO|ACEITE|CONTRIBUINT|EFETIVO PAGAMENTO|QUITACAO DAS OBRIGACOES|PROPOSTA|VALIDADE|VENCIMENTO D[AE] (GUIA|FATURA)|JUROS")


_DIAS = r"(\d{1,3}|" + "|".join(_EXTENSO) + r") ?(?:\([^)]{0,30}\) ?)?DIAS?( UTEIS| CORRIDOS)?"
# o órgão primeiro confere a nota (liquidação) e só depois o prazo de pagar começa a contar
_LIQUIDA = re.compile(r"\bLIQUIDACAO\b[^;]{0,60}?\b(?:EM|NO PRAZO DE|PRAZO MAXIMO DE)( ATE)? " + _DIAS + r"|\bPRAZO DE (?:ATE )?" + _DIAS + r",? PARA (?:FINS DE |A )?LIQUIDACAO")
_DA_LIQUIDACAO = re.compile(r"^[^;]{0,60}\b(D[AO]|APOS|A PARTIR D[AO]) (?:FINALIZACAO DA |CONCLUSAO DA |TERMINO DA |A |DATA DA |EFETIVA |REGULAR )*LIQUIDACAO")
_MENSAL = re.compile(r"PARCELAS? MENSA(L|IS)|PAGAMENTOS? (SERA(O)? )?(EFETUAD[AO]S? |REALIZAD[AO]S? )?MENSA|PAG[AO]S? MENSALMENTE|MEDICAO (SERA )?MENSAL|REMUNERACAO[^.;]{0,30}MENSALMENTE")


def _liquidacao(cls):
    for c in cls:
        m = _LIQUIDA.search(c["n"])
        if m:
            d, tipo = (m.group(2), m.group(3)) if m.group(2) else (m.group(4), m.group(5))
            d = _EXTENSO.get(d) or int(d)
            if 1 <= d <= 60:
                return d, (tipo or "").strip() == "UTEIS"
    return None


def _pagamento(cls):
    vistos, liq = {}, _liquidacao(cls)
    for i, c in enumerate(cls):
        if _FUNCAO.search(c["n"]) or c["n"].startswith("O SISTEMA"):
            continue
        m = _PAGA.search(c["n"])
        if not m or _PAGA_NAO.search(m.group(0)) or re.search(r"CORRERA O PRAZO|FINS DE LIQUIDACAO", m.group(0)) \
                or re.search(r"\bMULTA|QUITACAO DAS OBRIGACOES|NUMERO DE DIAS", c["n"][:max(0, m.start())]):
            continue
        dias, tipo = _EXTENSO.get(m.group(2)) or int(m.group(2)), (m.group(3) or "").strip()
        if not 1 <= dias <= 120:
            continue
        rot = f"{'até o ' if m.group(4) else ''}{dias}{'º dia' if m.group(4) else ' dias'}{' úteis' if tipo == 'UTEIS' else ' útil' if tipo == 'UTIL' else ''}"
        novo = dict(prazo=rot, trecho=_curto(c["t"]), pagina=c["p"], doc=c["d"])
        if liq and not m.group(4) and _DA_LIQUIDACAO.search(c["n"][m.end():]):
            uteis = tipo == "UTEIS"
            total = f"até {liq[0] + dias} dias{' úteis' if uteis else ''}" if liq[1] == uteis else \
                f"até {liq[0]} dias{' úteis' if liq[1] else ''} mais {dias} dias{' úteis' if uteis else ''}"
            novo.update(prazo=total, partes=f"{liq[0]} para conferir a nota e {dias} para pagar")
        # a mesma regra repetida no edital, no termo e no contrato: vale a que explica as duas partes
        rot = rot if novo.get("partes") is None else novo["prazo"].removeprefix("até ")
        if rot not in vistos or novo.get("partes") and not vistos[rot].get("partes"):
            vistos[rot] = novo
    prazos, mensal = list(vistos.values()), any(_MENSAL.search(c["n"]) and not _FUNCAO.search(c["n"]) for c in cls)
    if not prazos:
        return dict(frase="Não achei o prazo de pagamento", prazos=[], mensal=mensal)
    if len(prazos) == 1 and prazos[0].get("partes"):
        return dict(frase=f"Paga {'todo mês, ' if mensal else ''}em {prazos[0]['prazo']} depois da nota ({prazos[0]['partes']})", prazos=prazos, mensal=mensal)
    return dict(frase=("Paga em " if len(prazos) == 1 else "O edital dá prazos diferentes: ") + " ou ".join(p["prazo"] for p in prazos[:3]),
                prazos=prazos[:4], mensal=mensal)


# ------------------------------------------------------------------ exigências de serviço (o que não é tela do sistema)
# (tipo, regra, situação, como entregar). A primeira que casar vale; uma linha por tipo.
SERVICOS = [
    ("Pessoa nossa no local", _FIXO, "falta", "Contratar alguém que more na cidade e pôr salário e encargos no preço."),
    ("Escritório na região", _ESCRITORIO, "falta", "Não temos. Some o custo de abrir um ponto lá ou deixe passar."),
    ("Plantão 24 horas", re.compile(r"(ATENDIMENTO|SUPORTE|CHAMADOS?|PLANTAO)[^;]{0,170}(24 ?X ?7|24 ?(\([A-Z ]+\) ?)?HORAS (POR|AO) DIA|ININTERRUPT[^;]{0,60}(SABADO|DOMINGO|FERIADO))"),
     "falta", "Precisa de alguém nosso de plantão à noite, no fim de semana e no feriado. Entra no preço."),
    ("Equipamentos por nossa conta", re.compile(r"(FORNEC|DISPONIBILIZ|INSTAL|COMODATO|LOCACAO)[^.;]{0,90}(EQUIPAMENTOS PROPRIOS|SCANNER|COMPUTADORES|IMPRESSORA|RELOGIOS? DE PONTO|TOTE[MN]|CATRACA|COLETORES? DE DADOS|LEITORES? BIOMETRIC)"),
     "falta", "Comprar ou alugar os equipamentos e pôr no preço."),
    ("Alimentar os dados pelo órgão", re.compile(r"LEVANTAMENTO DOCUMENTAL|(REALIZAR|EFETUAR|PRESTACAO|SERVICOS? DE|MANUTENCAO PERIODICA)[^.;]{0,60}(ALIMENTACAO|DIGITACAO|RECADASTRAMENTO)[^.;]{0,60}(DADOS|INFORMACOES|SISTEMA|IMOBILIARI)|DIGITALIZACAO D[EO] (ACERVO|DOCUMENTOS FISICOS)"),
     "falta", "É trabalho manual, não é sistema: precisa de gente e entra no preço."),
    ("Equipe com formação exigida", re.compile(r"(PROFISSIONA|RESPONSAVE|EQUIPE)[^.;]{0,160}(NIVEL SUPERIOR|GRADUAD|GRADUACAO|DIPLOMA|FORMACAO (SUPERIOR|EM)|CERTIFICACAO (PMP|ITIL))"),
     "falta", "Juntar diploma e vínculo de um profissional com essa formação."),
    ("Certificação da empresa", re.compile(r"ISO(/IEC)? ?\d{4,5}|MPS[. -]?BR|CMMI|REGISTRO (D[OE] (SOFTWARE|PROGRAMA|SISTEMA)[^.;]{0,20})?(NO|JUNTO AO) INPI"),
     "falta", "A LCC não tem. Ver no trecho se é obrigatório ou se vale a do data center."),
    ("Entrega do código-fonte", re.compile(r"(ENTREG|FORNEC|CESSAO|TRANSFER|DISPONIBILIZ)[^.;]{0,60}CODIGOS?[- ]FONTES?"),
     "conferir", "Decidir antes: entregar o código abre mão do nosso produto."),
    ("Escrever normas e atos", re.compile(r"ELABORA\w*[^.;]{0,40}(MINUTAS? DE ATOS|ATOS NORMATIVOS|RESOLUCOES|REGULAMENTOS)"),
     "conferir", "É consultoria, não é sistema. Ver quem escreve e quanto cobra."),
    ("Documentos antes dos lances", re.compile(r"\bCOM INVERSAO D[AE]S? FASES|EM RAZAO DA INVERSAO D[AE]S? FASES|\bA INVERSAO D[AE]S? FASES (MOSTRA-SE|SERA|FOI)"),
     "servico", "O órgão inverteu as fases: confere os documentos de todos primeiro. Com documento faltando, nem chega aos lances."),
    ("Demonstração para o aceite", re.compile(r"(ACEITE|RECEBIMENTO|ACEITACAO)( INICIAL| DEFINITIVO| PROVISORIO| DO OBJETO| DO SERVICO)*[^.;]{0,60}(DEPENDERA|CONDICIONAD|MEDIANTE|APOS)[^.;]{0,40}(DEMONSTRACAO|TESTES?) (FUNCIONA|PRATIC|OPERACIONA)"),
     "servico", "Depois de contratados, mostrar tudo funcionando. O primeiro pagamento só vem depois disso."),
    ("Horário do suporte", re.compile(r"(SUPORTE|ATENDIMENTO|CHAMADOS?|HELP ?DESK)[^;]{0,200}\b\d{1,2} ?(H|HS|:00|HORAS)[^;]{0,12} (AS|A|ATE) \d{1,2} ?(H|HS|:00|HORAS)"),
     "servico", "Alguém nosso precisa atender nesse horário."),
    ("Prazo de resposta do suporte", re.compile(r"(PRIMEIRA RESPOSTA|TEMPO (DE|MAXIMO DE|MAXIMO PARA)( PRIMEIRO)? (RESPOSTA|ATENDIMENTO)|PRAZO DE (RESPOSTA|ATENDIMENTO)|INICIO D[OE] ATENDIMENTO)[^;]{0,60}?\d{1,3} ?(\([A-Z ]+\) ?)?(HORAS?|MINUTOS)"),
     "servico", "Quem atende precisa responder nesse tempo. Atraso pode dar desconto ou multa."),
    ("Quantidade de pessoas ao mesmo tempo", re.compile(r"\b\d{2,6} ?(\([A-Z ]+\) ?)?(PARTICIPANTES|ESPECTADORES|(USUARIOS|ACESSOS|CONEXOES) SIMULTANE[AO]S)"),
     "conferir", "Testar com esse número antes da proposta: pesa no custo do servidor."),
    ("Prazo para voltar ao ar", re.compile(r"(TEMPO DE RECUPERACAO|\bRTO\b|RESTABELEC|PRAZO DE SOLUCAO|SOLUCAO FINAL|SOLUCAO (DEFINITIVA )?EM ATE)[^;]{0,90}?\d{1,3} ?(\([A-Z ]+\) ?)?(HORAS?|MINUTOS)"),
     "conferir", "Ver se conseguimos cumprir com o servidor e a equipe de hoje. Atraso dá multa."),
    ("Teste de restauração", re.compile(r"(TESTE|SIMULACAO)[^.;]{0,50}RESTAURA"), "servico", "Restaurar uma cópia em ambiente separado e mandar a evidência no prazo pedido."),
    ("Correção de falhas de segurança", re.compile(r"(CORRECOES (CLASSIFICADAS|CRITICAS|DE SEGURANCA)|PATCH|VULNERABILIDADE)[^;]{0,170}\d{1,3} ?(\([A-Z ]+\) ?)?(HORAS|DIAS)"),
     "servico", "Aplicar a correção no prazo do edital. Precisa de alguém acompanhando."),
    ("Aviso de vazamento", re.compile(r"(INCIDENTES?|VAZAMENTO)[^;]{0,330}(COMUNICA|NOTIFICA)[^;]{0,170}\d{1,3} ?(\([A-Z ]+\) ?)?(HORAS|DIAS)|(COMUNICAR|NOTIFICAR)[^;]{0,170}\d{1,3} ?(\([A-Z ]+\) ?)?(HORAS|DIAS)[^;]{0,130}INCIDENTE"),
     "servico", "Avisar o órgão por escrito dentro do prazo do edital."),
    ("Relatório mensal", re.compile(r"(?<!CONFERIR OS )(?<!EMISSAO DE )(?<!INCLUIR NO )RELATORIOS? MENSA(L|IS)|RELATORIO[^.;]{0,40}MENSALMENTE"), "servico", "Mandar todo mês junto com a nota."),
    ("Prova de conceito", _POC, "servico", "Montar um órgão de demonstração e treinar o roteiro do edital antes da sessão."),
    ("Dados do sistema antigo", re.compile(r"MIGRACAO|CONVERSAO (E IMPORTACAO )?D[EAO]S? (DADOS|BASE|INFORMAC)|IMPORTACAO D[EAO]S? (DADOS|BASE|INFORMAC)"),
     "servico", "Pedir ao órgão uma cópia da base atual antes de fechar o preço; importamos pela rotina do sistema."),
    ("Treinamento", re.compile(r"TREINAMENTO|CAPACITAC|CAPACITAR"), "servico", "Nós damos, com o manual de cada módulo. Conferir acima se precisa ser no local."),
    ("Implantação e configuração", re.compile(r"IMPLANTAC|INSTALACAO, |PARAMETRIZAC"), "servico", "Criar o órgão no sistema, ligar os módulos e cadastrar os usuários."),
    ("Suporte técnico", re.compile(r"SUPORTE TECNICO|CANAIS DE ATENDIMENTO|ABERTURA DE CHAMADO|SERVICE DESK|HELP ?DESK"),
     "servico", "O sistema já tem chamados. Falta definir quem atende e em que horário."),
    ("Disponibilidade mínima", re.compile(r"(DISPONIBILIDADE|SLA|UPTIME)[^.;]{0,80}\d{2}[.,]?\d* ?%"),
     "conferir", "Ver se o plano do servidor garante esse percentual."),
    ("Manutenção e atualização", re.compile(r"MANUTENCAO (PREVENTIVA|CORRETIVA|EVOLUTIVA|ADAPTATIVA)|ATUALIZACO?E?S? (DOS? SISTEMAS?|LEGA|DE VERS)"),
     "servico", "Já é a nossa rotina: as correções entram no ar para todos os órgãos."),
    ("Manual do sistema", re.compile(r"MANUA(L|IS) (DE|DO|D[OA]S|,|TECNIC)(?! SISTEMA DE DISPENSA| COMPRAS| PREGAO)|DISPONIBILIZAR MANUAIS"), "servico", "Entregar o manual dos módulos contratados."),
    ("Cópia de segurança", re.compile(r"BACK-?UPS?|COPIAS? DE SEGURANCA"), "pronto", "O sistema já faz cópia diária por órgão, com restauração."),
    ("Dados de volta no fim do contrato", re.compile(r"(TERMINO|ENCERRAMENTO|FIM|FINAL)[^.;]{0,60}(CONTRAT|VIGENCIA)[^.;]{0,160}(DADOS|BASE|INFORMACOES)"),
     "pronto", "O sistema já exporta todos os dados do órgão."),
    ("Proteção de dados (LGPD)", re.compile(r"\bLGPD\b|PROTECAO DE DADOS|13\.?709"), "pronto", "O sistema já tem controle de acesso, registro de uso e as rotinas da LGPD."),
    ("Hospedagem", re.compile(r"HOSPEDAGEM|DATA ?CENTER|INFRAESTRUTURA (EM|DE) NUVEM"), "servico", "É serviço, não se constrói: contratar o servidor em nuvem e pôr o custo mensal no preço."),
]
PESA = ["Tecnologia diferente da nossa", "Documentos antes dos lances", "Demonstração para o aceite", "Horário do suporte", "Prazo de resposta do suporte", "Prazo para voltar ao ar", "Quantidade de pessoas ao mesmo tempo"]
_DIRETO = {*PESA, "Prazo para voltar ao ar", "Teste de restauração", "Correção de falhas de segurança", "Aviso de vazamento", "Relatório mensal"}
_TCE = re.compile(r"TRIBUNA(L|IS) DE CONTAS|\bTC[EM][- /]?[A-Z]{2}\b")
_NAO_EXIGE = re.compile(r"VEDADA[^.;]{0,60}EXIGENCIA|NAO (SERA|HAVERA|SERAO)[^.;]{0,30}EXIG|EVENTUAL EXIGENCIA|SOMENTE SE DEVIDAMENTE JUSTIFICAD")
_DA_EMPRESA = re.compile(r"CONTRATAD[AO]\b|LICITANTE|PROVA DE CONCEITO|SUPORTE TECNICO|IMPLANTAC|(TREINAMENTO|CAPACITACAO) (DE|DOS|AOS|PARA|E)\b")
_MANDA = re.compile(r"(CONTRATAD[AO]|EMPRESA|FORNECEDOR|LICITANTE VENCEDORA?)[^.;]{0,60}(DEVE|OBRIGA|FICARA|RESPONSAVEL|PRESTARA|REALIZARA|FORNECERA)|^\W*[\d.]*\W*(PRESTAR|REALIZAR|FORNECER|DISPONIBILIZAR|MANTER|GARANTIR|INDICAR|ELABORAR|UTILIZAR|PROMOVER|SERA EXIGID)")
_TCU = re.compile(r"TRIBUNAL DE CONTAS DA UNIAO|\bTCU\b|ACORDAO|RESPONSABILIZA|FISCALIZ|SUMULA|DILIGENCIA")
_TCE_ENTREGA = re.compile(r"(\bGERA(R|CAO)?\b|EXPORT|ENVI|REMESSA|LAYOUT|LEIAUTE|ARQUIVO|PRESTACAO DE CONTAS|EXIGIDOS? PEL|EXIGENCIAS DO|RELATORIO)")
_SEM_SUBCONTRATAR = re.compile(r"NAO (E|SERA) (ADMITIDA|PERMITIDA) A SUBCONTRATACAO|VEDADA A SUBCONTRATACAO")

# frases que pedem algo do sistema
_PEDE = re.compile(
    r"^\W*(?:[\d.,]+\W+)?(?:(?:O|A|OS|AS) (?:SISTEMA|SOFTWARE|MODULO|FERRAMENTA|SOLUCAO|PLATAFORMA|PORTAL|APLICATIVO)\w*[^.;]{0,60}? )?(?:DEVE(?:RA|M|RAO)? |PRECISA )?(?:SER POSSIVEL |TAMBEM |AINDA )?"
    r"(PERMIT|POSSU|POSSIBILIT|DISPOR|DISPONIBILIZAR (?!A CAMARA|AO MUNIC|EQUIPE|CANA)|GERAR|GERA[CD]|EMITI|EMISSAO|CADASTR|CONTROL|REGISTR|CONTER|TER |INTEGRA|EXIBI|CONSULT|IMPORTA|EXPORTA|CALCUL|OFERECER|MANTER (O |UM )?(HISTORICO|CADASTRO|REGISTRO)|REALIZAR (O |A )?(CALCULO|BAIXA|LANCAMENTO|CONTROLE|INTEGRACAO)|GERENCIA|ACOMPANH|IMPRIMI|NOTIFICA|ALERTA|BLOQUEAR|VALIDA|PARAMETRIZAR|CONFIGURAR|VISUALIZ|PESQUIS|INFORMAR|EFETUAR|SUPORTAR|SER (INTEGRAD|WEB|DESENVOLVID|COMPATIV))")
_LEGAL = re.compile(r"CADASTRO NACIONAL|REGISTRO COMERCIAL|INTEGRAM ESTE|INTEGRAM O PRESENTE|PROPONENTE|HABILITACAO|SANCAO|SANCOES|IMPEDIMENTO|IDONE|CERTIDAO|CNPJ|RECURSO ADMINISTRATIVO|CATEGORIA PROFISSIONAL|FISCAL DO CONTRATO|EMPENHO D[AO] CONTRATANTE|TRABALHISTA|PREVIDENCIARIOS? E|ESTATUTO|CONTRATO SOCIAL|LICITANTE|PREGOEIRO")
# dever do órgão, do fiscal ou da lei: não é tela do sistema (a não ser que a frase diga que o sistema faz)
_NAO_TELA = re.compile(r"VALIDADE DA PROPOSTA|SERVIDOR(ES)? DESIGNAD|EFETUAR O PAGAMENTO|DISPONIBILIZAR A (PRESENTE )?CONTRATACAO|ENCERRAMENTO CONTRATUAL|DETERMINAR A CORRECAO"
                       r"|EMITIR O (TERMO DE )?RECEBIMENTO|ATESTAR A (MEDICAO|NOTA)|APOSTILA|SUBOPERADOR|OPERACOES DE TRATAMENTO|EQUIPAMENTOS? DE PROTECAO INDIVIDUAL")
_DO_SISTEMA = re.compile(r"\b(SISTEMA|SOFTWARE|MODULO|FERRAMENTA|SOLUCAO|PLATAFORMA|APLICATIVO)\b|^\W*(?:[\d.,]+\W+)?PERMIT")
_ORGAO = re.compile(r"(OBRIGAC(AO|OES)|DEVERES|RESPONSABILIDADES?|COMPETE|INCUMBE|CABE(RA)?)[^.;]{0,30}(D[AO]|AO|A) (GESTOR|FISCAL|CONTRATANTE|ADMINISTRACAO|MUNICIPIO|ORGAO|CAMARA|PREFEITURA)")
_EMPRESA = re.compile(r"(OBRIGAC(AO|OES)|DEVERES|RESPONSABILIDADES?)[^.;]{0,30}(D[AO]|AO|A) (CONTRATAD|FORNECEDOR|LICITANTE)")
_TITULO = re.compile(r"^\W*(?:[\d.]+|CLAUSULA|SECAO|ANEXO|CAPITULO)\b|^[^a-z]{8,}$")


def _marcar_orgao(cls):
    """Tira o que é dever do próprio órgão ("Obrigações da contratante: ...")."""
    dentro, out = False, []
    for c in cls:
        n = c["n"]
        if len(n) < 170 and _ORGAO.search(n) and not _EMPRESA.search(n):
            dentro = True
        elif dentro and (_EMPRESA.search(n) and len(n) < 170 or c["ti"] != c["ant_ti"] and not _ORGAO.search(norm(c["ti"]))):
            dentro = False
        out.append(dict(c, orgao=dentro))
    return out


def _exigencias(cls, uf):
    servicos, funcoes, vistos = {}, [], set()
    sem_sub = any(_SEM_SUBCONTRATAR.search(c["n"]) for c in cls)
    for c in _marcar_orgao(cls):
        n = c["n"]
        if c["orgao"] or not 25 <= len(n) <= 1500:
            continue
        chave = re.sub(r"\W+|\d+", "", n)[:90]
        if chave in vistos:
            continue
        vistos.add(chave)
        pede = _PEDE.search(n)
        base = dict(texto=_curto(c["t"]), pagina=c["p"], doc=c["d"])
        # prazos de serviço costumam vir em lista, sem "a contratada deverá"
        direto = next((x for x in SERVICOS if x[0] in _DIRETO and x[0] not in servicos and x[1].search(n)
                       and not (x[0].startswith("Quantidade") and re.search(r"TURMA|TREINAMENT|CAPACITAC|CURSO", n))), None)
        if direto:
            servicos[direto[0]] = dict(base, tipo=direto[0], situacao=direto[2], como=direto[3], manda=True)
            continue
        tce = _TCE.search(n) and _TCE_ENTREGA.search(n) and not _LEGAL.search(n) and not _TCU.search(n)
        if _NAO_EXIGE.search(n):
            continue
        if not pede or _DA_EMPRESA.search(n) or tce and uf != "CE":
            if tce:
                servicos.setdefault("Arquivos do Tribunal de Contas", dict(base, tipo="Arquivos do Tribunal de Contas", situacao="pronto" if uf == "CE" else "falta",
                    como="O sistema já gera os arquivos do TCE-CE." if uf == "CE" else
                         "Os nossos arquivos seguem o TCE do Ceará. Pedir o leiaute do tribunal deste estado e construir a geração."))
                continue
            if not re.search(r"DEVE|OBRIG|SERA|CONTRATAD|FORNEC|PREST|REALIZ|DISPONIBIL|MANTER|GARANT|PROMOV|INDICAR|EXIG", n):
                continue
            if re.search(r"JUSTIFICATIVA|JUSTIFICA-SE|IMPACTOS? AMBIENTA|ESTIMATIVA|LEVANTAMENTO DE MERCADO", norm(c["ti"])):
                continue
            for tipo, regra, sit, como in SERVICOS:
                if not regra.search(n):
                    continue
                if tipo == "Equipamentos por nossa conta" and re.search(r"(PEL[AO]|D[AO]|A) (CONTRATANTE|CAMARA|PREFEITURA|SECRETARIA)[^A-Z]", n) \
                        and not re.search(r"EQUIPAMENTOS PROPRIOS|CONTRATADA DEVERA", n):
                    continue
                # fica a frase que manda a contratada fazer, e não a justificativa que só cita o assunto
                if tipo in servicos and (servicos[tipo]["manda"] or not _MANDA.search(n)):
                    break
                if tipo == "Treinamento" and re.search(r"PROTECAO INDIVIDUAL|SEUS (EMPREGADOS|FUNCIONARIOS|PROFISSIONAIS)", n) \
                        or tipo == "Dados de volta no fim do contrato" and re.search(r"SIGILO|CONFIDENCIA", n) and not re.search(r"DEVOLV|ENTREG|EXPORT|DISPONIBILIZ", n):
                    continue
                if tipo == "Pessoa nossa no local":
                    if not _LOCAL.search(n):
                        continue
                    como += " O edital proíbe subcontratar: tem de ser funcionário nosso." if sem_sub else ""
                if tipo == "Prova de conceito" and (_POC_NAO.search(n) or any(_POC_NAO.search(x["n"]) for x in cls)):
                    continue
                servicos[tipo] = dict(base, tipo=tipo, situacao=sit, como=como, manda=bool(_MANDA.search(n)))
                break
            continue
        if _LEGAL.search(n) and not re.search(r"SISTEMA|SOFTWARE|MODULO|RELATORIO|CADASTRO D[EO] ", n):
            continue
        if _NAO_TELA.search(n) and not _DO_SISTEMA.search(n):
            continue
        funcoes.append(dict(base, n=n[:900]))
    for s in servicos.values():
        s.pop("manda", None)
    ordem = [t for t, *_ in SERVICOS]
    return sorted(servicos.values(), key=lambda s: ordem.index(s["tipo"]) if s["tipo"] in ordem else -1), funcoes


def _sem_repetir(funcoes):
    """O estudo, o termo e o contrato repetem o mesmo pedido com outras palavras: fica um só."""
    out, vistos = [], []
    for f in funcoes:
        r = _radicais(f["n"])
        if len(r) >= 5 and len(vistos) < 400 and any(len(r & v) >= 0.85 * len(r | v) for v in vistos):
            continue
        vistos.append(r)
        out.append(f)
    return out


def _sem_atestado(cls):
    """Onde o edital diz que não pede atestado. Só vale quando nenhuma outra parte pede."""
    t = [(c, habilitacao._RUIDO.sub(" ", re.sub(r"\((S|ES)\)", r"\1", c["n"]))) for c in cls]
    c = next((c for c, n in t if len(n) < 700 and habilitacao._SEM_ATESTADO.search(n) and not re.search(r"\bMEI\b|MICROEMPREENDEDOR|CONSORCI|COOPERATIVA|FILIAL|\bSE\b|\bCASO\b|QUANDO", n)), None)
    if not c or any(habilitacao._ATESTADO.search(n) and not habilitacao._SEM_ATESTADO.search(n) for _, n in t):
        return None
    return dict(trecho=_curto(c["t"]), pagina=c["p"], doc=c["d"])


# ------------------------------------------------------------------ comparação com o catálogo do nosso sistema
_PARAR = set("""PARA COM QUE DOS DAS UMA POR PELO PELA PELOS PELAS NOS NAS AOS SEM SEUS SUAS SEU SUA SER SAO OU DE DA DO EM NO NA AO OS AS E O A
    DEVE DEVERA DEVERAO DEVEM PERMITIR PERMITE POSSIBILITAR POSSUIR DISPOR SISTEMA SOFTWARE MODULO SOLUCAO FERRAMENTA CADA TODOS TODAS TODO TODA
    TAIS COMO ATRAVES MEIO FORMA QUANDO CONFORME BEM ENTRE OUTROS OUTRAS DEMAIS MESMO MESMA ESTE ESTA ESSE ESSA QUAL QUAIS AINDA TAMBEM NAO""".split())


def _radicais(t):
    return {w[:6] for w in re.findall(r"[A-Z0-9]{3,}", norm(t)) if w not in _PARAR and not w.isdigit()}


class Catalogo:
    """Acha, entre os requisitos que o nosso sistema conhece, o que mais parece com a frase do edital."""

    def __init__(self, requisitos):
        self.reqs = [(m, t, _radicais(t)) for m, t in requisitos]
        self.onde, vezes = defaultdict(list), Counter()
        for i, (_, _, r) in enumerate(self.reqs):
            for w in r:
                self.onde[w].append(i)
                vezes[w] += 1
        total = max(1, len(self.reqs))
        self.peso = {w: math.log(1 + total / n) for w, n in vezes.items()}
        self.maximo = math.log(1 + total)
        self.norma = [math.sqrt(sum(self.peso[w] ** 2 for w in r)) or 1 for _, _, r in self.reqs]

    def achar(self, texto):
        """(semelhança de 0 a 1, módulo, requisito, quanto do que o edital pede está no requisito)."""
        r = _radicais(texto)
        if len(r) < 2:
            return 0, None, None, 0
        soma = Counter()
        for w in r:
            for i in self.onde.get(w, ()):
                soma[i] += self.peso[w] ** 2
        if not soma:
            return 0, None, None, 0
        total = sum(self.peso.get(w, self.maximo) ** 2 for w in r)
        norma = math.sqrt(total)
        i = max(soma, key=lambda i: soma[i] / (norma * self.norma[i]))
        return soma[i] / (norma * self.norma[i]), self.reqs[i][0], self.reqs[i][1], soma[i] / total


# "já temos" só com quase todas as palavras do edital no requisito: na dúvida fica para conferir
IGUAL, COBRE, PARECIDO = 0.78, 0.88, 0.5


def analisar(docs, uf="CE", catalogo=None):
    """docs = [(nome do arquivo, [texto de cada página])]. Devolve o que vai para exigencias_lidas.dados."""
    cls = []
    for nome, pags in docs:
        ant = ""
        for p, t, ti in clausulas(pags):
            cls.append(dict(p=p, t=t, n=norm(t), d=nome, ti=ti, ant_ti=ant))
            ant = ti
    lida = sum(len(c["t"]) for c in cls) > 1500
    achados = _presenca(cls)
    presenca, pagamento = _resumir_presenca(achados), _pagamento(cls)
    if presenca["resposta"] == "nao_achei" and lida:
        # só diz "não" quando leu a parte do serviço (termo de referência), e não apenas o aviso
        if any(_TR.search(c["n"]) for c in cls):
            web = next((c for c in cls if _WEB.search(c["n"])), None)
            presenca.update(resposta="nao", frase="Não" + (f": a disputa é pela internet (pág. {web['p']})" if web else "") + " e nada no edital pede presença"
                            if web else "Não: nada no edital pede presença")
        else:
            presenca["frase"] = "Só achei o aviso, sem o termo de referência: perguntar ao órgão"
    servicos, funcoes = _exigencias(cls, uf or "CE")
    funcoes = _sem_repetir(funcoes)
    tec, prova = avisos.tecnologia(cls), poc.ler(cls)
    servicos = ([tec] if tec else []) + servicos
    if prova["exige"] != "sim":
        servicos = [s for s in servicos if s["tipo"] != "Prova de conceito"]
    elif not any(s["tipo"] == "Prova de conceito" for s in servicos):
        servicos.append(dict(next(dict(tipo=t, situacao=sit, como=como) for t, _, sit, como in SERVICOS if t == "Prova de conceito"),
                             texto=_curto(prova["trecho"]), pagina=prova["pagina"], doc=prova["doc"]))
    for f in funcoes:
        nota, mod, req, cobre = catalogo.achar(f.pop("n")) if catalogo else (0, None, None, 0)
        if nota >= PARECIDO:
            f.update(modulo=mod, requisito=req, igual=nota >= IGUAL and cobre >= COBRE)
    contradicoes = []
    fortes = [m for m in presenca["momentos"] if m["nivel"] == "obriga" and m["momento"] in ("geral", "fixo", "implantacao", "treinamento", "suporte")]
    for m in fortes:
        outro = next((a for a in achados if a["nivel"] in ("depende", "remoto") and a["momento"] != "preposto"
                      and (a["momento"] == m["momento"] or m["momento"] == "geral" and a["momento"] in ("suporte", "implantacao", "treinamento"))), None)
        if outro:
            contradicoes.append(dict(frase=f"{m['nome']}: a pág. {m['pagina']} exige presença e a pág. {outro['pagina']} aceita à distância ou só quando necessário",
                                     a=m["trecho"], b=outro["trecho"]))
            break
    if len(pagamento["prazos"]) > 1:
        a, b = pagamento["prazos"][:2]
        contradicoes.append(dict(frase=f"Pagamento: a pág. {a['pagina']} diz {a['prazo']} e a pág. {b['pagina']} diz {b['prazo']}", a=a["trecho"], b=b["trecho"]))
    if prova.get("contradiz"):
        contradicoes.append(dict(frase=prova["contradiz"], a="", b=""))
    return dict(lida=lida, capa=avisos.capa(cls), disputa=vencer.ler(cls) if lida else {}, papelada=papelada.ler(cls), proposta=proposta.ler(cls, docs) if lida else {}, presenca=presenca, pagamento=pagamento, contradicoes=contradicoes, servicos=servicos, funcoes=funcoes[:1500], sem_atestado=_sem_atestado(cls), poc=prova,
                paginas=sum(len(p) for _, p in docs))


# ------------------------------------------------------------------ o que as telas usam
def _catalogo(conn):
    return Catalogo(conn.execute("SELECT m.nome, r.texto FROM sis_requisitos r JOIN sis_modulos m ON m.id = r.modulo_id").fetchall())


SITUACOES = {"falta": "Falta", "conferir": "Conferir", "servico": "É serviço nosso", "pronto": "Já temos"}
_ORDEM = list(SITUACOES)


_DETALHE = {"Horário do suporte": r"\bd?as (\d{1,2})[h:]?(\d\d)?\w* ?(?:\([^)]*\) ?)?(?:às|as|até) (?:as |às )?(\d{1,2})[h:]?(\d\d)?",
            "Prazo de resposta do suporte": r"(\d{1,3}) ?(?:\([^)]*\) ?)?(horas?|minutos)", "Prazo para voltar ao ar": r"(\d{1,3}) ?(?:\([^)]*\) ?)?(horas?|minutos)",
            "Quantidade de pessoas ao mesmo tempo": r"(\d{2,6}) ?(?:\([^)]*\) ?)?(participantes|espectadores|usuários|acessos|conexões)"}


def _resolver(s):
    """O número que decide, à vista, e o que dá para responder sem perguntar a ninguém."""
    tipo, t = s.get("tipo"), s["texto"]
    m = re.search(_DETALHE[tipo], t, re.I) if tipo in _DETALHE else None
    if m and tipo == "Horário do suporte":
        a, am, b, bm = m.groups()
        s["detalhe"] = f"{int(a)}h{(am or '').replace('00', '')} às {int(b)}h{(bm or '').replace('00', '')}" + (", segunda a sexta" if re.search(r"segunda.{0,12}sexta", t, re.I) and not re.search(r"s[áa]bado", t, re.I) else "")
    elif m:
        s["detalhe"] = f"{int(m.group(1))} {m.group(2).lower()}"
        if tipo == "Prazo para voltar ao ar" and m.group(2).lower().startswith("hora") and int(m.group(1)) >= 24:
            s.update(situacao="servico", como="Dá tempo de resolver no dia seguinte, sem plantão. Atraso dá multa.")
    if tipo == "Disponibilidade mínima":
        m = re.search(r"(\d{2}(?:[.,]\d+)?) ?%", t)
        pct = float(m.group(1).replace(",", ".")) if m else 100
        if 80 <= pct <= 99.5:
            h = (100 - pct) * 7.3
            s.update(situacao="servico", como=f"Permite até {h:.0f} horas fora do ar por mês: servidor em nuvem comum costuma cumprir.")
    return s


def _juntar(dados, feito):
    """Do que foi lido para o que aparece: a situação de cada exigência pelo que o sistema já faz agora."""
    exig = [_resolver(dict(s)) for s in dados.get("servicos", [])]
    for f in dados.get("funcoes", []):
        x, mod, req = dict(texto=f["texto"], pagina=f["pagina"], doc=f["doc"], modulo=f.get("modulo")), f.get("modulo"), f.get("requisito")
        pronto = feito.get((mod, req)) if req else None
        if req and f.get("igual") and pronto is not None:
            x.update(situacao="pronto" if pronto else "falta", como=f"Está no módulo {mod}." if pronto else f"Construir no módulo {mod}.")
        else:
            x.update(situacao="conferir", como=f"Parece com o que temos em {mod}: {req}" if pronto else
                     f"Parece com um item que ainda falta em {mod}: {req}" if req and pronto is not None else "Não achei nada igual no nosso sistema.")
        exig.append(x)
    exig.sort(key=lambda x: _ORDEM.index(x["situacao"]))
    cont = Counter(x["situacao"] for x in exig)
    d = dados.get("disputa") or {}
    return dict(sem_atestado=dados.get("sem_atestado"), poc=dados.get("poc"), pesa=[x for t in PESA for x in exig if x.get("tipo") == t],
                meses=(d.get("vigencia") or {}).get("meses"), totais=[t["valor"] for t in d.get("totais", [])], lida=dados["lida"], presenca=dados["presenca"], pagamento=dados["pagamento"], contradicoes=[c["frase"] for c in dados["contradicoes"]],
                exigencias=exig, contagem={k: cont[k] for k in _ORDEM if cont[k]}, paginas=dados.get("paginas"), papelada=dados.get("papelada"))


def resumo(conn, ids):
    """{id da licitação: leitura}. Quem não aparece ainda não foi lida."""
    ids = list(ids)
    if not ids:
        return {}
    linhas = conn.execute("SELECT compra_id, dados FROM exigencias_lidas WHERE compra_id = ANY(%s)", (ids,)).fetchall()
    if not linhas:
        return {}
    feito = {(m, t): f for m, t, f in conn.execute(
        "SELECT m.nome, r.texto, r.feito FROM sis_requisitos r JOIN sis_modulos m ON m.id = r.modulo_id").fetchall()}
    out = {cid: _juntar(d, feito) for cid, d in linhas}
    capas = {cid: d.get("capa") for cid, d in linhas}
    for cid, fim, numero, ano, modalidade, objeto in conn.execute("SELECT id, encerramento, numero, ano, modalidade, objeto FROM compras WHERE id = ANY(%s)", (list(out),)).fetchall():
        out[cid]["presenca"] = acertar_presenca(out[cid]["presenca"], modalidade, objeto)
        out[cid]["contradicoes"] = avisos.diferencas(capas[cid], fim, numero, ano) + out[cid]["contradicoes"]
    return out


# ------------------------------------------------------------------ o robô
MAX_ARQUIVOS = 20
_CORRIGIDO = re.compile(r"ALTERAD|CORRIGID|RETIFICAD|REFORMULAD|REPUBLICA|ATUALIZAD")
_EDITAL = re.compile(r"\bEDITAL\b|\bAVISO\b")


def escolher(arqs):
    """Com edital corrigido publicado, o antigo sai: senão a versão velha vira contradição falsa."""
    novos = [a for a in arqs if _CORRIGIDO.search(norm(a[0] or "")) and _EDITAL.search(norm(a[0] or ""))]
    if novos:
        arqs = [a for a in arqs if a in novos or not re.match(r"EDITAL\b", norm(a[0] or ""))]
    return arqs[:MAX_ARQUIVOS]


def assinatura(arqs):
    """Muda quando o órgão publica ou troca arquivo."""
    return hashlib.sha1("|".join(sorted(f"{t}:{u if isinstance(u, str) else hashlib.sha1(u).hexdigest()}" for t, _, u in arqs)).encode()).hexdigest()


def examinar(arqs, uf, catalogo, prazo_s=300):
    """Não usa o banco (roda em paralelo)."""
    inicio, docs, vistos = time.time(), [], set()
    for titulo, tipo, url in escolher(arqs):
        if time.time() - inicio > prazo_s:
            break
        dados = url if isinstance(url, bytes) else habilitacao._baixar(url)
        if not dados or len(dados) > J.MAX_PDF:
            continue
        marca = hashlib.sha1(dados).digest()
        if marca in vistos:
            continue
        vistos.add(marca)
        docs += documentos(dados, titulo or tipo or "arquivo")
    return analisar(docs, uf, catalogo), " | ".join(n for n, _ in docs)[:300] or "sem arquivo legível"


def pendentes(conn):
    """[(id, uf, arquivos, assinatura)] das abertas, das selecionadas e das que estão sendo acompanhadas, quando há o que ler."""
    rows = conn.execute("""
        SELECT c.id, coalesce(c.uf, 'CE'), e.versao, e.arquivos FROM compras c LEFT JOIN exigencias_lidas e ON e.compra_id = c.id
        WHERE c.eh_sistema AND c.duplicata_de IS NULL AND NOT c.descartada AND (c.encerramento > %s OR c.selecionada)
        ORDER BY (c.selecionada OR EXISTS (SELECT 1 FROM acompanhamento a WHERE a.compra_id = c.id)) DESC, (e.compra_id IS NULL) DESC, (coalesce(c.uf, 'CE') = 'CE') DESC, c.encerramento""", (db.agora(),)).fetchall()
    out = []
    for cid, uf, versao, antes in rows:
        arqs = habilitacao._arquivos(conn, cid)
        marca = assinatura(arqs)
        if arqs and (versao != VERSAO or marca != antes):
            out.append((cid, uf, arqs, marca))
    conn.commit()
    return out


def gravar(conn, cid, dados, marca, fonte):
    conn.execute("""INSERT INTO exigencias_lidas (compra_id, versao, dados, arquivos, fonte, lido_em) VALUES (%s,%s,%s,%s,%s,now())
                    ON CONFLICT (compra_id) DO UPDATE SET versao=EXCLUDED.versao, dados=EXCLUDED.dados, arquivos=EXCLUDED.arquivos,
                      fonte=EXCLUDED.fonte, lido_em=now()""",
                 (cid, VERSAO, json.dumps(dados, ensure_ascii=False).replace("\\u0000", " "), marca, fonte.replace("\0", " ")))
    conn.commit()


def rodar(conn, segundos=None, paralelo=3, primeiro=None):
    from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
    inicio, fila, cont, recusas, catalogo = time.time(), pendentes(conn), Counter(), 0, _catalogo(conn)
    conn.commit()
    if primeiro:
        fila = [x for x in fila if x[0] == primeiro]
    with ThreadPoolExecutor(paralelo) as ex:
        rodando = {}
        while fila or rodando:
            while fila and len(rodando) < paralelo and recusas < habilitacao.MAX_RECUSAS and not (segundos and time.time() - inicio > segundos):
                cid, uf, arqs, marca = fila.pop(0)
                rodando[ex.submit(examinar, arqs, uf, catalogo)] = (cid, marca)
            if not rodando:
                break
            for f in wait(rodando, return_when=FIRST_COMPLETED)[0]:
                cid, marca = rodando.pop(f)
                try:
                    dados, fonte = f.result()
                    conn = J._viva(conn)
                    gravar(conn, cid, dados, marca, fonte)
                    recusas = 0
                except habilitacao.Incompleta as e:
                    recusas += 1
                    cont["incompleta"] += 1
                    print(cid, "INCOMPLETA", e, flush=True)
                    continue
                except Exception as e:  # noqa: BLE001
                    cont["falhou"] += 1
                    print("falhou", cid, type(e).__name__, e, flush=True)
                    continue
                cont["lida" if dados["lida"] else "sem texto"] += 1
                print(cid, dados["presenca"]["frase"] if dados["lida"] else "SEM TEXTO", "|", dados["pagamento"]["frase"], "|", fonte[:80], flush=True)
    print("exigências:", dict(cont), "| ficaram para a próxima:", len(fila), flush=True)
    return cont


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--segundos", type=int, default=240)
    ap.add_argument("--arquivo")
    ap.add_argument("--id", help="só esta licitação (a que você acabou de selecionar)")
    a = ap.parse_args()
    if a.arquivo:
        with open(a.arquivo, "rb") as arq:
            print(json.dumps(analisar(documentos(arq.read(), a.arquivo)), ensure_ascii=False, indent=1))
    else:
        cx = db.conectar()
        preparar(cx)
        rodar(cx, a.segundos, primeiro=a.id)
        if a.id and not (habilitacao.lidas(cx, [a.id]).get(a.id) or (False,))[0]:
            habilitacao.rodar(cx, [a.id], a.segundos)
