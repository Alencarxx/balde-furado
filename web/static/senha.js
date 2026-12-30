"use strict";
// Botão "Mostrar/Ocultar" em cada campo de senha. Sem JavaScript, nada aparece.
(() => {
  for (const campo of document.querySelectorAll('input[type="password"]')) {
    const rotulo = campo.closest("label");
    if (!rotulo) continue;
    const nome = rotulo.textContent.trim();
    campo.id ||= `senha-${campo.name}-${Math.random().toString(36).slice(2, 8)}`;

    // O botão não pode ficar dentro do <label>: o texto dele entraria no nome do campo.
    const bloco = document.createElement("div");
    bloco.className = rotulo.className;
    const titulo = document.createElement("label");
    titulo.htmlFor = campo.id;
    titulo.textContent = nome;
    const linha = document.createElement("div");
    linha.className = "linha-senha";
    const botao = document.createElement("button");
    botao.type = "button";
    botao.className = "botao-secundario ver-senha";
    botao.setAttribute("aria-controls", campo.id);
    const acao = document.createElement("span");
    const qual = document.createElement("span");
    qual.className = "so-leitor";
    qual.textContent = `: ${nome}`;
    botao.append(acao, qual);

    const mostrar = (visivel) => {
      campo.type = visivel ? "text" : "password";
      acao.textContent = visivel ? "Ocultar" : "Mostrar";
      botao.setAttribute("aria-pressed", String(visivel));
    };
    mostrar(false);
    botao.addEventListener("click", () => mostrar(campo.type === "password"));
    // Volta a ocultar no envio, para o navegador tratar o campo como senha.
    campo.form?.addEventListener("submit", () => mostrar(false));
    window.addEventListener("pagehide", () => mostrar(false));

    const focado = document.activeElement === campo;
    linha.append(campo, botao);
    bloco.append(titulo, linha);
    rotulo.replaceWith(bloco);
    // Mexer no campo tira o foco dele.
    if (focado || (campo.autofocus && document.activeElement === document.body)) campo.focus();
    // Visível, a senha não pode ir para o corretor ortográfico nem ganhar maiúscula sozinha.
    campo.spellcheck = false;
    campo.autocapitalize = "off";
  }
})();
