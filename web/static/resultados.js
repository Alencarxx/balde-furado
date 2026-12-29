"use strict";
// Colunas por análise, no estilo de graficos.js. Os dados vêm de <script id="dados-evolucao">.
(() => {
  const fonte = document.getElementById("dados-evolucao");
  if (!fonte) return;
  const dados = JSON.parse(fonte.textContent);

  const SVG = "http://www.w3.org/2000/svg";
  const numero = (opcoes) => new Intl.NumberFormat("pt-BR", opcoes);
  const reais = { style: "currency", currency: "BRL", minimumFractionDigits: 0 };
  const compacto = { notation: "compact", maximumFractionDigits: 1 };
  // [valor sobre a coluna e na dica, marca do eixo]
  const FORMATOS = {
    moeda: [numero({ ...reais, maximumFractionDigits: 0 }), numero({ ...reais, ...compacto })],
    inteiro: [numero({ maximumFractionDigits: 0 }), numero(compacto)],
    porcento: [
      numero({ style: "percent", minimumFractionDigits: 1, maximumFractionDigits: 1 }),
      numero({ style: "percent", maximumFractionDigits: 1 }),
    ],
  };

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
  function marcas(maximo, partes, inteiras) {
    const teto = maximo > 0 ? maximo : 1;
    const bruto = teto / partes;
    const potencia = 10 ** Math.floor(Math.log10(bruto));
    let passo = [1, 2, 2.5, 5, 10].map((m) => m * potencia).find((p) => p >= bruto * 0.999999);
    if (inteiras) passo = Math.max(1, Math.ceil(passo));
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
      const detalhe = document.createElement("span");
      detalhe.className = "texto-suave";
      detalhe.textContent = item.detalhe;
      dica.replaceChildren(forte, detalhe);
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

  // Coluna com a ponta dos dados arredondada (4px) e a base reta.
  function colunaEmPe(svg, x, base, w, h) {
    const r = Math.min(4, h, w / 2);
    return criar("path", {
      class: "barra",
      d: `M${x},${base}v${-(h - r)}q0,${-r} ${r},${-r}h${w - 2 * r}q${r},0 ${r},${r}v${h - r}z`,
    }, svg);
  }

  function colunas(area, svg, dica, itens, formato, w) {
    const [valorEm, eixoEm] = FORMATOS[formato];
    const textos = itens.map((i) => valorEm.format(i.valor));
    const maximo = Math.max(...itens.map((i) => Math.max(i.valor, i.referencia || 0)));
    const escala = marcas(maximo, 4, formato === "inteiro");
    const topo = escala[escala.length - 1];
    const eixo = escala.map((m) => escrever(svg, eixoEm.format(m), 0, 0, "marca-eixo", "end"));
    const x0 = Math.ceil(Math.max(...eixo.map(largura))) + 8;
    const faixa = (w - x0) / itens.length;
    const margem = 24;
    const altura = 160;
    const base = margem + altura;
    const espessura = Math.max(2, Math.min(24, faixa * 0.6));

    escala.forEach((marca, n) => {
      const y = base - (marca / topo) * altura;
      criar("line", { class: n ? "linha-grade" : "linha-eixo", x1: x0, x2: w, y1: y, y2: y }, svg);
      eixo[n].setAttribute("x", x0 - 8);
      eixo[n].setAttribute("y", y + 4);
    });

    // Datas em duas linhas quando há hora. Se não couberem, mostra uma a cada `salto`,
    // contando a partir da mais recente.
    const partes = itens.map((i) => i.rotulo.split(" "));
    const medida = escrever(svg, "00/00/00", 0, 0, "marca-eixo");
    const salto = Math.max(1, Math.ceil((largura(medida) + 8) / faixa));
    medida.remove();
    let linhas = 1;

    itens.forEach((item, n) => {
      const centro = x0 + faixa * (n + 0.5);
      const h = item.valor > 0 ? Math.max(1, (item.valor / topo) * altura) : 0;
      const barra = colunaEmPe(svg, centro - espessura / 2, base, h ? espessura : 0, h);
      let alturaMarcada = h;
      if (item.referencia !== undefined) {
        const y = base - (item.referencia / topo) * altura;
        const meia = espessura / 2 + 4;
        criar("line", {
          x1: centro - meia, x2: centro + meia, y1: y, y2: y, stroke: "currentColor", "stroke-width": 2,
        }, svg);
        alturaMarcada = Math.max(h, base - y);
      }
      // Valor sobre a coluna só se couber; senão, só o da mais recente.
      const rotuloValor = escrever(svg, textos[n], centro, base - alturaMarcada - 6, "valor-marca", "middle");
      if (largura(rotuloValor) > faixa - 2) {
        if (n === itens.length - 1) {
          rotuloValor.setAttribute("x", w);
          rotuloValor.setAttribute("text-anchor", "end");
        } else {
          rotuloValor.remove();
        }
      }
      if ((itens.length - 1 - n) % salto === 0) {
        partes[n].forEach((parte, linha) => {
          escrever(svg, parte, centro, base + 17 + linha * 15, "marca-eixo", "middle");
        });
        linhas = Math.max(linhas, partes[n].length);
      }
      alvo(area, dica, barra, item, textos[n], { left: x0 + faixa * n, top: 0, width: faixa, height: base },
        { x: centro, y: base - alturaMarcada - 20, base });
    });

    svg.setAttribute("height", base + 8 + linhas * 15);
    return textos;
  }

  function desenhar(area, grafico, itens) {
    const w = Math.floor(area.clientWidth);
    if (!w) return;
    area.replaceChildren();
    const svg = criar("svg", { width: w, height: 0, role: "img" }, area);
    const dica = document.createElement("div");
    dica.className = "dica";
    dica.setAttribute("aria-hidden", "true"); // o mesmo texto está no aria-label do botão
    dica.hidden = true;
    const textos = colunas(area, svg, dica, itens, grafico.dataset.formato, w);
    svg.setAttribute("aria-label", `${grafico.dataset.titulo} por análise: `
      + itens.map((i, n) => `${i.rotulo}, ${textos[n]}`).join("; ") + ".");
    area.appendChild(dica);
  }

  for (const grafico of document.querySelectorAll('[data-grafico="evolucao"]')) {
    const area = grafico.querySelector(".grafico-area");
    const itens = dados[grafico.dataset.fonte];
    if (!area || !itens.length) continue;

    let anterior = 0;
    new ResizeObserver(() => {
      const atual = Math.floor(area.clientWidth);
      if (atual === anterior) return;
      anterior = atual;
      desenhar(area, grafico, itens);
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
