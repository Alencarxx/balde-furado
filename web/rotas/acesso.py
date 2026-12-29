"""Entrar, sair e trocar a senha."""
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse

from estanque.relatorio import NA_VERCEL
from web.banco import auditar, banco
from web.paginas import pagina
from web.seguranca import (abrir_sessao, autenticar, encerrar_sessoes, fechar_sessao,
                           gerar_hash_senha, sessao_atual, verificar_csrf)

FALHA_LOGIN = "E-mail ou senha incorretos, ou muitas tentativas. Aguarde alguns minutos."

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
def formulario_entrar(request: Request):
    return pagina(request, "acesso/entrar.html")


# `def`, e não `async def`: o hash da senha é lento e não pode travar o servidor.
@rotas.post("/entrar", dependencies=[Depends(_mesma_origem)])
def entrar(request: Request, email: str = Form(""), senha: str = Form(""), con=Depends(banco)):
    usuario = autenticar(con, email, senha, _ip(request))
    if usuario is None:
        return pagina(request, "acesso/entrar.html", status=401, erro=FALHA_LOGIN, email=email)
    resposta = RedirectResponse("/", 303)
    abrir_sessao(con, resposta, usuario["id"])
    return resposta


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
