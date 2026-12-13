"""Extrai dos textos (TR, aviso, edital) as linhas que descrevem funcionalidade do sistema.

Uso: python -m radar.requisitos <pasta_textos> --saida analises/requisitos_linhas.csv
Gera id;linha (texto normalizado, sem acento, maiúsculo). O agrupamento é feito depois.
"""
import argparse
import csv
import glob
import os
import re

from radar.normaliza import norm

VERBO = re.compile(
    r"^(PERMITIR|PERMITE|POSSIBILITAR|POSSIBILITA|DISPONIBILIZAR|GERAR|EMITIR|POSSUIR|REALIZAR|INTEGRAR|CONTER|"
    r"EXPORTAR|IMPORTAR|CADASTRAR|CONSULTAR|CONTROLAR|ACOMPANHAR|ENVIAR|PUBLICAR|ASSINAR|NOTIFICAR|ALERTAR|CALCULAR|"
    r"ELABORAR|REGISTRAR|PESQUISAR|BUSCAR|VINCULAR|IMPRIMIR|DISPOR|TER|OFERECER|APRESENTAR|EXIBIR|UTILIZAR|FORNECER|"
    r"SUPORTAR|ARMAZENAR|SALVAR|ANEXAR|AGRUPAR|CLASSIFICAR|COMPARAR|FILTRAR|SELECIONAR|DEFINIR|INFORMAR|LISTAR|"
    r"MONITORAR|GERENCIAR|AUTOMATIZAR|SINCRONIZAR|EMISSAO|CADASTRO|CONTROLE|GERACAO|RELATORIO|CONSULTA|INTEGRACAO|"
    r"POSSIBILIDADE|FUNCIONALIDADE|MODULO|DEVE|DEVERA|O SISTEMA|A SOLUCAO|A PLATAFORMA|O SOFTWARE|O APLICATIVO)\b")
# obrigações contratuais, habilitação, sanções: não são funcionalidade
LIXO = re.compile(
    r"CONTRATAD|CONTRATANTE|LICITANTE|PROPOSTA|DECLARACAO|HABILITACA|SANCA|PENALIDAD|MULTA|PAGAMENTO|NOTA FISCAL|"
    r"GARANTIA DE (PROPOSTA|CONTRATO)|RECURSO|IMPUGNA|ATESTADO|CERTIDA|BALANCO|PATRIMONIO LIQUIDO|PREGOEIR|"
    r"AGENTE DE CONTRATACAO|DOTACAO|EMPENHO|VIGENCIA|REAJUSTE|RESCIS|FISCAL DO CONTRATO|GESTOR DO CONTRATO|"
    r"TRABALHIST|PREVIDENCI|ART\. ?\d|LEI N|DECRETO|INEXEQU|PRECO MAXIMO|CREDENCIA|MICROEMPRESA|CONSORCIO|"
    r"RECEBIMENTO (PROVISORIO|DEFINITIVO)|SUBCONTRAT|EQUIPE TECNICA|DESACORDO|DESTE (AVISO|EDITAL)|PLANILHA DE CUSTO|"
    r"CADASTRO NACIONAL DE EMPRESAS|INIDONE|SOLICITACOES E RECLAMACOES|EXIGENCIAS DESTE|DOCUMENTOS EM DESACORDO|"
    r"PRESTACAO DOS SERVICOS|ORCAMENTARI|ADJUDICA|HOMOLOGA")
SEP = re.compile(r"(?:(?<=[;.:])|^)\s*(?:\d{1,2}(?:\.\d{1,3}){0,5}\.?\)?|[A-Za-z]\)|[ivxIVX]{1,4}\)|[•\-–▪●○■])\s+")


def linhas(texto):
    t = re.sub(r"\s+", " ", texto)
    out = []
    for p in SEP.split(t):
        if not p:
            continue
        n = norm(p).strip(" ;.:")
        if 20 < len(n) < 450 and VERBO.match(n) and not LIXO.search(n):
            out.append(n)
    return out


def rodar(pastas, saida):
    with open(saida, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["arquivo", "linha"])
        n = 0
        for pasta in pastas:
            for arq in sorted(glob.glob(os.path.join(pasta, "*.txt"))):
                vistos = set()
                for l in linhas(open(arq, encoding="utf-8").read()):
                    if l not in vistos:
                        vistos.add(l)
                        w.writerow([os.path.basename(arq)[:-4], l])
                        n += 1
    print(f"{n} linhas de requisito em {saida}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("pastas", nargs="+")
    ap.add_argument("--saida", default="analises/requisitos_linhas.csv")
    a = ap.parse_args()
    rodar(a.pastas, a.saida)
