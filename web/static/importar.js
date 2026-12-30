"use strict";
// Envia os arquivos ou o texto colado sem sair da página: eles continuam no navegador,
// e dá para corrigir a correspondência de colunas sem escolher de novo. Usado em Importar e Atualizar.
(() => {
  const formulario = document.getElementById("envio");
  const resultado = document.getElementById("resultado");
  if (!formulario || !resultado || !window.fetch) return;

  const andamento = document.getElementById("andamento");
  const maximo = Number(formulario.dataset.maxMb) * 1024 * 1024;
  const arquivos = Array.from(formulario.querySelectorAll('input[type="file"]'));
  const colados = Array.from(formulario.querySelectorAll("textarea"));
  let ocupado = false;

  function mostrarErro(texto) {
    const aviso = document.createElement("div");
    aviso.className = "aviso aviso-erro";
    aviso.setAttribute("role", "alert");
    aviso.textContent = texto;
    resultado.replaceChildren(aviso);
  }

  // O envio leva as quebras de linha com dois bytes, e acentos também ocupam mais de um.
  const tamanho = () => arquivos.reduce((soma, campo) => soma + (campo.files[0]?.size || 0), 0)
    + colados.reduce((soma, campo) => soma + new Blob([campo.value.replace(/\n/g, "\r\n")]).size, 0);

  // Trocar os dados invalida o que estava na tela.
  for (const campo of arquivos) campo.addEventListener("change", () => resultado.replaceChildren());
  for (const campo of colados) campo.addEventListener("input", () => resultado.replaceChildren());

  formulario.addEventListener("submit", async (evento) => {
    const botao = evento.submitter;
    if (tamanho() > maximo - 64 * 1024) {
      evento.preventDefault();
      mostrarErro(`Os dados passam do limite de ${formulario.dataset.maxMb} MB por envio.`);
      return;
    }
    // O download fica com o navegador: a página não muda e os arquivos continuam escolhidos.
    if (botao?.hasAttribute("data-baixar")) return;
    evento.preventDefault();
    if (ocupado) return;
    ocupado = true;

    const dados = new FormData(formulario);
    if (botao?.name) dados.append(botao.name, botao.value);
    const destino = botao?.getAttribute("formaction") || formulario.getAttribute("action");
    andamento.textContent = "Lendo os dados…";
    formulario.setAttribute("aria-busy", "true");
    try {
      const resposta = await fetch(destino, {
        method: "POST", body: dados, headers: { "X-Estanque-Parcial": "1" },
      });
      const analise = resposta.headers.get("X-Estanque-Destino");
      if (analise) {
        location.assign(analise);
        return;
      }
      if (resposta.redirected) { // a sessão acabou
        location.assign(resposta.url);
        return;
      }
      if (resposta.status === 403) {
        mostrarErro("O formulário expirou. Recarregue a página e envie de novo.");
      } else if (resposta.status === 413) {
        mostrarErro(`O envio passa do limite de ${formulario.dataset.maxMb} MB.`);
      } else if (resposta.ok || resposta.status === 422) {
        const pagina = new DOMParser().parseFromString(await resposta.text(), "text/html");
        resultado.replaceChildren(...pagina.body.childNodes);
      } else {
        mostrarErro("Não foi possível ler os dados agora. Tente de novo.");
      }
      resultado.scrollIntoView({ block: "start" });
      resultado.focus({ preventScroll: true });
    } catch {
      mostrarErro("A conexão falhou. Se trocou o arquivo no computador, selecione-o de novo.");
    } finally {
      ocupado = false;
      andamento.textContent = "";
      formulario.removeAttribute("aria-busy");
    }
  });
})();
