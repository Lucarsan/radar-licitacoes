"""Gera a proposta comercial, as declarações (Word) e o pacote .zip para enviar."""
import io
import mimetypes
import re
import zipfile

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_COLOR_INDEX
from docx.shared import Cm, Pt
from num2words import num2words

from .db import agora
from .fmt import num
from .normaliza import norm

MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
         "novembro", "dezembro"]


def _rs(v):
    s = f"{float(v):,.2f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def _extenso(v):
    try:
        return num2words(round(float(v), 2), lang="pt_BR", to="currency")
    except Exception:
        return ""


def _hoje():
    d = agora().date()   # o servidor roda em outro fuso
    return f"{d.day} de {MESES[d.month - 1]} de {d.year}"


def _doc():
    d = Document()
    for s in d.sections:
        s.top_margin = s.bottom_margin = Cm(2)
        s.left_margin = s.right_margin = Cm(2)
    st = d.styles["Normal"]
    st.font.name = "Arial"
    st.font.size = Pt(10.5)
    return d


def _p(d, texto="", bold=False, size=None, align=None, falta=False, space=4):
    par = d.add_paragraph()
    par.paragraph_format.space_after = Pt(space)
    if align == "c":
        par.alignment = WD_ALIGN_PARAGRAPH.CENTER
    elif align == "j":
        par.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    elif align == "r":
        par.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    _run(par, texto, bold, size, falta)
    return par


def _run(par, texto, bold=False, size=None, falta=False):
    r = par.add_run(texto)
    r.bold = bold
    if size:
        r.font.size = Pt(size)
    if falta:
        r.font.highlight_color = WD_COLOR_INDEX.YELLOW
    return r


def _campo(emp, k, rotulo):
    v = (emp.get(k) or "").strip()
    return (v, False) if v else (f"[preencher {rotulo}]", True)


def _cabecalho_empresa(d, emp):
    rs, f1 = _campo(emp, "razao_social", "razão social")
    _p(d, rs, bold=True, size=13, align="c", falta=f1, space=0)
    linhas = []
    cnpj, f = _campo(emp, "cnpj", "CNPJ")
    par = _p(d, "", align="c", space=0)
    _run(par, "CNPJ: ")
    _run(par, cnpj, falta=f)
    end, f = _campo(emp, "endereco", "endereço")
    cid = emp.get("cidade_uf") or "Fortaleza/CE"
    par = _p(d, "", align="c", space=0)
    _run(par, end, falta=f)
    _run(par, f" · {cid}" + (f" · CEP {emp['cep']}" if emp.get("cep") else ""))
    contato = " · ".join(x for x in [emp.get("telefone"), emp.get("email")] if x)
    if contato:
        _p(d, contato, align="c", space=10)
    else:
        _p(d, "[preencher telefone e e-mail]", align="c", falta=True, space=10)


def _ref(c):
    num_ = f"nº {c['numero']}/{c['ano']}" if c.get("numero") else f"{c['ano']}"
    return f"{c['modalidade']} {num_}" + (f" · Processo nº {c['processo']}" if c.get("processo") else "")


def lugar_data(emp):
    return f"{(emp.get('cidade_uf') or 'Fortaleza/CE').split('/')[0]}, {_hoje()}"


def _assinatura(d, emp):
    _p(d, "")
    _p(d, lugar_data(emp) + ".", space=28)
    _p(d, "_______________________________________________", align="c", space=0)
    rep, f = _campo(emp, "representante", "nome do representante legal")
    _p(d, rep, align="c", falta=f, space=0)
    _p(d, (emp.get("cargo") or "Sócio administrador") + (f" · CPF {emp['cpf_representante']}" if emp.get("cpf_representante") else ""),
       align="c", space=0)
    rs = emp.get("razao_social") or ""
    if rs:
        _p(d, rs, align="c", space=0)


def proposta(c, part, cfg, servico=False, condicoes=(), pede_banco=True):
    """servico: sem marca, modelo e entrega de produto. condicoes: o que o modelo do edital manda declarar na proposta."""
    emp = cfg.get("empresa") or {}
    d = _doc()
    _cabecalho_empresa(d, emp)
    _p(d, "PROPOSTA COMERCIAL", bold=True, size=14, align="c", space=10)
    par = _p(d, "")
    _run(par, "Ao(À) ", bold=True)
    _run(par, c["orgao"] + (f" – {c['unidade']}" if c.get("unidade") and c["unidade"] != c["orgao"] else ""))
    par = _p(d, "")
    _run(par, "Referência: ", bold=True)
    _run(par, _ref(c))
    par = _p(d, "", align="j", space=10)
    _run(par, "Objeto: ", bold=True)
    _run(par, (c.get("objeto") or "").strip())
    _p(d, f"Apresentamos nossa proposta para {'prestação dos serviços' if servico else 'fornecimento dos itens'} abaixo, conforme as especificações do edital e do termo de referência:",
       align="j", space=8)

    fora = {2} if servico else set()   # coluna de marca e modelo
    t = d.add_table(rows=1, cols=7 - len(fora))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    cab = ["Item", "Descrição", "Marca / modelo", "Unid.", "Qtd.", "Valor unit. (R$)", "Valor total (R$)"]
    for i, h in enumerate(x for k, x in enumerate(cab) if k not in fora):
        cel = t.rows[0].cells[i]
        cel.text = ""
        _run(cel.paragraphs[0], h, bold=True, size=9)
    total = 0.0
    faltou_marca = False
    for p in part:
        preco = p["preco_final"] if p["preco_final"] is not None else p["preco_inicial"]
        q = float(p["qtd"] or 0)
        vt = float(preco or 0) * q
        total += vt
        row = t.add_row().cells
        marca = " / ".join(x for x in [p["marca"], p["modelo"]] if x)
        if not marca:
            faltou_marca = True
        vals = [str(p["numero"]), p["descricao"] or "", marca or "[preencher]", (p["un"] or "").strip(), num(q),
                _rs(preco) if preco is not None else "[preencher]", _rs(vt)]
        for i, v in enumerate(x for k, x in enumerate(vals) if k not in fora):
            row[i].text = ""
            _run(row[i].paragraphs[0], v, size=8.5 if i == 1 else 9, falta=v.startswith("[preencher"))
            if i >= 4 - len(fora):
                row[i].paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT
    row = t.add_row().cells
    m = row[0].merge(row[-2])
    m.text = ""
    _run(m.paragraphs[0], "VALOR GLOBAL", bold=True, size=9)
    row[-1].text = ""
    _run(row[-1].paragraphs[0], _rs(total), bold=True, size=9)
    row[-1].paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT
    larg = [Cm(1.3), Cm(6.6), Cm(2.6), Cm(1.7), Cm(1.4), Cm(1.8), Cm(2.0)]
    if servico:
        larg = [Cm(1.3), Cm(8.0), Cm(2.0), Cm(1.4), Cm(2.3), Cm(2.4)]
    t.autofit = False
    for i, w in enumerate(larg):
        t.columns[i].width = w
    for r in t.rows:
        for i, w in enumerate(larg):
            r.cells[i].width = w

    _p(d, "")
    par = _p(d, "", align="j")
    _run(par, "Valor global da proposta: ", bold=True)
    _run(par, f"R$ {_rs(total)} ({_extenso(total)}).")
    validade = cfg.get("validade_proposta_dias") or 60
    cond = [
        ("Validade da proposta", f"{validade} dias, contados da data de sua apresentação."),
        ("Prazo de execução" if servico else "Prazo de entrega", emp.get("prazo_entrega") or "conforme o edital e o termo de referência."),
        ("Local de execução" if servico else "Local de entrega", "conforme o edital e o termo de referência."),
        ("Condições de pagamento", "conforme o edital."),
    ]
    for k, v in cond:
        par = _p(d, "", align="j", space=2)
        _run(par, f"{k}: ", bold=True)
        _run(par, v)
    _p(d, "")
    _p(d, "Declaramos que nos preços propostos estão incluídas todas as despesas necessárias " + ("à prestação dos serviços" if servico else "ao fornecimento") + ", tais como "
          "tributos, fretes, seguros, encargos sociais e trabalhistas e demais custos diretos e indiretos, e que a proposta "
          "compreende a integralidade dos custos para atendimento dos direitos trabalhistas assegurados na Constituição "
          "Federal, nas leis trabalhistas, nas normas infralegais, nas convenções coletivas de trabalho e nos termos de "
          "ajustamento de conduta vigentes na data de entrega da proposta.", align="j")
    _p(d, f"Declaramos ainda que os {'serviços' if servico else 'produtos'} ofertados atendem integralmente às especificações exigidas.", align="j")
    if condicoes:
        _p(d, "Declaramos também, conforme o modelo do edital:", align="j")
        for i, x in enumerate(condicoes, 1):
            _p(d, f"{i}. {x}", align="j", space=3)
    if pede_banco or emp.get("banco"):
        _dados_bancarios(d, emp)
    _assinatura(d, emp)
    b = io.BytesIO()
    d.save(b)
    return b.getvalue()


def _dados_bancarios(d, emp):
    _p(d, "")
    _p(d, "Dados bancários", bold=True, space=2)
    banco, f = _campo(emp, "banco", "banco")
    par = _p(d, "", space=0)
    _run(par, "Banco: ")
    _run(par, banco, falta=f)
    ag, f1 = _campo(emp, "agencia", "agência")
    ct, f2 = _campo(emp, "conta", "conta")
    par = _p(d, "", space=0)
    _run(par, "Agência: ")
    _run(par, ag, falta=f1)
    _run(par, " · Conta: ")
    _run(par, ct, falta=f2)
    if emp.get("pix"):
        _p(d, f"PIX: {emp['pix']}", space=0)


def _abrir_declaracao(c, cfg):
    emp = cfg.get("empresa") or {}
    d = _doc()
    _cabecalho_empresa(d, emp)
    _p(d, "DECLARAÇÕES", bold=True, size=14, align="c", space=10)
    par = _p(d, "")
    _run(par, "Ao(À) ", bold=True)
    _run(par, c["orgao"] + (f" – {c['unidade']}" if c.get("unidade") and c["unidade"] != c["orgao"] else ""))
    par = _p(d, "", space=10)
    _run(par, "Referência: ", bold=True)
    _run(par, _ref(c))
    rs = emp.get("razao_social") or "[preencher razão social]"
    cnpj = emp.get("cnpj") or "[preencher CNPJ]"
    rep = emp.get("representante") or "[preencher representante]"
    par = _p(d, "", align="j", space=8)
    _run(par, f"{rs}, inscrita no CNPJ sob o nº {cnpj}, por intermédio de seu representante legal, {rep}, DECLARA, "
              f"sob as penas da lei, para fins de participação no processo acima referido, que:")
    return d, emp


def _fechar(d, emp):
    _p(d, "Por ser expressão da verdade, firma a presente.", align="j")
    _assinatura(d, emp)
    b = io.BytesIO()
    d.save(b)
    return b.getvalue()


def declarar(c, cfg, textos):
    """Uma página só com as declarações pedidas (e conferidas), numeradas."""
    d, emp = _abrir_declaracao(c, cfg)
    for i, t in enumerate(textos, 1):
        _p(d, f"{i}. {t}{';' if i < len(textos) else '.'}", align="j", space=5)
    return _fechar(d, emp)


def modelo(c, titulo, partes):
    """Modelo do próprio edital preenchido. partes = proposta.preencher: [(trecho, 'texto' | 'posto' | 'falta')]."""
    d = _doc()
    linhas = [[]]
    for texto, tipo in partes:
        for k, x in enumerate(texto.split("\n")):
            if k:
                linhas.append([])
            if x.strip():
                linhas[-1].append((x, tipo == "falta"))
    # o PDF quebra cada linha: junta de novo o que é o mesmo parágrafo
    par, ant = None, ""
    for linha in linhas:
        texto = "".join(x for x, _ in linha).strip()
        if not texto:
            par = None
            continue
        curta = texto.isupper() or set(texto) <= set("_ ")
        if par is None or curta or ant.isupper() or re.match(r"^\W?(\d{1,2}|[a-z])[).]\s", texto) or re.match(r"(Obs|Ressalva|Nome e|Representante)", texto):
            par = _p(d, "", align="c" if curta else "j", space=8)
        else:
            _run(par, " ")
        for x, f in linha:
            _run(par, x, bold=curta and "_" not in x, falta=f)
        ant = texto
        if curta:
            par = None
    b = io.BytesIO()
    d.save(b)
    return b.getvalue()


def faltas(docx):
    """O que ficou marcado em amarelo para preencher."""
    d = Document(io.BytesIO(docx))
    pars = list(d.paragraphs) + [p for t in d.tables for r in t.rows for x in r.cells for p in x.paragraphs]
    out = [r.text.strip("[] ").replace("preencher ", "") for p in pars for r in p.runs if r.font.highlight_color == WD_COLOR_INDEX.YELLOW]
    return list(dict.fromkeys(out))


def declaracoes(c, cfg):
    d, emp = _abrir_declaracao(c, cfg)
    itens = [
        "cumpre plenamente os requisitos de habilitação exigidos no edital (art. 63, I, da Lei nº 14.133/2021);",
        "não emprega menor de 18 (dezoito) anos em trabalho noturno, perigoso ou insalubre e não emprega menor de 16 "
        "(dezesseis) anos, salvo na condição de aprendiz, a partir de 14 (quatorze) anos (art. 7º, XXXIII, da Constituição "
        "Federal e art. 68, VI, da Lei nº 14.133/2021);",
        "cumpre as exigências de reserva de cargos para pessoa com deficiência e para reabilitado da Previdência Social "
        "previstas em lei e em outras normas específicas (art. 63, IV, da Lei nº 14.133/2021);",
        "sua proposta econômica compreende a integralidade dos custos para atendimento dos direitos trabalhistas "
        "assegurados na Constituição Federal, nas leis trabalhistas, nas normas infralegais, nas convenções coletivas de "
        "trabalho e nos termos de ajustamento de conduta vigentes na data de entrega da proposta (art. 63, § 1º, da Lei nº 14.133/2021);",
        "inexistem fatos impeditivos à sua habilitação no presente processo, ciente da obrigatoriedade de declarar "
        "ocorrências posteriores;",
        "não incorre em nenhuma das vedações de participação previstas no art. 14 da Lei nº 14.133/2021;",
        "não possui em sua cadeia produtiva trabalhadores em condições degradantes ou análogas às de escravo;",
    ]
    porte = (emp.get("porte") or "ME").upper()
    if porte in ("ME", "EPP"):
        nome = "microempresa (ME)" if porte == "ME" else "empresa de pequeno porte (EPP)"
        itens.append(f"enquadra-se como {nome}, nos termos do art. 3º da Lei Complementar nº 123/2006, e não está "
                     f"incluída em nenhuma das hipóteses do § 4º do mesmo artigo, estando apta a usufruir do tratamento "
                     f"favorecido nela estabelecido;")
    for i, t in enumerate(itens, 1):
        _p(d, f"{i}. {t}", align="j", space=5)
    return _fechar(d, emp)


def pacote(c, part, cfg, docs, data_sessao, nome_prop, nome_decl):
    z = io.BytesIO()
    leia = [f"Pacote para {c['orgao']} ({c['municipio']}) - {_ref(c)}", ""]
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(nome_prop, proposta(c, part, cfg))
        zf.writestr(nome_decl, declaracoes(c, cfg))
        incl, venc = [], []
        for nome, validade, arquivo, arq_nome in docs:
            if validade and validade < data_sessao:
                venc.append(f"- {nome} (venceu ou vence em {validade.strftime('%d/%m/%Y')})")
                continue
            ext = (arq_nome or "").rsplit(".", 1)[-1] if arq_nome and "." in arq_nome else "pdf"
            limpo = re.sub(r"[^A-Za-z0-9]+", "_", norm(nome).title())[:60].strip("_")
            zf.writestr(f"Habilitacao/{limpo}.{ext}", bytes(arquivo))
            incl.append(f"- {nome}" + (f" (válido até {validade.strftime('%d/%m/%Y')})" if validade else ""))
        leia += ["Incluídos:", f"- {nome_prop}", f"- {nome_decl}"] + incl
        if venc:
            leia += ["", "NÃO incluídos por estarem vencidos na data da sessão (renovar):"] + venc
        leia += ["", "Antes de enviar: abra a proposta e as declarações, preencha o que estiver marcado em amarelo, "
                     "confira com o modelo do edital (se houver) e salve em PDF."]
        zf.writestr("LEIA-ME.txt", "\n".join(leia))
    return z.getvalue()
