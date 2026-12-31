import pytest

from radar import sancoes as S


def linha(doc, nome, tipo="J"):
    return {"CPF OU CNPJ DO SANCIONADO": doc, "NOME DO SANCIONADO": nome, "TIPO DE PESSOA": tipo, "CATEGORIA DA SANÇÃO": "Suspensão", "ÓRGÃO SANCIONADOR": "Prefeitura X"}


def test_acha_filial_e_homonimo_do_socio():
    l = [linha("11222333000299", "EMPRESA A FILIAL"), linha("00011122233", "JOÃO DA SILVA", "F")]
    r = S.procurar(l, "11.222.333/0001-81", "João da Silva")
    assert r["empresa"] == "Suspensão, Prefeitura X" and "pode ser outra pessoa" in r["socio"]
    assert S.procurar(l, "99.888.777/0001-00", "Maria") == {"empresa": None, "socio": None}


def test_cnj_so_aceita_resposta_conhecida():
    assert S.cnj("1", lambda *_: b"+:var res = 'Nenhum Requerido encontrado.'") is None
    assert S.cnj("1", lambda *_: "Núm. Processo ... Número de registros: 2".encode("latin-1"))
    with pytest.raises(ValueError):
        S.cnj("1", lambda *_: b"<html>Sistema em manutencao</html>")
