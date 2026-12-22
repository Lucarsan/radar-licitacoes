/* Gera radar/static/mapas/*.js (contorno dos municípios de cada estado) e radar/static/mapas/brasil.js (contorno dos estados).
   Só precisa rodar de novo se a malha mudar. Fonte: malha municipal do IBGE no pacote npm ibge-cidades-com-poligonos.

     npm i topojson-server topojson-simplify topojson-client ibge-cidades-com-poligonos
     node --max-old-space-size=3000 ferramentas/gerar_mapas.js <pasta do node_modules> <municipios-poligonos.json>

   Projeção (a mesma do mapa.js): x = (lon + 41,45) * 199,24 e y = (-2,75 - lat) * 200.
   A simplificação é feita no Brasil inteiro de uma vez, para a divisa de um estado encaixar na do vizinho. */
const fs = require("fs"), path = require("path");
const [, , mods, arquivo] = process.argv;
const req = (n) => require(path.resolve(mods, n));
const topo = req("topojson-server"), simp = req("topojson-simplify"), cli = req("topojson-client");
const saida = path.join(__dirname, "..", "radar", "static", "mapas");

const base = JSON.parse(fs.readFileSync(arquivo, "utf8"));
const anel = (r) => {
  const p = r.map(([x, y]) => [Math.round(x * 1e5) / 1e5, Math.round(y * 1e5) / 1e5]);
  const a = p[0], b = p[p.length - 1];
  if (a[0] !== b[0] || a[1] !== b[1]) p.push(a);
  return p;
};
const feicoes = base.map((m) => ({
  type: "Feature", id: m.municipioCodigo, properties: { uf: m.ufSigla },
  geometry: { type: "MultiPolygon", coordinates: (m.poligono.type === "MultiPolygon" ? m.poligono.coordinates : [m.poligono.coordinates])
    .map((q) => q.filter((r) => r.length > 3).map(anel)).filter((q) => q.length) },
}));
let t = topo.topology({ m: { type: "FeatureCollection", features: feicoes } }, 1e6);
t = simp.presimplify(t);
const passo = (min) => simp.simplify(t, min);
const ponto = ([lon, lat]) => [Math.round((lon + 41.45) * 199.24), Math.round((-2.75 - lat) * 200)];
function traco(coords) {   // anéis em coordenadas inteiras relativas: metade do tamanho das absolutas
  let d = "";
  for (const poly of coords) for (const r of poly) {
    if (r[0][0] > -34) continue;   // Fernando de Noronha e Trindade: a 350 km ou mais da costa, viram um ponto solto no mar
    const p = r.map(ponto).filter((q, i, a) => !i || q[0] !== a[i - 1][0] || q[1] !== a[i - 1][1]);
    if (p.length > 1 && p[0][0] === p[p.length - 1][0] && p[0][1] === p[p.length - 1][1]) p.pop();
    if (p.length < 3) continue;
    d += "M" + p[0].join(" ") + "l" + p.slice(1).map((q, i) => (q[0] - p[i][0]) + " " + (q[1] - p[i][1])).join(" ").replace(/ -/g, "-") + "z";
  }
  return d;
}
const caixa = (geo) => {
  let x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
  geo.coordinates.forEach((q) => q.forEach((r) => r.forEach((c) => {
    if (c[0] > -34) return;
    const [x, y] = ponto(c); x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y);
  })));
  return [x0, y0, x1, y1];
};
fs.mkdirSync(saida, { recursive: true });
const fino = passo(5e-5), grosso = passo(1.2e-3), brasil = {};
// municípios que faltam na malha são os buracos dentro do estado: ganham o contorno do buraco
const cadastro = fs.readFileSync(path.join(__dirname, "..", "db", "municipios_br.csv"), "utf8").trim().split("\n").slice(1).map((l) => l.split(";"));
const dentro = (lon, lat, r) => r.reduce((s, [x, y], i) => {
  const [u, v] = r[(i || r.length) - 1];
  return (y > lat) !== (v > lat) && lon < (u - x) * (lat - y) / (v - y) + x ? !s : s;
}, false);
const pais = cli.merge(passo(5e-5), t.objects.m.geometries);
function remendar(uf, contorno, muns) {
  const faltam = cadastro.filter((c) => c[2] === uf && !muns[c[0]]);
  for (const [ibge, , , lat, lon] of faltam) {
    for (const q of contorno.coordinates) {
      const i = q.findIndex((r, k) => k && dentro(+lon, +lat, r));
      if (i > 0) muns[ibge] = traco([[q.splice(i, 1)[0]]]);
    }
  }
  // encostado na divisa não é buraco do estado, mas é buraco do país
  for (const [ibge, , , lat, lon] of faltam.filter((c) => !muns[c[0]])) {
    const r = pais.coordinates.flatMap((q) => q.slice(1)).find((r) => dentro(+lon, +lat, r));
    if (r) muns[ibge] = traco([[r]]);
  }
  faltam.forEach((c) => console.log(uf, c[1], muns[c[0]] ? "contorno tirado do buraco" : "sem contorno"));
}
const ufs = [...new Set(base.map((m) => m.ufSigla))].sort();
for (const uf of ufs) {
  const do_uf = (x) => x.objects.m.geometries.filter((g) => g.properties.uf === uf);
  const muns = {};
  for (const g of do_uf(fino)) {
    const d = traco(cli.feature(fino, g).geometry.coordinates);
    if (d) muns[g.id] = d;
  }
  const inteiro = cli.merge(fino, do_uf(fino));
  remendar(uf, inteiro, muns);
  fs.writeFileSync(path.join(saida, uf + ".js"),
    `/* Municípios de ${uf} (chave = código do IBGE). Gerado por ferramentas/gerar_mapas.js. */\n(window.MAPAS=window.MAPAS||{}).${uf}=${JSON.stringify({
      caixa: caixa(inteiro), contorno: traco(inteiro.coordinates), municipios: muns })};\n`);
  // sem os buracos dos municípios que faltam na malha (o de Goiás é de verdade: o Distrito Federal)
  brasil[uf] = traco(cli.merge(grosso, do_uf(grosso)).coordinates.map((q) => (uf === "GO" ? q : q.slice(0, 1))));
}
fs.writeFileSync(path.join(saida, "brasil.js"),
  `/* Contorno dos estados, para o fundo do mapa. Gerado por ferramentas/gerar_mapas.js. */\nwindow.MAPA_BRASIL=${JSON.stringify(brasil)};\n`);
