/* Oportunidades: mapa dos estados marcados com um pino por órgão, lista e ficha. O servidor manda todas as licitações abertas;
   os filtros rodam aqui e ficam no endereço (dá para voltar e para salvar o link). */
(function () {
  var palco = document.getElementById("palco"), mapa = document.getElementById("mapa"), svg = document.getElementById("mapa-svg"),
      pinos = document.getElementById("pinos"), lista = document.getElementById("lista"), form = document.getElementById("filtros"),
      ficha = document.getElementById("ficha"), corpo = document.getElementById("ficha-corpo"), painel = document.querySelector(".painel");
  var NS = "http://www.w3.org/2000/svg", caixa;   // caixa = [x0, y0, x1, y1] dos estados marcados
  var URGENTE = 2 * 86400, CHAMANDO = 86400;
  var celular = matchMedia("(max-width:900px)");
  var L = Array.prototype.map.call(document.querySelectorAll("#lista .car"), function (el) {
    var d = el.dataset;
    return { el: el, lin: el.parentNode, lugar: d.lugar, motivo: d.motivo, impede: d.impede, presencial: d.presencial, titulo: el.querySelector(".nome").textContent, grupo: d.grupo, secao: d.secao, nova: !!d.nova, nomeTipo: el.querySelector(".dd2").textContent, id: d.id, tipo: d.tipo, modo: d.modo, lcc: d.lcc, km: d.km === "" ? null : +d.km, valor: +d.valor, mes: +d.mes, seg: +d.seg,
      ibge: d.ibge, quem: d.quem, falta: d.falta, busca: d.busca,
      x: d.lon === "" ? null : (+d.lon + 41.45) * 199.24, y: d.lat === "" ? null : (-2.75 - d.lat) * 200 };
  });
  var visiveis = [], descartadas = [], sel = null, grupos = [];   // as descartadas ficam no fim da lista, fora da conta e do mapa
  var ver = new URLSearchParams(location.search).get("ver");   // qual painel está aberto: radar ou selecionadas
  if (ver !== "selecionadas") ver = "radar";

  /* ---------- filtros ---------- */
  function semAcento(s) { return s.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase(); }
  function campo(n) { return form.elements[n].value; }
  function reais(v) { return "R$ " + Math.round(v).toString().replace(/\B(?=(\d{3})+$)/g, "."); }
  function curto(v) {
    if (!v) return "sem valor";
    if (v >= 1e6) return "R$ " + (v / 1e6).toFixed(1).replace(".", ",").replace(",0", "") + " mi";
    return v >= 1e3 ? "R$ " + Math.round(v / 1e3) + " mil" : reais(v);
  }

  /* Cada coluna: o que comparar e se o primeiro clique vai do maior para o menor. null = não se sabe: fica no fim nos dois sentidos. */
  var COLUNAS = {
    prazo: { v: function (o) { return o.seg; }, sobe: "Prazo mais curto primeiro", desce: "Prazo mais longo primeiro" },
    presencial: { v: function (o) { return { nao: 0, depende: 1, sim: 2 }[o.presencial]; }, sobe: "As que nada impede primeiro", desce: "As que a LCC não consegue entrar primeiro" },
    valor: { v: function (o) { return o.valor || null; }, maior: true, sobe: "Menor valor primeiro", desce: "Maior valor primeiro" },
    mensal: { v: function (o) { return o.mes || null; }, maior: true, sobe: "Menor valor por mês primeiro", desce: "Maior valor por mês primeiro" },
    perto: { v: function (o) { return o.km; }, sobe: "Mais perto primeiro", desce: "Mais longe primeiro" },
    titulo: { v: function (o) { return o.titulo; }, sobe: "De A a Z", desce: "De Z a A" },
    orgao: { v: function (o) { return o.quem; }, sobe: "De A a Z", desce: "De Z a A" },
    tipo: { v: function (o) { return o.nomeTipo; }, sobe: "De A a Z", desce: "De Z a A" }
  };
  function coluna(ordem) { var k = ordem.replace("-", ""); return COLUNAS[k] ? k : "prazo"; }
  function descendo(ordem) { return !!COLUNAS[coluna(ordem)].maior !== (ordem.charAt(0) === "-"); }
  function comparar(ordem) {
    var v = COLUNAS[coluna(ordem)].v, lado = descendo(ordem) ? -1 : 1;
    return function (a, b) {
      var x = v(a), y = v(b), semX = x === null || x === undefined, semY = y === null || y === undefined;
      if (semX || semY) return semX - semY || a.seg - b.seg;
      return lado * (typeof x === "string" ? x.localeCompare(y, "pt-BR", { numeric: true }) : x - y) || a.seg - b.seg;
    };
  }
  function titulos(ordem) {   // a seta mostra a coluna e o sentido; a dica diz o que o próximo clique faz
    document.querySelectorAll("#cab [data-ordem]").forEach(function (b) {
      var k = b.dataset.ordem, c = COLUNAS[k], on = k === coluna(ordem), desce = on && descendo(ordem);
      b.setAttribute("aria-pressed", on ? "true" : "false");
      b.classList.toggle("desce", desce);
      b.title = on ? (desce ? c.desce + ". Clique para inverter." : c.sobe + ". Clique para inverter.") : "Ordenar: " + (c.maior ? c.desce : c.sobe).toLowerCase().replace("de a a z", "de A a Z");
    });
  }

  /* ---------- grupos por assunto ---------- */
  /* Cada licitação está em um grupo só (radar/grupos.py). Os grupos abrem fechados e o que você abriu fica guardado neste
     aparelho. Na busca por texto todos abrem, para o resultado aparecer. */
  var OUTROS = "Outros sistemas", abertos = {}, fechadosNaBusca = {}, buscaDe = "", junto = false, juntar = document.getElementById("juntar");
  try { junto = localStorage.getItem("radar-junto") === "sim"; (JSON.parse(localStorage.getItem("radar-grupos")) || []).forEach(function (g) { abertos[g] = true; }); } catch (e) {}
  function agrupado() { return ver === "selecionadas" || !junto; }
  /* Selecionadas: as seções da análise (radar/triagem.py), sempre nesta ordem e abertas; a que você fechar fica guardada. */
  var SECOES = JSON.parse(lista.dataset.secoes), nomeDaSecao = {}, secoesFechadas = {};
  SECOES.forEach(function (s) { nomeDaSecao[s[0]] = s[1]; });
  try { (JSON.parse(localStorage.getItem("radar-secoes-fechadas")) || []).forEach(function (g) { secoesFechadas[g] = true; }); } catch (e) {}
  function ehSecao(g) { return SECOES.some(function (s) { return s[1] === g; }); }
  function grupoDe(o) { return o.lugar === "selecionadas" ? nomeDaSecao[o.secao] : o.grupo; }
  function aberto(g) { return campo("q").trim() ? !fechadosNaBusca[g] : ehSecao(g) ? !secoesFechadas[g] : !!abertos[g]; }
  function abrir(g, sim) {
    if (campo("q").trim()) { fechadosNaBusca[g] = !sim; return; }
    if (ehSecao(g)) {
      if (sim) delete secoesFechadas[g]; else secoesFechadas[g] = true;
      try { localStorage.setItem("radar-secoes-fechadas", JSON.stringify(Object.keys(secoesFechadas))); } catch (e) {}
      return;
    }
    if (sim) abertos[g] = true; else delete abertos[g];
    try { localStorage.setItem("radar-grupos", JSON.stringify(Object.keys(abertos))); } catch (e) {}
  }
  /* As descartadas abrem e fecham juntas, pela mesma regra dos grupos: começam fechadas, a escolha fica guardada e a busca abre. */
  var FORA = "Descartadas", abreFora = document.getElementById("abre-fora");
  function pintarFora() {
    var on = aberto(FORA);
    abreFora.setAttribute("aria-expanded", on ? "true" : "false");
    abreFora.querySelector("b").textContent = on ? "Contrair todas" : "Expandir todas";
    document.getElementById("lista-fora").hidden = !on;
  }
  function plural(n, um, varios) { return n + " " + (n === 1 ? um : varios); }
  function resumir(nome, itens) {
    function soma(k) { return itens.reduce(function (s, o) { return s + o[k]; }, 0); }
    var kms = itens.filter(function (o) { return o.km !== null; }).map(function (o) { return o.km; });
    return { nome: nome, itens: itens, valor: soma("valor"), mes: soma("mes"), km: kms.length ? Math.min.apply(null, kms) : null,
      novas: itens.filter(function (o) { return o.nova; }).length, remotas: itens.filter(function (o) { return o.presencial === "nao"; }).length,
      talvez: itens.filter(function (o) { return o.presencial === "depende"; }).length, comMes: itens.filter(function (o) { return o.mes; }).length,
      antes: itens.length ? itens.reduce(function (a, o) { return o.seg < a.seg ? o : a; }) : null };
  }
  /* A ordem da coluna vale dentro do grupo e também entre os grupos, pelo número que o título do grupo mostra. */
  var DO_GRUPO = { prazo: function (g) { return g.antes.seg; }, presencial: function (g) { return -g.remotas * 1000 - g.talvez; }, valor: function (g) { return g.valor || null; },
    mensal: function (g) { return g.mes || null; }, perto: function (g) { return g.km; }, titulo: function (g) { return g.nome; } };
  function emGrupos(ordem) {
    var por = {}, gs = [], v = DO_GRUPO[coluna(ordem)], lado = descendo(ordem) ? -1 : 1;
    visiveis.forEach(function (o) { var k = grupoDe(o); if (!por[k]) { por[k] = []; gs.push(k); } por[k].push(o); });
    if (ver === "selecionadas")   // as três seções aparecem mesmo vazias; "Falta analisar", só quando há alguma
      return SECOES.filter(function (s) { return por[s[1]] || s[0] !== "analisar"; }).map(function (s) { return resumir(s[1], por[s[1]] || []); });
    gs = gs.map(function (n) { return resumir(n, por[n]); });
    gs.sort(function (a, b) {
      if ((a.nome === OUTROS) !== (b.nome === OUTROS)) return a.nome === OUTROS ? 1 : -1;
      if (!v) return 0;   // órgão e tipo: na ordem da primeira licitação de cada grupo
      var x = v(a), y = v(b);
      if (x === null || y === null) return (x === null) - (y === null);
      return lado * (typeof x === "string" ? x.localeCompare(y, "pt-BR") : x - y);
    });
    return gs;
  }
  function pedaco(pai, classe, texto) {
    var s = document.createElement("span");
    s.className = classe; s.textContent = texto;
    return pai.appendChild(s);
  }
  var TIPO_NOMES = [["dispensa", "dispensa", "dispensas"], ["pregao", "pregão", "pregões"], ["concorrencia", "concorrência", "concorrências"], ["outra", "outra", "outras"]];
  function tituloDoGrupo(g) {
    var b = document.createElement("button"), on = aberto(g.nome), n;
    b.type = "button"; b.className = "grp"; b.dataset.grupo = g.nome;
    b.setAttribute("aria-expanded", on ? "true" : "false");
    n = pedaco(b, "g1", "");
    pedaco(n, "gn", g.nome);
    n.appendChild(document.createTextNode(" "));
    pedaco(n, "gq", g.itens.length);
    if (!g.itens.length) { b.disabled = true; pedaco(b, "g6", "nenhuma"); return b; }
    if (g.novas && ver === "radar") { n.appendChild(document.createTextNode(" ")); pedaco(n, "nova", plural(g.novas, "nova", "novas")).title = "Chegaram ao radar hoje ou ontem"; }
    pedaco(b, "g2", g.km === null ? "" : !g.km ? "tem na sua cidade" : g.itens.length > 1 ? "a partir de " + g.km + " km" : g.km + " km");
    pedaco(b, "g3", TIPO_NOMES.map(function (t) {
      var q = g.itens.filter(function (o) { return o.tipo === t[0]; }).length;
      return q ? plural(q, t[1], t[2]) : "";
    }).filter(Boolean).join(", "));
    pedaco(b, "gp", g.remotas ? plural(g.remotas, "sem impedimento", "sem impedimento") : g.talvez ? g.talvez + " talvez" : "").title = g.remotas ? "Nada que exija ir lá antes de ganhar, nem equipe grande" : g.talvez ? "Nestas o edital deixa dúvida: conferir antes de entrar" : "";
    pedaco(b, "g4", g.valor ? curto(g.valor) : "sem valor");
    pedaco(b, "g5", g.mes ? reais(g.mes) : "").title = g.mes ? "Soma de " + g.comMes + " de " + g.itens.length + ": só as que dizem quanto pagam por mês" : "";
    pedaco(b, "g6" + (g.antes.seg < URGENTE ? " urg" : ""), g.antes.falta).title = g.itens.length > 1 ? "A que fecha antes" : "";
    return b;
  }
  function pintarLista() {   // põe as linhas na tela, com ou sem os títulos dos grupos
    var foco = document.activeElement && document.activeElement.classList.contains("grp") ? document.activeElement.dataset.grupo : null;
    lista.querySelectorAll(".grp").forEach(function (b) { b.remove(); });
    juntar.hidden = ver !== "radar" || !visiveis.length;
    juntar.textContent = junto ? "Agrupar por categoria" : "Ver todas juntas";
    if (!agrupado() || !visiveis.length) { visiveis.forEach(function (o) { o.lin.hidden = false; lista.appendChild(o.lin); }); return; }
    var gs = emGrupos(campo("ordem"));
    visiveis = [].concat.apply([], gs.map(function (g) { return g.itens; }));
    gs.forEach(function (g) {
      var t = lista.appendChild(tituloDoGrupo(g)), on = aberto(g.nome);
      g.itens.forEach(function (o) { o.lin.hidden = !on; lista.appendChild(o.lin); });
      if (g.nome === foco) t.focus({ preventScroll: true });
    });
  }
  function vizinhas(o) { return agrupado() ? visiveis.filter(function (x) { return grupoDe(x) === grupoDe(o); }) : visiveis; }

  function filtrar() {
    if (campo("q") !== buscaDe) { buscaDe = campo("q"); fechadosNaBusca = {}; }
    var termos = semAcento(campo("q")).split(/\s+/).filter(Boolean), raio = +campo("raio"), modo = campo("modo"), lcc = campo("lcc"),
        tipo = campo("tipo"), ordem = campo("ordem");
    var aqui = L.filter(function (o) { return o.lugar === ver; });
    function serve(o) {
      return termos.every(function (t) { return o.busca.indexOf(t) >= 0; }) && (!raio || o.km === null || o.km <= raio) &&
        (!modo || o.modo === modo) && (!lcc || o.lcc === lcc);
    }
    var antesDoTipo = aqui.filter(serve);
    form.querySelectorAll("[data-conta]").forEach(function (i) {
      var t = i.dataset.conta;
      i.textContent = antesDoTipo.filter(function (o) { return !t || o.tipo === t; }).length;
    });
    function doTipo(o) { return !tipo || o.tipo === tipo; }
    var naOrdem = comparar(ordem);
    visiveis = antesDoTipo.filter(doTipo).sort(naOrdem);
    descartadas = ver === "radar" ? L.filter(function (o) { return o.lugar === "descartadas" && serve(o) && doTipo(o); }).sort(naOrdem) : [];
    L.forEach(function (o) { o.lin.hidden = true; });
    descartadas.forEach(function (o) { o.lin.hidden = false; document.getElementById("lista-fora").appendChild(o.lin); });
    document.getElementById("fora").hidden = !descartadas.length;
    document.querySelector("#fora i").textContent = descartadas.length;
    pintarFora();
    pintarLista();
    document.getElementById("vazio").hidden = visiveis.length > 0 || (ver !== "radar" && !aqui.length);
    document.getElementById("sem-selecionadas").hidden = ver !== "selecionadas" || aqui.length > 0;
    paineis();
    document.getElementById("cab").hidden = !visiveis.length;
    titulos(ordem);
    var mes = visiveis.reduce(function (s, o) { return s + o.mes; }, 0);
    var soma = visiveis.reduce(function (s, o) { return s + o.valor; }, 0), semana = visiveis.filter(function (o) { return o.seg < 7 * 86400; }).length;
    document.getElementById("soma").textContent = !visiveis.length ? "" :
      visiveis.length + (ver === "radar" ? " aberta" : " selecionada") + (visiveis.length === 1 ? "" : "s") + (soma ? ", " + curto(soma) + " somados" : "") + (mes && ver === "selecionadas" ? ", " + reais(mes) + " por mês se ganharmos " + (visiveis.length === 1 ? "" : "todas") : "").trimEnd() +
      (semana ? ". " + semana + (semana === 1 ? " fecha" : " fecham") + " em 7 dias." : ".");
    var n = (raio ? 1 : 0) + (modo ? 1 : 0) + (lcc ? 1 : 0), marca = document.getElementById("n-filtros");
    marca.hidden = !n; marca.textContent = n;
    if (sel && visiveis.concat(descartadas).indexOf(sel) < 0) escolher(null);
    endereco();
    agrupar();
    desenhar();
  }

  function endereco() {
    var p = new URLSearchParams();
    ["q", "tipo", "ordem", "modo", "lcc"].forEach(function (k) { var v = campo(k); if (v && !(k === "ordem" && v === "prazo")) p.set(k, v); });
    if (campo("raio") !== raioInicial) p.set("raio", campo("raio"));
    if (ver !== "radar") p.set("ver", ver);
    if (sel) p.set("c", sel.id);
    history.replaceState(null, "", p.toString() ? "?" + p : location.pathname);
  }
  // o raio padrão vem dos Ajustes; só vai para o endereço quando é outro
  var raioInicial = new URLSearchParams(location.search).has("raio") ? null : campo("raio");

  function limpar() {
    form.elements.q.value = "";
    form.querySelector('[name=tipo][value=""]').checked = true;
    [["modo", ""], ["raio", "0"], ["lcc", ""]].forEach(function (x) {
      form.elements[x[0]].value = x[1];
      form.elements[x[0]].dispatchEvent(new Event("atualizar"));
    });
    filtrar();
  }

  /* ---------- selecionar e descartar ---------- */
  function quantas(lugar) { return L.filter(function (o) { return o.lugar === lugar; }).length; }
  function paineis() {
    document.querySelectorAll(".linha [data-ver]").forEach(function (a) {
      var on = a.dataset.ver === ver;
      a.classList.toggle("on", on);
      if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
    });
    document.getElementById("n-selecionadas").textContent = quantas("selecionadas") || "";
    palco.dataset.ver = ver;
    document.getElementById("rodape-lista").hidden = ver === "radar";
  }
  function primeiraAVista() {   // a que a ficha abre sozinha; nos grupos por categoria, nenhuma
    return ver === "radar" && !junto ? null : visiveis.find(function (o) { return !agrupado() || aberto(grupoDe(o)); });
  }
  function abrirPainel(qual) {
    ver = qual;
    filtrar();
    if (!sel && !celular.matches && primeiraAVista()) escolher(primeiraAVista());
    painel.scrollTop = 0;
  }

  var aviso = document.getElementById("aviso"), somir = 0, desfazer = null;
  function avisar(texto, volta) {
    clearTimeout(somir);
    aviso.firstElementChild.textContent = texto;
    aviso.lastElementChild.hidden = !volta;
    desfazer = volta;
    aviso.hidden = false;
    somir = setTimeout(function () { aviso.hidden = true; }, 9000);
  }
  aviso.lastElementChild.addEventListener("click", function () {
    aviso.hidden = true;
    if (desfazer) desfazer();
  });
  /* O X pergunta o motivo. Os já usados viram botões, do mais usado para o menos. */
  var caixa_m = document.getElementById("motivos"), prontos = caixa_m.querySelector(".prontos"), descartando = null, dono = null,
      usados = JSON.parse(caixa_m.dataset.usados).map(function (m) { return { t: m[0], n: m[1] }; });
  function chave(t) { return semAcento(t).replace(/\s+/g, " ").trim(); }
  function motivoIgual(t) {
    t = t.replace(/\s+/g, " ").trim();
    var u = usados.find(function (m) { return chave(m.t) === chave(t); });
    return u ? u.t : t.charAt(0).toUpperCase() + t.slice(1);
  }
  function contar(t, quanto) {
    if (!t) return;
    var u = usados.find(function (m) { return m.t === t; });
    if (!u) usados.push(u = { t: t, n: 0 });
    u.n = Math.max(0, u.n + quanto);
  }
  function perguntar(o, botao) {
    descartando = o; dono = botao;
    var lido = document.getElementById("m-edital");
    lido.hidden = !o.impede;
    lido.textContent = "O que impede: " + o.impede.charAt(0).toLowerCase() + o.impede.slice(1) + ".";
    prontos.textContent = "";
    usados.slice().sort(function (a, b) { return b.n - a.n; }).slice(0, 8).forEach(function (m) {
      var b = document.createElement("button");
      b.type = "button"; b.textContent = m.t;
      b.setAttribute("aria-pressed", o.lugar === "descartadas" && o.motivo === m.t ? "true" : "false");
      b.addEventListener("click", function () { responder(m.t); });
      prontos.appendChild(b);
    });
    caixa_m.reset();
    caixa_m.querySelector(".outro button").textContent = o.lugar === "descartadas" ? "Salvar" : "Descartar";
    caixa_m.hidden = false;
    var r = botao.getBoundingClientRect(), w = caixa_m.offsetWidth, h = caixa_m.offsetHeight;
    caixa_m.style.left = Math.max(12, Math.min(r.right - w, innerWidth - w - 12)) + "px";
    caixa_m.style.top = Math.max(12, r.bottom + 6 + h > innerHeight - 12 ? r.top - h - 6 : r.bottom + 6) + "px";
    (celular.matches ? prontos.firstElementChild : caixa_m.elements.outro).focus({ preventScroll: true });   // no celular não abre o teclado à toa
  }
  function fecharMotivos(foco) {
    if (caixa_m.hidden) return;
    caixa_m.hidden = true;
    if (foco && dono) dono.focus();
  }
  function responder(t) {
    fecharMotivos();
    levar(descartando, "descartadas", motivoIgual(t));
  }
  caixa_m.addEventListener("submit", function (ev) { ev.preventDefault(); responder(caixa_m.elements.outro.value); });
  document.addEventListener("pointerdown", function (ev) { if (!caixa_m.contains(ev.target)) fecharMotivos(); });
  painel.addEventListener("scroll", function () { fecharMotivos(); });
  addEventListener("resize", function () { if (!celular.matches) fecharMotivos(); });

  // a linha some na hora; se o servidor não gravar, ela volta e a tela avisa
  function levar(o, lugar, motivo, quieto) {
    var de = o.lugar, antes = o.motivo;
    motivo = lugar === "descartadas" ? motivo || "" : "";
    if (de === lugar && antes === motivo) return;
    colocar(o, lugar, motivo);
    aviso.hidden = true;
    (o.fila = (o.fila || Promise.resolve()).then(function () {   // um pedido por vez: desfazer rápido não chega antes
      return fetch("/compra/" + o.id + "/lugar", { method: "POST", credentials: "same-origin", keepalive: true, body: new URLSearchParams({ lugar: lugar, motivo: motivo }) });
    }).then(function (r) { if (!r.ok) throw new Error(r.status); }).catch(function () {
      if (o.lugar === lugar && o.motivo === motivo) colocar(o, de, antes);
      avisar("Não deu para salvar. Tente de novo.");
    }));
    if (!quieto) avisar(lugar === "selecionadas" ? "Foi para Selecionadas." + (o.impede ? " Atenção, isto impede a LCC: " + o.impede.charAt(0).toLowerCase() + o.impede.slice(1) + "." : "") : lugar === "descartadas" ? (de === lugar ? "Motivo trocado." : "Foi para Descartadas, no fim da lista.") : "Voltou ao radar.",
      function () { levar(o, de, antes, true); });
  }
  function colocar(o, lugar, motivo) {
    var i = vizinhas(o).indexOf(o), era = sel === o, perto;
    contar(o.motivo, -1); contar(motivo, 1);
    o.lugar = lugar; o.motivo = motivo;
    marcar(o);
    filtrar();
    naFicha();
    // no computador a ficha passa para a próxima da lista; no celular ela fecha
    perto = vizinhas(o);   // com grupos, a próxima é do mesmo grupo
    if (era && i >= 0 && perto.length && !celular.matches && visiveis.indexOf(o) < 0) escolher(perto[Math.min(i, perto.length - 1)]);
    else if (era && i >= 0 && visiveis.indexOf(o) < 0) escolher(null);
  }
  function marcar(o) {
    var fora = o.lugar === "descartadas", x = o.lin.querySelector(".tirar"), m = o.lin.querySelector(".motivo");
    o.lin.querySelector("input").checked = o.lugar === "selecionadas";
    o.lin.classList.toggle("fora", fora);
    x.textContent = fora ? "\u21BA" : "\u00D7";
    x.title = fora ? "Voltar ao radar" : "Descartar";
    x.setAttribute("aria-label", x.title + ": " + o.titulo + ", " + o.quem);
    m.hidden = !fora;
    m.textContent = o.motivo || "Pôr o motivo";
  }
  function naFicha() {   // os botões e o motivo no quadro da direita seguem o lugar da licitação aberta
    if (!sel) return;
    ficha.dataset.em = sel.lugar;
    var p = corpo.querySelector(".f-motivo");
    if (!p) return;
    p.hidden = sel.lugar !== "descartadas";
    p.textContent = "Descartada" + (sel.motivo ? ": " + sel.motivo : "");
  }

  /* ---------- ficha ---------- */
  var guardadas = {};
  function buscarFicha(id) {
    if (!guardadas[id]) {
      guardadas[id] = fetch("/ficha?c=" + encodeURIComponent(id), { credentials: "same-origin" }).then(function (r) {
        if (!r.ok) throw new Error(r.status);
        return r.text();
      });
      guardadas[id].catch(function () { delete guardadas[id]; });
    }
    return guardadas[id];
  }

  function escolher(o, deOnde) {
    sel = o;
    L.forEach(function (x) { x.el.classList.toggle("on", x === o); x.el.setAttribute("aria-pressed", x === o ? "true" : "false"); });
    var abria = ficha.hidden;
    ficha.hidden = !o;
    document.body.classList.toggle("com-ficha", !!o);
    if (o) {
      if (deOnde !== "lista" && agrupado() && o.lugar === ver && !aberto(grupoDe(o))) { abrir(grupoDe(o), true); pintarLista(); }
      if (deOnde !== "lista" && o.lugar === "descartadas" && !aberto(FORA)) { abrir(FORA, true); pintarFora(); }
      ficha.dataset.em = o.lugar;
      var espera = setTimeout(function () { corpo.innerHTML = '<p class="muted">Abrindo…</p>'; }, 150);
      buscarFicha(o.id).then(function (html) {
        clearTimeout(espera);
        if (sel === o) { corpo.innerHTML = html; ficha.scrollTop = 0; naFicha(); }
      }, function () {
        clearTimeout(espera);
        if (sel !== o) return;
        corpo.textContent = "Não deu para carregar os detalhes. ";
        var a = document.createElement("a");
        a.href = "/compra/" + o.id; a.textContent = "Abrir a página da licitação";
        corpo.appendChild(a);
      });
      if (deOnde !== "lista") o.el.scrollIntoView({ block: "nearest" });
    }
    endereco();
    if (abria !== !o) enquadrar();
    desenhar();
  }

  /* ---------- mapa ---------- */
  var camada = document.createElementNS(NS, "g"), hastes = document.createElementNS(NS, "g"), municipios = {};
  function traco(d, classe, pai) {
    var p = document.createElementNS(NS, "path");
    p.setAttribute("d", d); p.setAttribute("class", classe);
    return pai.appendChild(p);
  }
  function montarMapa() {
    var marcados = Object.keys(window.MAPAS || {});
    Object.keys(window.MAPA_BRASIL).forEach(function (uf) { if (marcados.indexOf(uf) < 0) traco(window.MAPA_BRASIL[uf], "viz", camada); });
    marcados.forEach(function (uf) {
      var c = window.MAPAS[uf].caixa;
      caixa = caixa ? [Math.min(caixa[0], c[0]), Math.min(caixa[1], c[1]), Math.max(caixa[2], c[2]), Math.max(caixa[3], c[3])] : c;
      traco(window.MAPAS[uf].contorno, "borda", camada);
    });
    marcados.forEach(function (uf) {
      var m = window.MAPAS[uf].municipios;
      Object.keys(m).forEach(function (k) { municipios[k] = traco(m[k], "terra", camada); });
    });
    if (marcados.length > 1) marcados.forEach(function (uf) { traco(window.MAPAS[uf].contorno, "divisa", camada); });
    svg.appendChild(camada); svg.appendChild(hastes);
  }

  var z = 1, tx = 0, ty = 0, zMin = 0.25, zInteiro = 1;   // posição na tela = ponto do mapa * z + (tx, ty)
  function livre() {   // pedaço do mapa que não está embaixo dos painéis
    var r = mapa.getBoundingClientRect(), l = 16, t = 16, rr = r.width - 16, b = r.height - 16;
    if (!celular.matches) {
      t = document.querySelector(".cima").getBoundingClientRect().bottom - r.top + 8;
      if (painel.offsetParent) l = painel.getBoundingClientRect().right - r.left + 16;
      if (!ficha.hidden) rr = ficha.getBoundingClientRect().left - r.left - 16;
    }
    return { l: l, t: t, r: rr, b: b };
  }
  function enquadrar() {
    var a = livre(), larg = Math.max(80, a.r - a.l), alt = Math.max(80, a.b - a.t);
    var w = caixa[2] - caixa[0], h = caixa[3] - caixa[1];
    z = Math.min(larg / w, alt / h) * 0.95;
    zMin = z / 3; zInteiro = z;
    tx = a.l + (larg - w * z) / 2 - caixa[0] * z;
    ty = a.t + (alt - h * z) / 2 - caixa[1] * z;
  }
  function aproximar(f, px, py) {
    var novo = Math.max(zMin, Math.min(9, z * f));
    tx = px - (px - tx) * novo / z; ty = py - (py - ty) * novo / z; z = novo;
    desenhar();
  }

  function agrupar() {   // um pino por órgão; várias licitações do mesmo órgão dividem o pino
    var por = {};
    grupos = [];
    visiveis.forEach(function (o) {
      if (o.x === null) return;
      var k = o.ibge + "|" + o.quem;
      if (!por[k]) grupos.push(por[k] = { quem: o.quem, ibge: o.ibge, x: o.x, y: o.y, itens: [] });
      por[k].itens.push(o);
    });
    pinos.textContent = "";
    var pontos = {};
    grupos.forEach(function (g) {
      g.itens.sort(function (a, b) { return a.seg - b.seg; });
      var urg = g.itens[0].seg < URGENTE;
      if (!pontos[g.ibge]) {   // o ponto é da cidade: órgãos da mesma cidade saem do mesmo ponto
        var p = pontos[g.ibge] = document.createElement("span");
        p.className = "ponto-mapa";
        p.dataset.ibge = g.ibge;
        pinos.appendChild(p);
      }
      if (urg) pontos[g.ibge].classList.add("urg");
      if (g.itens[0].seg < CHAMANDO) pontos[g.ibge].classList.add("chama");
      g.ponto = pontos[g.ibge];
      var b = g.tag = document.createElement("button");
      b.type = "button"; b.className = "tag" + (urg ? " urg" : "");
      var n = document.createElement("b"), i = document.createElement("span");
      n.textContent = g.quem;
      i.textContent = (g.itens.length > 1 ? g.itens.length + " licitações" : curto(g.itens[0].valor)) + ", " + g.itens[0].falta;
      b.appendChild(n); b.appendChild(i);
      b.addEventListener("click", function () {
        var k = g.itens.indexOf(sel);
        escolher(g.itens[(k + 1) % g.itens.length], "mapa");
      });
      pinos.appendChild(b);
      g.w = b.offsetWidth; g.h = b.offsetHeight;
    });
    Object.keys(municipios).forEach(function (k) { municipios[k].classList.toggle("alvo", !!pontos[k]); });
  }

  function cruza(a, b, f) { return a.x < b.x + b.w + f && b.x < a.x + a.w + f && a.y < b.y + b.h + f && b.y < a.y + a.h + f; }
  function segCruza(p, q, r) {   // a haste passa por cima de uma etiqueta?
    for (var i = 1; i < 12; i++) {
      var x = p.x + (q.x - p.x) * i / 12, y = p.y + (q.y - p.y) * i / 12;
      if (x > r.x && x < r.x + r.w && y > r.y && y < r.y + r.h) return true;
    }
    return false;
  }

  function ocupado(el) {
    var r = el.getBoundingClientRect(), m = mapa.getBoundingClientRect();
    return { x: r.left - m.left, y: r.top - m.top, w: r.width, h: r.height };
  }

  /* Nomes: de longe ou com pino demais na tela ficam só os pontos; ao aproximar, os nomes aparecem. O botão força mostrar
     ou ocultar; quando a escolha volta a ser igual ao automático, o automático reassume. */
  var MUITOS = 25, olhado = null, forcado = null, botaoNomes = document.getElementById("nomes");
  try { forcado = localStorage.getItem("radar-nomes"); } catch (e) {}
  function nomesAuto(a) {
    return z > zInteiro * 0.8 && grupos.filter(function (g) {
      var x = g.x * z + tx, y = g.y * z + ty;
      return x > a.l && x < a.r && y > a.t && y < a.b;
    }).length <= MUITOS;
  }
  function comNomes(a) { return forcado ? forcado === "sim" : nomesAuto(a); }
  botaoNomes.addEventListener("click", function () {
    var a = livre(), quer = !comNomes(a);
    forcado = quer === nomesAuto(a) ? null : quer ? "sim" : "nao";
    try { if (forcado) localStorage.setItem("radar-nomes", forcado); else localStorage.removeItem("radar-nomes"); } catch (e) {}
    desenhar();
  });
  pinos.addEventListener("pointerover", function (ev) { olhar(ev, true); });
  pinos.addEventListener("pointerout", function (ev) { olhar(ev, false); });
  function olhar(ev, sim) {   // passar o mouse no ponto mostra o nome dele
    var p = ev.target.closest(".ponto-mapa");
    if (!p || ev.pointerType !== "mouse") return;
    olhado = sim ? p.dataset.ibge : null;
    desenhar();
  }
  pinos.addEventListener("click", function (ev) {   // clicar no ponto abre a licitação; de novo, a próxima da mesma cidade
    var p = ev.target.closest(".ponto-mapa");
    if (!p) return;
    var da = [];
    grupos.forEach(function (g) { if (g.ibge === p.dataset.ibge) da = da.concat(g.itens); });
    escolher(da[(da.indexOf(sel) + 1) % da.length], "mapa");
  });

  var pedido = 0;
  function desenhar() { if (!pedido) pedido = requestAnimationFrame(function () { pedido = 0; pintar(); }); }
  function pintar() {
    if (!mapa.offsetWidth) return;
    camada.setAttribute("transform", "translate(" + tx + " " + ty + ") scale(" + z + ")");
    hastes.textContent = "";
    var a = livre(), postas = [ocupado(document.querySelector('.controles'))], linhas = [], cidades = [], nomes = comNomes(a);
    botaoNomes.textContent = nomes ? "Ocultar nomes" : "Mostrar nomes";
    grupos.forEach(function (g) {
      g.px = g.x * z + tx; g.py = g.y * z + ty; g.on = g.itens.indexOf(sel) >= 0;
      g.mostra = nomes || g.on || g.ibge === olhado;
      g.ponto.style.transform = "translate(" + g.px + "px," + g.py + "px)";
      cidades.push({ x: g.px - 10, y: g.py - 10, w: 20, h: 20, de: g.ibge });
    });
    Object.keys(municipios).forEach(function (k) { municipios[k].classList.toggle("on", !!sel && sel.ibge === k); });
    // com muitos pinos, haste comprida vira emaranhado: quem não acha lugar perto fica só com o ponto (aparece ao aproximar)
    var dists = grupos.length > 14 ? [18, 40, 66, 96] : [18, 40, 66, 96, 130, 170, 215];
    // quem está escolhido e quem fecha antes escolhe lugar primeiro
    grupos.slice().sort(function (p, q) { return q.on - p.on || p.itens[0].seg - q.itens[0].seg; }).forEach(function (g) {
      var melhor = null;
      var dentro = g.mostra && g.px > a.l - 30 && g.px < a.r + 30 && g.py > a.t - 30 && g.py < a.b + 30;
      // a escolhida aparece sempre: sem lugar limpo, pode cobrir outra cidade
      for (var folga = 0; dentro && !melhor && folga < (g.on ? 2 : 1); folga++) dists.forEach(function (d) {
        if (melhor && melhor.nota < d) return;
        for (var i = 0; i < 16; i++) {
          var ang = i * Math.PI / 8, cx = Math.cos(ang), cy = Math.sin(ang);
          var e = { x: g.px + cx * d, y: g.py + cy * d };   // ponta da haste; a etiqueta cresce para fora
          var r = { x: e.x + (cx > 0.3 ? 0 : cx < -0.3 ? -g.w : -g.w / 2), y: e.y + (cy > 0.3 ? 0 : cy < -0.3 ? -g.h : -g.h / 2), w: g.w, h: g.h };
          if (folga) r.x = Math.max(a.l, Math.min(a.r - r.w, r.x));
          if (r.x < a.l || r.y < a.t || r.x + r.w > a.r || r.y + r.h > a.b) continue;
          if (postas.some(function (p) { return cruza(r, p, 6); }) || (!folga && cidades.some(function (c) { return cruza(r, c, 2); }))) continue;
          if (postas.some(function (p) { return segCruza({ x: g.px, y: g.py }, e, p); }) || linhas.some(function (l) { return segCruza(l.p, l.q, r); })) continue;
          var nota = d + (Math.abs(cy) > 0.95 ? 4 : 0) + (cy > 0.3 ? 3 : 0);
          if (!melhor || nota < melhor.nota) melhor = { nota: nota, r: r, e: e };
        }
      });
      g.tag.classList.toggle("on", g.on);
      g.tag.hidden = !melhor;
      if (!melhor) return;
      postas.push(melhor.r);
      linhas.push({ p: { x: g.px, y: g.py }, q: melhor.e });
      g.tag.style.transform = "translate(" + Math.round(melhor.r.x) + "px," + Math.round(melhor.r.y) + "px)";
      var ln = document.createElementNS(NS, "line");
      ln.setAttribute("x1", g.px); ln.setAttribute("y1", g.py); ln.setAttribute("x2", melhor.e.x); ln.setAttribute("y2", melhor.e.y);
      hastes.appendChild(ln);
    });
  }

  /* ---------- estados ---------- */
  var fEst = document.getElementById("form-estados"), marcas = Array.prototype.slice.call(fEst.querySelectorAll("[name=uf]")),
      inicio = marcas.filter(function (i) { return i.defaultChecked; }).map(function (i) { return i.value; }).join(" ");
  function marcados() { return marcas.filter(function (i) { return i.checked; }).map(function (i) { return i.value; }); }
  function estados() {
    var m = marcados(), b = document.getElementById("mostrar-ufs");
    b.disabled = !m.length || m.join(" ") === inicio;
    b.textContent = !m.length ? "Marque pelo menos um" : m.length === 1 ? "Mostrar 1 estado" : "Mostrar " + m.length + " estados";
    fEst.querySelectorAll("[data-ufs]").forEach(function (a) {
      a.setAttribute("aria-pressed", a.dataset.ufs.split(" ").sort().join() === m.slice().sort().join() ? "true" : "false");
    });
  }
  fEst.addEventListener("change", estados);
  fEst.addEventListener("click", function (ev) {
    var a = ev.target.closest("[data-ufs]");
    if (!a) return;
    marcas.forEach(function (i) { i.checked = a.dataset.ufs.split(" ").indexOf(i.value) >= 0; });
    estados();
  });
  estados();

  /* ---------- ligações ---------- */
  function vista(v) {
    palco.dataset.vista = v;
    try { localStorage.setItem("radar-vista", v); } catch (e) {}
    enquadrar(); desenhar();
  }

  montarMapa();
  L.forEach(marcar);
  function daLinha(el) { var n = el.closest(".lin"); return L.find(function (o) { return o.lin === n; }); }
  painel.addEventListener("change", function (ev) {
    if (ev.target.closest(".lin")) levar(daLinha(ev.target), ev.target.checked ? "selecionadas" : "radar");
  });
  painel.addEventListener("click", function (ev) {
    var b = ev.target.closest(".tirar, .motivo"), o = b && daLinha(b);
    if (!o) return;
    if (o.lugar === "descartadas" && b.matches(".tirar")) levar(o, "radar");
    else perguntar(o, b);
  });
  corpo.addEventListener("click", function (ev) {
    var b = ev.target.closest("[data-lugar]");
    if (!b || !sel) return;
    if (b.dataset.lugar === "descartadas") perguntar(sel, b); else levar(sel, b.dataset.lugar);
  });
  corpo.addEventListener("change", function (ev) {   // pendência resolvida: a licitação muda de seção na hora
    var c = ev.target.closest(".f-pend input"), o = sel;
    if (!c || !o) return;
    c.disabled = true;
    fetch("/compra/" + o.id + "/pendencia", { method: "POST", credentials: "same-origin", body: new URLSearchParams({ texto: c.value, feita: c.checked ? "sim" : "" }) }).then(function (r) {
      if (!r.ok) throw new Error(r.status);
      return r.json();
    }).then(function (d) {
      var mudou = o.secao !== d.secao, s = o.lin.querySelector(".sit");
      o.secao = d.secao; s.textContent = s.title = d.linha;
      var ob = o.lin.querySelector(".obra");
      ob.className = "sit obra o-" + d.obra; ob.textContent = d.obra_txt; ob.hidden = d.obra === "nada";
      delete guardadas[o.id];
      if (o.lugar === "selecionadas" && mudou) { avisar("Foi para " + nomeDaSecao[d.secao] + "."); filtrar(); }
      if (sel === o) return buscarFicha(o.id).then(function (html) { if (sel === o) { corpo.innerHTML = html; naFicha(); } });
    }).catch(function () {
      c.checked = !c.checked; c.disabled = false;
      avisar("Não deu para salvar. Tente de novo.");
    });
  });
  // Oportunidades e Selecionadas são a mesma tela: troca sem recarregar
  document.querySelector(".linha").addEventListener("click", function (ev) {
    var a = ev.target.closest("[data-ver]");
    if (!a || ev.ctrlKey || ev.metaKey || ev.shiftKey) return;
    ev.preventDefault();
    abrirPainel(a.dataset.ver);
  });
  document.getElementById("cab").addEventListener("click", function (ev) {   // clicar no título da coluna ordena por ela; de novo, inverte
    var b = ev.target.closest("[data-ordem]"), s = form.elements.ordem;
    if (!b) return;
    s.value = s.value === b.dataset.ordem ? "-" + b.dataset.ordem : b.dataset.ordem;
    s.dispatchEvent(new Event("change", { bubbles: true }));
  });
  lista.addEventListener("click", function (ev) {
    var b = ev.target.closest(".grp");
    if (!b) return;
    abrir(b.dataset.grupo, b.getAttribute("aria-expanded") !== "true");
    pintarLista();
  });
  abreFora.addEventListener("click", function () {
    abrir(FORA, !aberto(FORA));
    pintarFora();
  });
  juntar.addEventListener("click", function () {
    junto = !junto;
    try { localStorage.setItem("radar-junto", junto ? "sim" : "nao"); } catch (e) {}
    filtrar();
    painel.scrollTop = 0;
  });
  document.getElementById("voltar-radar").addEventListener("click", function () { abrirPainel("radar"); });
  painel.addEventListener("click", function (ev) {
    var b = ev.target.closest(".car");
    if (b) escolher(L.find(function (o) { return o.el === b; }), "lista");
  });
  painel.addEventListener("pointerover", function (ev) {   // adianta a ficha de quem está embaixo do mouse
    var b = ev.target.closest(".car");
    if (b && ev.pointerType === "mouse") buscarFicha(b.dataset.id);
  });
  ficha.querySelector(".fechar").addEventListener("click", function () { var o = sel; escolher(null); if (o) o.el.focus(); });
  document.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape" && !caixa_m.hidden) { fecharMotivos(true); return; }
    if (ev.key === "Escape" && sel && !document.querySelector(".dd-lista, details.solto[open]")) escolher(null);
  }, true);
  form.addEventListener("input", function (ev) { if (ev.target.name === "q") filtrar(); });
  form.addEventListener("change", filtrar);
  form.addEventListener("submit", function (ev) { ev.preventDefault(); });
  document.getElementById("limpar").addEventListener("click", limpar);
  document.getElementById("limpar2").addEventListener("click", limpar);
  document.querySelectorAll("[name=vista]").forEach(function (r) { r.addEventListener("change", function () { vista(r.value); }); });
  document.querySelectorAll("[data-zoom]").forEach(function (b) {
    b.addEventListener("click", function () { var a = livre(); aproximar(+b.dataset.zoom, (a.l + a.r) / 2, (a.t + a.b) / 2); });
  });
  mapa.addEventListener("wheel", function (ev) {
    ev.preventDefault();
    var r = mapa.getBoundingClientRect();
    aproximar(Math.exp(-ev.deltaY * (ev.deltaMode ? 0.05 : 0.0016)), ev.clientX - r.left, ev.clientY - r.top);
  }, { passive: false });
  var arrasto = null;
  mapa.addEventListener("pointerdown", function (ev) {
    if (ev.pointerType !== "mouse" || ev.button || ev.target.closest("button,.ponto-mapa")) return;
    arrasto = { x: ev.clientX - tx, y: ev.clientY - ty };
    mapa.setPointerCapture(ev.pointerId);
    mapa.classList.add("puxando");
  });
  mapa.addEventListener("pointermove", function (ev) {
    if (!arrasto) return;
    tx = ev.clientX - arrasto.x; ty = ev.clientY - arrasto.y;
    desenhar();
  });
  ["pointerup", "pointercancel"].forEach(function (e) {
    mapa.addEventListener(e, function () { arrasto = null; mapa.classList.remove("puxando"); });
  });
  // os quadros começam logo abaixo da barra, tenha ela a altura que tiver
  var barra = document.querySelector(".cima");
  function altura() { document.body.style.setProperty("--topo", barra.offsetHeight + "px"); }
  altura();
  // "Descartadas" para logo abaixo dos títulos das colunas, que ocupam uma ou duas linhas
  var cab = document.getElementById("cab");
  new ResizeObserver(function () { painel.style.setProperty("--cab", cab.offsetHeight + "px"); }).observe(cab);
  addEventListener("resize", function () { altura(); enquadrar(); desenhar(); });

  var v = "dois";
  try { v = localStorage.getItem("radar-vista") || v; } catch (e) {}
  var radio = document.querySelector('[name=vista][value="' + v + '"]');
  if (radio) radio.checked = true; else v = "dois";
  palco.dataset.vista = v;
  var pedida = palco.dataset.sel;
  filtrar();
  var primeira = pedida ? visiveis.concat(descartadas).find(function (o) { return o.id === pedida; }) : celular.matches ? null : primeiraAVista();
  if (primeira) escolher(primeira);
  enquadrar(); desenhar();
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(function () { altura(); agrupar(); enquadrar(); desenhar(); });
})();
