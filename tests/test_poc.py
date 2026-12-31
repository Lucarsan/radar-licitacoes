"""Prova de conceito, com trechos de editais reais (dez/2026)."""
from radar import exigencias as X


def poc(*paginas):
    return X.analisar([("Edital", list(paginas))], "PB")["poc"]


def det(p):
    return {d["rotulo"]: d["texto"] for d in p["detalhes"]}


def test_cref_da_paraiba():
    p = poc("9. DA PROVA DE CONCEITO\n9.1. Com fundamento no art. 17, § 3º, da Lei nº 14.133/2021, o licitante provisoriamente classificado em primeiro lugar será convocado, em até 5 (cinco) dias úteis, "
            "após a aceitação preliminar da proposta e antes da habilitação, a realizar Prova de Conceito (PoC) dos requisitos funcionais.\n"
            "9.2. A PoC será realizada presencialmente na sede do CREF10/PB ou, ainda, remotamente, desde que comprovadamente não haja prejuízo para a análise do material.\n"
            "9.5. Serão considerados atendidos os requisitos quando o licitante demonstrar, no mínimo, 95% (noventa e cinco por cento) das rotinas especificadas em cada um dos módulos.\n"
            "9.9. Reprovada, ou não comparecendo o licitante, sua proposta será desclassificada.")
    assert p["exige"] == "sim" and p["elimina"] and p["pagina"] == 1
    d = det(p)
    assert d["Quando"] == "Só o primeiro colocado, antes da habilitação, prazo de até 5 dias úteis"
    assert d["Onde"] == "No local. Pela internet só se o órgão aceitar"
    assert d["Precisa funcionar"] == "95% de cada módulo"


def test_outros_nomes():
    p = poc("6.6. DA APRESENTAÇÃO DO PROTÓTIPO DO SISTEMA\n6.6.1. A licitante classificada em primeiro lugar será convocada para a apresentação do protótipo do sistema.\n"
            "6.6.4. A demonstração poderá ser realizada de forma on-line ou de forma presencial, na sede da Prefeitura.\n6.6.6. Será reprovado quem não alcançar o mínimo de 95% (noventa e cinco por cento) dos requisitos.")
    assert p["exige"] == "sim" and det(p)["Onde"] == "No local ou pela internet" and det(p)["Precisa funcionar"] == "95% do que o edital lista"


def test_nao_exige():
    assert poc("Não haverá exigência de vistoria prévia, amostra ou prova de conceito.")["exige"] == "nao"
    assert poc("4.3.1. Não será exigida demonstração prévia no julgamento das propostas.")["exige"] == "nao"


def test_texto_padrao_nao_conta():
    assert poc("9.12. Caso o Termo de Referência exija a apresentação de amostra, o licitante classificado em primeiro lugar deverá apresentá-la, sob pena de não aceitação da proposta.")["exige"] == "nao_achei"
    assert poc("8.3. O aceite inicial dependerá de demonstração funcional dos itens previstos no contrato.")["exige"] == "nao_achei"


def test_frase_sobre_a_prova_nao_e_negativa():
    p = poc("6.1. A Prova de Conceito será realizada exclusivamente em relação à licitante classificada em primeiro lugar.\n6.8. Não será exigida, durante a Prova de Conceito, a completa implantação da solução.\n"
            "6.16. Não haverá prorrogação do prazo para apresentação da prova de conceito.")
    assert p["exige"] == "sim" and det(p)["Onde"].startswith("O edital não diz")


def test_pasta_edital_e_anexos_no_zip():
    import io, zipfile
    from radar import julgamento as J
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n in ("01.9 ANEXO VIII - SIGILO", "01.8 ANEXO VII - FABRICANTE", "01.7 ANEXO VI - MINUTA", "01.6 ANEXO V - ARP", "01.2 TERMO DE REFERENCIA", "01.1 EDITAL"):
            z.writestr(f"Edital e anexos/{n}.pdf", b"%PDF")
    assert [n.split(" › ")[1] for n, _ in J._pdfs(b.getvalue(), "x")][:2] == ["01.1 EDITAL.pdf", "01.2 TERMO DE REFERENCIA.pdf"]
