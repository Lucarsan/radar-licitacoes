"""Ensaio sem gravar: compara as referências e os matches de hoje com os das regras novas (desfaz tudo no fim)."""
import os, sys
sys.path.insert(0, ".")
from radar import db, match, precos
OUT = "sonda/out"; os.makedirs(OUT, exist_ok=True)
log = open(f"{OUT}/log.txt", "w")
def p(*a):
    print(*a); print(*a, file=log); log.flush()
conn = db.conectar()
antes = {(r[0], r[1]): (float(r[2]), r[3]) for r in conn.execute("SELECT catalogo_id, grupo, mediana, n FROM refs").fetchall()}
lucro_antes = {r[0]: float(r[1] or 0) for r in conn.execute("SELECT catalogo_id, sum(lucro_ref) FROM matches GROUP BY 1").fetchall()}
nm_antes = conn.execute("SELECT count(*) FROM matches").fetchone()[0]
precos.recalcular_refs.__globals__["conn_commit_off"] = True
conn.commit = lambda: None  # ensaio: nada é gravado
n = precos.recalcular_refs(conn)
depois = {(r[0], r[1]): (float(r[2]), r[3]) for r in conn.execute("SELECT catalogo_id, grupo, mediana, n FROM refs").fetchall()}
p("referências:", n)
mud = []
for k in sorted(set(antes) | set(depois)):
    a, d = antes.get(k), depois.get(k)
    if not a or not d or abs(a[0] - d[0]) / max(a[0], 0.01) > 0.10:
        mud.append((k, a, d))
p("referências que mudaram mais de 10%:", len(mud))
for k, a, d in mud:
    p(f"  {k[0]:45s} {k[1]:9s} {a} -> {d}")
nm = match.recalcular(conn, db.cfg(conn))
p("matches antes/depois:", nm_antes, nm)
lucro_dep = {r[0]: float(r[1] or 0) for r in conn.execute("SELECT catalogo_id, sum(lucro_ref) FROM matches GROUP BY 1").fetchall()}
for cat in sorted(set(lucro_antes) | set(lucro_dep), key=lambda c: -abs(lucro_antes.get(c, 0) - lucro_dep.get(c, 0)))[:40]:
    p(f"  lucro {cat:45s} {lucro_antes.get(cat, 0):>14,.0f} -> {lucro_dep.get(cat, 0):>14,.0f}")
for r in conn.execute("""SELECT m.catalogo_id, left(ci.descricao,70), ci.unidade, ci.valor_unit_est, round(m.fator,3), round(m.custo_unit,2),
                         round(m.preco_alvo,2), round(m.lucro_ref), m.confianca FROM matches m
                         JOIN compra_itens ci ON ci.compra_id=m.compra_id AND ci.numero=m.item_numero
                         ORDER BY abs(m.lucro_ref) DESC NULLS LAST LIMIT 30""").fetchall():
    p("  top", r)
conn.rollback()
p("ensaio desfeito (nada gravado)")
