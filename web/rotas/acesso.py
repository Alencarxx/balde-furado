"""Entrar, sair, trocar a senha e "esqueci minha senha"."""
import base64
import hashlib
import logging
import time

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse

from estanque.relatorio import NA_VERCEL
from web import correio
from web.banco import auditar, banco
from web.paginas import pagina
from web.seguranca import (abrir_sessao, autenticar, criar_recuperacao, encerrar_sessoes,
                           fechar_sessao, gerar_hash_senha, permitir_recuperacao, redefinir_senha,
                           sessao_atual, usuario_da_recuperacao, verificar_csrf)

FALHA_LOGIN = "E-mail ou senha incorretos, ou muitas tentativas. Aguarde alguns minutos."

# Duração mínima de um pedido de senha nova. Enviar o e-mail demora, e sem este piso
# o tempo de resposta diria se a conta existe. Se o servidor de e-mail levar mais que
# isto, a diferença volta a aparecer (ver docs/email-e-dominio.md).
TEMPO_RESPOSTA = 4.0

ASSUNTO = "Criar uma senha nova no Estanque"
MENSAGEM = """Olá!

Alguém pediu uma senha nova para a sua conta no Estanque. Para criá-la, abra este link:

{link}

O link vale por 30 minutos e só funciona uma vez.
Se não foi você, ignore este e-mail: a sua senha continua a mesma.
"""

# O código do link vem depois do "#", que o navegador nunca envia ao servidor: não vai
# para o log de acesso nem para o Referer. Este trecho o copia para o formulário e o
# apaga da barra de endereço. O CSP libera somente ele, pelo hash.
LER_CODIGO = """
var codigo = location.hash.slice(1);
if (codigo) {
  document.getElementById("token").value = codigo;
  history.replaceState(null, "", location.pathname);
}
"""
_HASH_LER_CODIGO = base64.b64encode(hashlib.sha256(LER_CODIGO.encode()).digest()).decode()
CSP_REDEFINIR = ("default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; "
                 f"object-src 'none'; script-src 'sha256-{_HASH_LER_CODIGO}'")

_log = logging.getLogger(__name__)

rotas = APIRouter(include_in_schema=False)


def _mesma_origem(request: Request) -> None:
    """O login não tem CSRF de sessão: recusa formulário enviado por outro site."""
    origem = request.headers.get("origin")
    if origem is not None and origem.partition("://")[2] != request.headers.get("host"):
        raise HTTPException(403, "Pedido recusado: ele veio de outro site.")


def _ip(request: Request) -> str:
    """Endereço do visitante, usado para limitar as tentativas de senha.

    Na Vercel a conexão chega pelo proxy dela, que sobrescreve o X-Forwarded-For
    com o endereço do visitante. Fora de lá qualquer um pode forjar o cabeçalho,
    então ele é ignorado.
    """
    if NA_VERCEL:
        encaminhado = request.headers.get("x-forwarded-for", "").rsplit(",", 1)[-1].strip()
        if encaminhado:
            return encaminhado
    return request.client.host if request.client else ""


@rotas.get("/entrar")
def formulario_entrar(request: Request, redefinida: str = ""):
    return pagina(request, "acesso/entrar.html", redefinida=redefinida == "1")


# `def`, e não `async def`: o hash da senha é lento e não pode travar o servidor.
@rotas.post("/entrar", dependencies=[Depends(_mesma_origem)])
def entrar(request: Request, email: str = Form(""), senha: str = Form(""), con=Depends(banco)):
    usuario = autenticar(con, email, senha, _ip(request))
    if usuario is None:
        return pagina(request, "acesso/entrar.html", status=401, erro=FALHA_LOGIN, email=email)
    resposta = RedirectResponse("/", 303)
    abrir_sessao(con, resposta, usuario["id"])
    return resposta


def _tela_esqueci(request: Request, enviado: bool = False):
    return pagina(request, "acesso/esqueci_senha.html", configurado=correio.configuracao() is not None,
                  enviado=enviado)


def _enviar_link(con, dados: dict, email: str) -> None:
    criado = criar_recuperacao(con, email)
    if criado is None:
        return
    usuario, token = criado
    # Sempre ESTANQUE_URL: o cabeçalho Host é escolhido por quem faz o pedido.
    link = f"{dados['url']}/redefinir-senha#{token}"
    try:
        correio.enviar(dados, usuario["email"], ASSUNTO, MENSAGEM.format(link=link))
    except Exception as erro:  # um erro 500 só apareceria para contas que existem
        # Só o tipo e o código: o texto do erro pode trazer o e-mail ou dados do servidor.
        motivo = f"{type(erro).__name__} {getattr(erro, 'smtp_code', '')}".strip()
        _log.error("Falha ao enviar o e-mail de recuperação de senha: %s", motivo)
        auditar(con, "falha no e-mail de recuperação", usuario["id"], usuario["empresa_id"], motivo)
    else:
        auditar(con, "recuperação de senha pedida", usuario["id"], usuario["empresa_id"])


@rotas.get("/esqueci-senha")
def formulario_esqueci_senha(request: Request):
    return _tela_esqueci(request)


# `def`: o envio bloqueia e roda no pool de threads. Ele acontece antes da resposta, porque
# na Vercel a função pode ser congelada ou encerrada logo depois de responder.
@rotas.post("/esqueci-senha", dependencies=[Depends(_mesma_origem)])
def esqueci_senha(request: Request, email: str = Form(""), con=Depends(banco)):
    inicio = time.monotonic()
    dados = correio.configuracao()
    if dados is None:
        return _tela_esqueci(request)
    email = email.strip().lower()
    # Bloqueado pelo limite, responde na hora: isso não depende de a conta existir.
    if permitir_recuperacao(con, email[:254], _ip(request)):
        _enviar_link(con, dados, email)
        time.sleep(max(0.0, inicio + TEMPO_RESPOSTA - time.monotonic()))
    return _tela_esqueci(request, enviado=True)


def _tela_redefinir(request: Request, status: int = 200, **contexto):
    resposta = pagina(request, "acesso/redefinir_senha.html", status=status, script=LER_CODIGO,
                      **contexto)
    resposta.headers["Content-Security-Policy"] = CSP_REDEFINIR
    return resposta


@rotas.get("/redefinir-senha")
def formulario_redefinir_senha(request: Request):
    return _tela_redefinir(request)


@rotas.post("/redefinir-senha", dependencies=[Depends(_mesma_origem)])
def salvar_senha_nova(request: Request, token: str = Form(""), nova_senha: str = Form(""),
                      confirmacao: str = Form(""), con=Depends(banco)):
    usuario = usuario_da_recuperacao(con, token)
    if usuario is None:
        return _tela_redefinir(request, 400, invalido=True)
    # Uma senha recusada não gasta o link.
    if nova_senha != confirmacao:
        return _tela_redefinir(request, 400, token=token, erro="A confirmação não é igual à nova senha.")
    try:
        novo_hash = gerar_hash_senha(nova_senha)
    except ValueError as erro:
        return _tela_redefinir(request, 400, token=token, erro=str(erro))
    if not redefinir_senha(con, token, usuario, novo_hash, _ip(request)):
        return _tela_redefinir(request, 400, invalido=True)
    auditar(con, "senha redefinida por e-mail", usuario["id"], usuario["empresa_id"])
    return RedirectResponse("/entrar?redefinida=1", 303)


@rotas.post("/sair", dependencies=[Depends(verificar_csrf)])
def sair(request: Request, usuario=Depends(sessao_atual), con=Depends(banco)):
    resposta = RedirectResponse("/entrar", 303)
    fechar_sessao(con, request, resposta)
    return resposta


@rotas.get("/trocar-senha")
def formulario_trocar_senha(request: Request, usuario=Depends(sessao_atual)):
    return pagina(request, "acesso/trocar_senha.html", usuario=usuario)


@rotas.post("/trocar-senha", dependencies=[Depends(verificar_csrf)])
def trocar_senha(request: Request, senha_atual: str = Form(""), nova_senha: str = Form(""),
                 confirmacao: str = Form(""), usuario=Depends(sessao_atual), con=Depends(banco)):
    def recusar(mensagem):
        return pagina(request, "acesso/trocar_senha.html", usuario=usuario, status=400, erro=mensagem)

    # `autenticar` também limita as tentativas de adivinhar a senha atual.
    if autenticar(con, usuario["email"], senha_atual, _ip(request)) is None:
        return recusar("Senha atual incorreta, ou muitas tentativas. Aguarde alguns minutos.")
    if nova_senha != confirmacao:
        return recusar("A confirmação não é igual à nova senha.")
    if nova_senha == senha_atual:
        return recusar("A nova senha deve ser diferente da atual.")
    try:
        novo_hash = gerar_hash_senha(nova_senha)
    except ValueError as erro:
        return recusar(str(erro))
    con.execute("UPDATE usuarios SET senha_hash = ?, trocar_senha = 0 WHERE id = ?",
                (novo_hash, usuario["id"]))
    encerrar_sessoes(con, usuario["id"])
    resposta = RedirectResponse("/", 303)
    abrir_sessao(con, resposta, usuario["id"])
    auditar(con, "senha trocada", usuario["id"], usuario["empresa_id"])
    return resposta
