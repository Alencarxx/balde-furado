"use strict";
// Recolher o menu sem recarregar a página e abri-lo no celular.
// Sem JavaScript, o menu fica aberto e o botão de recolher envia o formulário.
(() => {
  const menu = document.querySelector(".menu");
  if (!menu) return;
  const raiz = document.documentElement;

  const abrir = menu.querySelector(".menu-abrir");
  const mostrar = (aberto) => {
    menu.classList.toggle("aberto", aberto);
    abrir.setAttribute("aria-expanded", String(aberto));
  };
  abrir.addEventListener("click", () => mostrar(!menu.classList.contains("aberto")));
  menu.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || !menu.classList.contains("aberto")) return;
    mostrar(false);
    abrir.focus();
  });

  const formulario = menu.querySelector(".menu-recolher");
  formulario.addEventListener("submit", (evento) => {
    if (!window.fetch) return;
    evento.preventDefault();
    const campo = formulario.elements.recolhido;
    const dados = new URLSearchParams(new FormData(formulario));
    const recolher = campo.value === "1";
    if (recolher) raiz.dataset.menu = "recolhido";
    else delete raiz.dataset.menu;
    campo.value = recolher ? "0" : "1";
    // Se falhar (sessão encerrada), a próxima página mostra o que o servidor guardou.
    fetch(formulario.getAttribute("action"), {
      method: "POST", body: dados, headers: { "X-Estanque-Parcial": "1" }, keepalive: true,
    }).catch(() => {});
  });
})();
