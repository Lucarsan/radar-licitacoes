"""Dispensa só aparece no radar com prova de que dava para disputar (radar/acesso.py).

Trechos reais dos avisos publicados no PNCP. Rodar: python -m pytest tests
"""
from datetime import datetime

from radar import acesso, encerradas

# Câmara de Groaíras, DLE.021201/2026 (SILGOV). PNCP: publicado em 08/12/2026 13:45, já com a Licilink vencedora.
GROAIRAS = """DISPENSA ELETRÔNICA SEM DISPUTA - N° DLE.021201/2026
PROCESSO ADMINISTRATIVO N° N49STLQ4UEMJ15
A(O) CÂMARA MUNICIPAL DE GROAÍRAS, torna público para o conhecimento dos interessados,
que fará realizar Processo de Contratação Direta, com fulcro na Lei 14.133/2021, art. 75, inciso II -
PORTAL UTILIZADO SILGOV
ENDEREÇO PORTAL https://app.silgov.com.br/processo/n49stlq4uemj15
DATA 08/12/2026
HORÁRIO 13:00
E-MAIL cmvgroairas@gmail.com"""
GROAIRAS_PNCP = datetime(2026, 12, 8, 13, 45)

# Prefeitura de Campos Sales, e-mail institucional (M2A): aviso com período de propostas.
CAMPOS_SALES = """A PREFEITURA MUNICIPAL DE CAMPOS SALES – CE, torna público para o conhecimento dos interessados, que fará
realizar, fará realizar Processo de Contratação Direta
VALOR TOTAL ESTIMADO R$ 10.500,00 (dez mil e quinhentos reais) PERÍODO DAS PROPOSTAS DE: 03 de novembro de 2025
ATÉ: 07 de novembro de 2025 ENDEREÇOS Plataforma M2A: https://compras.m2atecnologia.com.br/"""

# Dispensa sem aviso nenhum: só o termo de referência, sem convite nem prazo
SO_TR = """TERMO DE REFERÊNCIA. 1. DO OBJETO. Contratação de empresa para locação de sistema de folha de pagamento.
2. DA JUSTIFICATIVA. A contratação direta se fundamenta no art. 75, II da Lei 14.133/2021."""


def test_prazo_le_data_e_hora_do_silgov():
    a = acesso.analisar(GROAIRAS)
    assert a["convite"] and a["prazo"] == datetime(2026, 12, 8, 13, 0)


def test_prazo_usa_o_fim_do_periodo():
    a = acesso.analisar(CAMPOS_SALES)
    assert a["convite"] and a["prazo"].date() == datetime(2025, 11, 7).date()


def test_groairas_some_aviso_chegou_ao_pncp_depois_do_prazo():
    ac, _ = acesso.decidir([acesso.analisar(GROAIRAS)], GROAIRAS_PNCP)
    assert ac == "tarde"
    assert ac not in encerradas.DISPUTAVEIS


def test_aviso_publicado_a_tempo_aparece():
    ac, prova = acesso.decidir([acesso.analisar(CAMPOS_SALES)], datetime(2025, 11, 3, 9, 0))
    assert ac == "aviso" and ac in encerradas.DISPUTAVEIS
    assert "PERIODO DAS PROPOSTAS" in prova["trecho_prazo"]


def test_sem_convite_com_prazo_fica_escondida():
    ac, _ = acesso.decidir([acesso.analisar(SO_TR)], datetime(2026, 3, 1))
    assert ac == "sem_prova" and ac not in encerradas.DISPUTAVEIS
    ac, _ = acesso.decidir([], datetime(2026, 3, 1))
    assert ac == "sem_prova"


def test_titulo_sem_concorrencia_nao_decide_sozinho():
    # o SILGOV dá esse título a aviso aberto também; o que vale é o texto e a data
    ac, _ = acesso.decidir([acesso.analisar("DISPENSA SEM CONCORRENCIA\n" + CAMPOS_SALES)], datetime(2025, 11, 3))
    assert ac == "aviso"


def test_sem_prova_e_padrao_no_sql():
    assert "ELSE 'sem_prova'" in encerradas.ACESSO_SQL
    assert "aviso?" not in encerradas.DISPUTAVEIS and "sem_prova" not in encerradas.DISPUTAVEIS
