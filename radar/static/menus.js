/* Menus com o mesmo desenho dos botões.
   1. Todo <select> vira um botão em pílula com uma lista arredondada. O select continua na página, escondido:
      é ele que vai no formulário e que dispara o "change".
   2. Os quadros <details class="solto"> (Menu, Filtros) fecham ao clicar fora ou apertar Esc. */
(function () {
  var aberta = null;   // {select, botao, lista, rotulos}

  function fechar(foco) {
    if (!aberta) return;
    aberta.lista.remove();
    aberta.botao.setAttribute("aria-expanded", "false");
    if (foco) aberta.botao.focus();
    aberta = null;
  }

  function escolher(sel, i) {
    fechar(true);
    if (sel.selectedIndex === i) return;
    sel.selectedIndex = i;
    sel.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function abrir(sel, botao) {
    fechar();
    var lista = document.createElement("div");
    lista.className = "dd-lista";
    lista.setAttribute("role", "listbox");
    lista.setAttribute("aria-label", botao.getAttribute("aria-label") || "");
    Array.prototype.forEach.call(sel.options, function (o, i) {
      if (o.hidden) return;
      var b = document.createElement("button");
      b.type = "button";
      b.setAttribute("role", "option");
      b.setAttribute("aria-selected", i === sel.selectedIndex ? "true" : "false");
      b.disabled = o.disabled;
      b.textContent = o.textContent;
      b.addEventListener("click", function () { escolher(sel, i); });
      lista.appendChild(b);
    });
    document.body.appendChild(lista);
    var r = botao.getBoundingClientRect(), alto = lista.offsetHeight;
    lista.style.minWidth = r.width + "px";
    lista.style.left = Math.max(8, Math.min(r.left, innerWidth - Math.max(lista.offsetWidth, r.width) - 8)) + "px";
    var abaixo = innerHeight - r.bottom - 14, acima = r.top - 14;
    if (alto > abaixo && acima > abaixo) {
      lista.style.maxHeight = acima + "px";
      lista.style.top = Math.max(8, r.top - 6 - Math.min(alto, acima)) + "px";
    } else {
      lista.style.maxHeight = abaixo + "px";
      lista.style.top = r.bottom + 6 + "px";
    }
    botao.setAttribute("aria-expanded", "true");
    aberta = { select: sel, botao: botao, lista: lista, rotulos: Array.prototype.slice.call(sel.labels || []) };
    var atual = lista.querySelector('[aria-selected="true"]') || lista.querySelector("button");
    if (atual) atual.focus();
    lista.addEventListener("keydown", function (ev) {
      var ops = Array.prototype.slice.call(lista.querySelectorAll("button:not(:disabled)")), i = ops.indexOf(document.activeElement);
      var vai = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: ops.length - 1 }[ev.key];
      if (vai !== undefined) { ev.preventDefault(); ops[Math.max(0, Math.min(ops.length - 1, vai))].focus(); }
      else if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); fechar(true); }
      else if (ev.key === "Tab") fechar(true);
      else if (ev.key.length === 1 && ev.key !== " ") {   // digitar a primeira letra pula para a opção
        var achou = ops.slice(i + 1).concat(ops).find(function (b) { return b.textContent.trim().toLowerCase().indexOf(ev.key.toLowerCase()) === 0; });
        if (achou) achou.focus();
      }
    });
  }

  function vestir(sel) {
    if (sel.multiple || sel.dataset.vestido) return;
    sel.dataset.vestido = "1";
    var rotulo = sel.getAttribute("aria-label"), rotulos = Array.prototype.slice.call(sel.labels || []);
    if (!rotulo && rotulos[0]) {
      rotulo = Array.prototype.map.call(rotulos[0].childNodes, function (n) { return n.nodeType === 3 ? n.textContent : ""; }).join(" ").trim();
    }
    var botao = document.createElement("button");
    botao.type = "button";
    botao.className = "dd";
    botao.setAttribute("aria-haspopup", "listbox");
    botao.setAttribute("aria-expanded", "false");
    function mostrar() {
      var o = sel.options[sel.selectedIndex];
      botao.textContent = o ? o.textContent.trim() : "";
      botao.setAttribute("aria-label", (rotulo ? rotulo + ": " : "") + botao.textContent);
      botao.disabled = sel.disabled;
    }
    mostrar();
    sel.addEventListener("change", mostrar);
    sel.addEventListener("atualizar", mostrar);
    if (sel.form) sel.form.addEventListener("reset", function () { setTimeout(mostrar); });
    sel.classList.add("dd-nativo");
    sel.insertAdjacentElement("afterend", botao);
    function alternar(ev) {
      ev.preventDefault();
      if (aberta && aberta.select === sel) fechar(true); else if (!botao.disabled) abrir(sel, botao);
    }
    botao.addEventListener("click", alternar);
    // clicar no título do campo abre a lista arredondada; sem isto o navegador abriria a dele, reta
    rotulos.forEach(function (l) {
      l.addEventListener("click", function (ev) { if (!botao.contains(ev.target)) alternar(ev); });
    });
    botao.addEventListener("keydown", function (ev) {
      if (ev.key === "ArrowDown" || ev.key === "ArrowUp") { ev.preventDefault(); abrir(sel, botao); }
    });
  }

  document.querySelectorAll("select").forEach(vestir);

  // no celular a linha de páginas rola de lado: a página em que você está fica à vista
  var linha = document.querySelector(".linha"), atual = linha && linha.querySelector(".on");
  if (atual) linha.scrollLeft = atual.offsetLeft - (linha.clientWidth - atual.offsetWidth) / 2;

  document.addEventListener("pointerdown", function (ev) {
    var naLista = aberta && (aberta.lista.contains(ev.target) || aberta.botao.contains(ev.target) || aberta.rotulos.some(function (l) { return l.contains(ev.target); }));
    if (naLista) return;
    fechar();
    document.querySelectorAll("details.solto[open]").forEach(function (d) { if (!d.contains(ev.target)) d.open = false; });
  });
  document.addEventListener("keydown", function (ev) {
    if (ev.key !== "Escape") return;
    document.querySelectorAll("details.solto[open]").forEach(function (d) { d.open = false; d.querySelector("summary").focus(); });
  });
  addEventListener("resize", function () { fechar(); });
  document.addEventListener("scroll", function (ev) {
    if (aberta && !aberta.lista.contains(ev.target)) fechar();
  }, true);
})();
