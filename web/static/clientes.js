"use strict";
// Busca, filtro por furo e ordenação da tabela de clientes.
(() => {
  const tabela = document.getElementById("clientes");
  if (!tabela) return;

  const corpo = tabela.tBodies[0];
  const linhas = Array.from(corpo.rows);
  for (const linha of linhas) linha.dataset.cliente = linha.cells[0].textContent;
  const situacao = document.getElementById("filtro-situacao");
  const busca = document.getElementById("busca");
  const furo = document.getElementById("filtro-furo");
  const contagem = document.getElementById("contagem");
  const semResultado = document.getElementById("sem-resultado");
  const ordem = new Intl.Collator("pt-BR", { numeric: true });
  const inteiro = new Intl.NumberFormat("pt-BR");
  // Listas longas chegam cortadas do servidor: a contagem precisa dizer isso.
  const sufixo = "cortada" in tabela.dataset ? " nesta tela" : "";
  const simples = (texto) => texto.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();

  function filtrar() {
    const termo = simples(busca.value.trim());
    let visiveis = 0;
    for (const linha of linhas) {
      const mostra = simples(linha.dataset.cliente).includes(termo)
        && (!furo.value || linha.dataset.furo === furo.value)
        && (!situacao?.value || linha.dataset.situacao === situacao.value);
      linha.hidden = !mostra;
      if (mostra) visiveis += 1;
    }
    contagem.textContent = `${inteiro.format(visiveis)} de ${inteiro.format(linhas.length)} clientes${sufixo}`;
    semResultado.hidden = visiveis > 0;
  }

  function ordenar(coluna) {
    const numerico = coluna.hasAttribute("data-numerico");
    const atual = coluna.getAttribute("aria-sort");
    // No primeiro clique, números vêm do maior para o menor e textos de A a Z.
    const sentido = atual
      ? (atual === "ascending" ? "descending" : "ascending")
      : (numerico ? "descending" : "ascending");
    for (const th of tabela.tHead.rows[0].cells) th.removeAttribute("aria-sort");
    coluna.setAttribute("aria-sort", sentido);

    const campo = coluna.dataset.campo;
    const fator = sentido === "ascending" ? 1 : -1;
    linhas.sort((a, b) => fator * (numerico
      ? Number(a.dataset[campo]) - Number(b.dataset[campo])
      : ordem.compare(a.dataset[campo], b.dataset[campo])));
    const novas = document.createDocumentFragment();
    for (const linha of linhas) novas.appendChild(linha);
    corpo.appendChild(novas);
  }

  for (const th of tabela.tHead.rows[0].cells) {
    if (!th.dataset.campo) continue;
    const botao = document.createElement("button");
    botao.type = "button";
    botao.className = "ordenar";
    botao.textContent = th.textContent.trim();
    botao.addEventListener("click", () => ordenar(th));
    th.replaceChildren(botao);
  }

  situacao?.addEventListener("change", filtrar);
  busca.addEventListener("input", filtrar);
  furo.addEventListener("change", filtrar);
  document.getElementById("filtros").hidden = false;
  filtrar();
})();
