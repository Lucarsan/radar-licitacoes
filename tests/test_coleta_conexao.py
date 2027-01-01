"""Em 01/01/2027, com os 27 estados marcados, ler a lista de São Paulo passou de 5 min: o banco dormiu, derrubou a conexão parada
e a rodada inteira caiu, sempre no mesmo estado."""
import io
import urllib.error
from datetime import timedelta

import pytest

from radar import db, estados, pncp


class Conn:
    def __init__(self, morta=False):
        self.morta, self.sqls = morta, []

    def _usar(self):
        if self.morta:
            raise RuntimeError("the connection is lost")

    def execute(self, sql, args=None):
        self._usar()
        self.sqls.append((sql, args))
        return self

    def executemany(self, *a):
        self._usar()

    def commit(self):
        self._usar()

    rollback = commit

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def fetchone(self):
        return (1,)

    def fetchall(self):
        return []

    def close(self):
        pass


def test_viva_e_recuperar(monkeypatch):
    nova = Conn()
    monkeypatch.setattr(db, "conectar", lambda: nova)
    boa = Conn()
    assert db.viva(boa) is boa and db.recuperar(boa) is boa
    assert db.viva(Conn(morta=True)) is nova and db.recuperar(Conn(morta=True)) is nova


def _rodar(monkeypatch, cfg, abertas):
    lidas, gravadas, abertas_con = [], [], []

    def conectar():
        abertas_con.append(Conn())
        return abertas_con[-1]

    def lista(uf, mods, tentativas):
        lidas.append(uf)
        return abertas(uf, abertas_con)
    monkeypatch.setattr(db, "conectar", conectar)
    monkeypatch.setattr(pncp, "abertas", lista)
    r = estados.coletar(conectar(), cfg, [6], lambda c, l: (c._usar(), gravadas.append(l), ([], []))[2])
    return r, lidas, gravadas


def test_conexao_cai_durante_a_lista_e_a_rodada_segue(monkeypatch):
    def abertas(uf, cons):
        cons[-1].morta = True
        return []
    r, lidas, gravadas = _rodar(monkeypatch, {"ufs": ["CE", "SP", "AL"]}, abertas)
    assert sorted(lidas) == ["AL", "SP"] and len(gravadas) == 2 and r[2] == 0


def test_estado_que_nao_terminou_vai_para_o_fim_da_fila(monkeypatch):
    h = lambda horas: (db.agora() - timedelta(hours=horas)).isoformat(timespec="seconds")
    cfg = {"ufs": ["SP", "AL", "BA"], "ufs_buscadas": {"AL": h(5), "BA": h(8)}, "ufs_tentadas": {"SP": h(0)}}
    _, lidas, _ = _rodar(monkeypatch, cfg, lambda uf, cons: [])
    assert lidas == ["BA", "AL", "SP"]


def test_lista_em_paginas_na_ordem_e_sem_pagina_perdida(monkeypatch):
    def falso(url, tentativas):
        p, mod = int(url.split("pagina=")[1].split("&")[0]), url.split("Contratacao=")[1].split("&")[0]
        if mod == "7":
            return None      # 204: nada nessa modalidade
        return {"data": [f"{mod}-{p}"], "totalPaginas": 7}
    monkeypatch.setattr(pncp, "get", falso)
    assert pncp.abertas("SP", (8, 7, 6)) == [f"8-{p}" for p in range(1, 8)] + [f"6-{p}" for p in range(1, 8)]

    def quebra(url, tentativas):
        if "pagina=5" in url:
            raise RuntimeError("PNCP não respondeu")
        return falso(url, tentativas)
    monkeypatch.setattr(pncp, "get", quebra)
    with pytest.raises(RuntimeError):   # lista incompleta não passa por completa
        pncp.abertas("SP", (8,))


def test_429_espera_pouco_primeiro(monkeypatch):
    esperas, n = [], []

    def abrir(req, timeout):
        n.append(1)
        if len(n) < 3:
            raise urllib.error.HTTPError("u", 429, "calma", {}, None)
        return io.BytesIO(b"[1]")
    monkeypatch.setattr(pncp.urllib.request, "urlopen", abrir)
    monkeypatch.setattr(pncp.time, "sleep", esperas.append)
    assert pncp.get("https://pncp") == [1] and esperas == [3, 10]
