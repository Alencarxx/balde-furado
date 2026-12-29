"use strict";
// Gráficos de uma série em SVG. Os dados vêm de <script id="dados-graficos">.
(() => {
  const fonte = document.getElementById("dados-graficos");
  if (!fonte) return;
  const dados = JSON.parse(fonte.textContent);

  const SVG = "http://www.w3.org/2000/svg";
  const moeda = new Intl.NumberFormat("pt-BR", {
    style: "currency", currency: "BRL", minimumFractionDigits: 0, maximumFractionDigits: 0,
  });
  const moedaCurta = new Intl.NumberFormat("pt-BR", {
    style: "currency", currency: "BRL", notation: "compact",
    minimumFractionDigits: 0, maximumFractionDigits: 1,
  });
  const porcento = new Intl.NumberFormat("pt-BR", {
    style: "percent", minimumFractionDigits: 1, maximumFractionDigits: 1,
  });
  const porcentoEixo = new Intl.NumberFormat("pt-BR", { style: "percent", maximumFractionDigits: 1 });

  function criar(nome, atributos, pai) {
    const no = document.createElementNS(SVG, nome);
    for (const [chave, valor] of Object.entries(atributos)) no.setAttribute(chave, valor);
    pai.appendChild(no);
    return no;
  }

  function escrever(pai, texto, x, y, classe, ancora = "start") {
    const no = criar("text", { x, y, class: classe, "text-anchor": ancora }, pai);
    no.textContent = texto;
    return no;
  }

  const largura = (no) => no.getComputedTextLength();

  // Marcas redondas de 0 até cobrir o máximo, em no máximo `partes` intervalos.
  function marcas(maximo, partes) {
    const teto = maximo > 0 ? maximo : 1;
    const bruto = teto / partes;
    const potencia = 10 ** Math.floor(Math.log10(bruto));
    const passo = [1, 2, 2.5, 5, 10].map((m) => m * potencia).find((p) => p >= bruto * 0.999999);
    const total = Math.ceil(teto / passo - 1e-9);
    return Array.from({ length: total + 1 }, (_, i) => i * passo);
  }

  // Área de toque e foco (um botão HTML sobre o SVG) com a dica.
  function alvo(area, dica, barra, item, texto, caixa, ancora) {
    const botao = document.createElement("button");
    botao.type = "button";
    botao.className = "alvo";
    botao.setAttribute("aria-label", `${item.rotulo}: ${texto}, ${item.detalhe}`);
    for (const [lado, valor] of Object.entries(caixa)) botao.style.setProperty(lado, `${valor}px`);

    const esconder = () => {
      dica.hidden = true;
      barra.classList.remove("ativo");
    };
    const mostrar = () => {
      const forte = document.createElement("strong");
      forte.textContent = texto;
      const nome = document.createElement("span");
      nome.textContent = item.rotulo;
      const detalhe = document.createElement("span");
      detalhe.className = "texto-suave";
      detalhe.textContent = item.detalhe;
      dica.replaceChildren(forte, nome, detalhe);
      dica.hidden = false;
      const maxX = area.clientWidth - dica.offsetWidth;
      const x = Math.max(0, Math.min(ancora.x - dica.offsetWidth / 2, maxX));
      let y = ancora.y - dica.offsetHeight - 6;
      if (y < 0) y = ancora.base + 6;
      dica.style.setProperty("left", `${x}px`);
      dica.style.setProperty("top", `${y}px`);
      barra.classList.add("ativo");
    };

    botao.addEventListener("pointerenter", mostrar);
    botao.addEventListener("focus", mostrar);
    botao.addEventListener("click", mostrar);
    // No toque, a dica continua aberta até o foco sair.
    botao.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") esconder(); });
    botao.addEventListener("blur", esconder);
    botao.addEventListener("keydown", (e) => { if (e.key === "Escape") esconder(); });
    area.appendChild(botao);
  }

  // Barra com a ponta dos dados arredondada (4px) e a base reta.
  function barraDeitada(svg, x, y, w, h) {
    const r = Math.min(4, w, h / 2);
    return criar("path", {
      class: "barra",
      d: `M${x},${y}h${w - r}q${r},0 ${r},${r}v${h - 2 * r}q0,${r} ${-r},${r}h${-(w - r)}z`,
    }, svg);
  }

  function colunaEmPe(svg, x, base, w, h) {
    const r = Math.min(4, h, w / 2);
    return criar("path", {
      class: "barra",
      d: `M${x},${base}v${-(h - r)}q0,${-r} ${r},${-r}h${w - 2 * r}q${r},0 ${r},${r}v${h - r}z`,
    }, svg);
  }

  function barras(area, svg, dica, itens, w) {
    const textos = itens.map((i) => moeda.format(i.valor));
    const rotulos = itens.map((i) => escrever(svg, i.rotulo, 0, 0, "rotulo"));
    const valores = textos.map((t) => escrever(svg, t, 0, 0, "valor-marca"));
    const larguraRotulo = Math.ceil(Math.max(...rotulos.map(largura))) + 10;
    const larguraValor = Math.ceil(Math.max(...valores.map(largura))) + 12;
    // Em telas estreitas o rótulo sobe para a linha de cima da barra.
    const empilhado = w - larguraRotulo - larguraValor < 180;
    const x0 = empilhado ? 0 : larguraRotulo;
    const util = Math.max(20, w - x0 - larguraValor);
    const linha = empilhado ? 48 : 36;
    const espessura = 20;
    const fundo = itens.length * linha;

    const escala = marcas(Math.max(...itens.map((i) => i.valor)), Math.max(1, Math.floor(util / 90)));
    const topo = escala[escala.length - 1];
    escala.forEach((marca, n) => {
      const x = x0 + (marca / topo) * util;
      criar("line", { class: n ? "linha-grade" : "linha-eixo", x1: x, x2: x, y1: 0, y2: fundo }, svg);
      escrever(svg, moedaCurta.format(marca), x, fundo + 16, "marca-eixo",
        n === 0 && empilhado ? "start" : "middle");
    });

    itens.forEach((item, n) => {
      const y = n * linha;
      const yBarra = y + (empilhado ? 22 : (linha - espessura) / 2);
      const comprimento = item.valor > 0 ? Math.max(1, (item.valor / topo) * util) : 0;
      const barra = barraDeitada(svg, x0, yBarra, comprimento, comprimento ? espessura : 0);
      rotulos[n].setAttribute("x", empilhado ? 6 : 0);
      rotulos[n].setAttribute("y", empilhado ? y + 16 : yBarra + 14);
      valores[n].setAttribute("x", x0 + comprimento + 6);
      valores[n].setAttribute("y", yBarra + 14);
      svg.append(rotulos[n], valores[n]); // por cima da grade
      alvo(area, dica, barra, item, textos[n], { left: 0, top: y, width: w, height: linha },
        { x: x0 + comprimento, y: yBarra, base: yBarra + espessura });
    });

    svg.setAttribute("height", fundo + 22);
    svg.setAttribute("aria-label", "Receita em risco por furo, do maior para o menor: "
      + itens.map((i, n) => `${i.rotulo}, ${textos[n]}`).join("; ") + ".");
  }

  // Quebra o rótulo de uma coluna em linhas que caibam na largura disponível.
  function quebrar(svg, texto, x, y, limite) {
    const no = escrever(svg, "", x, y, "marca-eixo", "middle");
    let trecho = criar("tspan", { x }, no);
    let linhas = 1;
    for (const palavra of texto.split(" ")) {
      const anterior = trecho.textContent;
      trecho.textContent = anterior ? `${anterior} ${palavra}` : palavra;
      if (anterior && trecho.getComputedTextLength() > limite) {
        trecho.textContent = anterior;
        trecho = criar("tspan", { x, dy: 15 }, no);
        trecho.textContent = palavra;
        linhas += 1;
      }
    }
    return linhas;
  }

  function colunas(area, svg, dica, itens, w) {
    const textos = itens.map((i) => porcento.format(i.valor));
    const escala = marcas(Math.max(...itens.map((i) => i.valor)), 4);
    const topo = escala[escala.length - 1];
    const eixo = escala.map((m) => escrever(svg, porcentoEixo.format(m), 0, 0, "marca-eixo", "end"));
    const x0 = Math.ceil(Math.max(...eixo.map(largura))) + 8;
    const faixa = (w - x0) / itens.length;
    const margem = 24;
    const altura = 180;
    const base = margem + altura;
    const espessura = Math.min(24, faixa * 0.6);

    escala.forEach((marca, n) => {
      const y = base - (marca / topo) * altura;
      criar("line", { class: n ? "linha-grade" : "linha-eixo", x1: x0, x2: w, y1: y, y2: y }, svg);
      eixo[n].setAttribute("x", x0 - 8);
      eixo[n].setAttribute("y", y + 4);
    });

    let linhas = 1;
    itens.forEach((item, n) => {
      const centro = x0 + faixa * (n + 0.5);
      const h = item.valor > 0 ? Math.max(1, (item.valor / topo) * altura) : 0;
      const barra = colunaEmPe(svg, centro - espessura / 2, base, h ? espessura : 0, h);
      escrever(svg, textos[n], centro, base - h - 6, "valor-marca", "middle");
      linhas = Math.max(linhas, quebrar(svg, item.rotulo, centro, base + 17, faixa - 4));
      alvo(area, dica, barra, item, textos[n], { left: x0 + faixa * n, top: 0, width: faixa, height: base },
        { x: centro, y: base - h - 20, base });
    });

    svg.setAttribute("height", base + 8 + linhas * 15);
    svg.setAttribute("aria-label", "Cancelamento por tempo de casa: "
      + itens.map((i, n) => `${i.rotulo}, ${textos[n]}`).join("; ") + ".");
  }

  function desenhar(area, tipo, itens) {
    const w = Math.floor(area.clientWidth);
    if (!w) return;
    area.replaceChildren();
    const svg = criar("svg", { width: w, height: 0, role: "img" }, area);
    const dica = document.createElement("div");
    dica.className = "dica";
    dica.setAttribute("aria-hidden", "true"); // o mesmo texto está no aria-label do botão
    dica.hidden = true;
    (tipo === "barras" ? barras : colunas)(area, svg, dica, itens, w);
    area.appendChild(dica);
  }

  for (const grafico of document.querySelectorAll("[data-grafico]")) {
    const area = grafico.querySelector(".grafico-area");
    const itens = dados[grafico.dataset.fonte];
    if (!area || !itens.length) continue;

    let anterior = 0;
    new ResizeObserver(() => {
      const atual = Math.floor(area.clientWidth);
      if (atual === anterior) return;
      anterior = atual;
      desenhar(area, grafico.dataset.grafico, itens);
    }).observe(area);

    const botao = grafico.querySelector(".ver-tabela");
    const tabela = grafico.querySelector(".grafico-tabela");
    tabela.hidden = true;
    botao.hidden = false;
    botao.addEventListener("click", () => {
      tabela.hidden = !tabela.hidden;
      botao.setAttribute("aria-expanded", String(!tabela.hidden));
      botao.textContent = tabela.hidden ? "Ver tabela" : "Ocultar tabela";
    });
  }
})();
