"""Configurações da própria conta: nome, e-mail, senha, aparência, sessões e menu.

Ninguém informa de quem é a conta: o usuário vem sempre da sessão.
"""
import logging
import re
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from web import sms
from web.banco import auditar, banco
from web.paginas import pagina
from web.recuperacao import (MAX_SMS_CONTA, MAX_SMS_IP, apagar_codigo_sms, contar_codigos, criar_codigo_sms,
                             gerar_codigos, mascarar, normalizar_numero, numero_pendente, remover_telefone,
                             reservar_envio, reservar_total, salvar_telefone, telefone_de, usar_codigo_sms)
from web.rotas.acesso import _ip
from web.rotas.admin import EMAIL_INVALIDO, MAX_NOME, email_valido
from web.rotas.painel import BRASILIA
from web.seguranca import (SENHA_ATUAL_ERRADA, TEMAS, abrir_sessao, autenticar, contar_sessoes,
                           encerrar_outras_sessoes, encerrar_sessoes, exigir_admin, gravar_cookie_tema,
                           salvar_menu, salvar_tema, trocar_email, trocar_senha_propria,
                           usuario_atual, verificar_csrf)

AVISOS = {
    "nome": "Nome atualizado.",
    "email": "E-mail atualizado. Entre com o novo e-mail da próxima vez. "
             "Os outros dispositivos saíram da conta.",
    "senha": "Senha trocada. Os outros dispositivos saíram da conta.",
    "tema": "Aparência salva.",
    "sessoes": "Pronto: só este dispositivo continua conectado.",
    "codigo_sms": "Enviamos um código por SMS. Digite-o abaixo para confirmar o celular.",
    "celular": "Celular confirmado. Ele já serve para recuperar a senha.",
    "sem_celular": "Celular removido.",
}
PAPEIS = {"admin": "Administrador", "cliente": "Cliente"}

TEXTO_CONFIRMACAO = "Estanque: seu codigo para confirmar o celular e {codigo}. Vale por 10 minutos."

_log = logging.getLogger(__name__)

rotas = APIRouter(include_in_schema=False)
CSRF = [Depends(verificar_csrf)]


def _recuperacao(con, usuario) -> dict | None:
    """O que a tela mostra ao administrador sobre os códigos e o celular."""
    if usuario["papel"] != "admin":
        return None
    numero, pendente = telefone_de(con, usuario["id"]), numero_pendente(con, usuario["id"])
    return {"codigos": contar_codigos(con, usuario["id"]), "sms": sms.configuracao() is not None,
            "celular": numero and mascarar(numero), "pendente": pendente and mascarar(pendente)}


def _tela(request, con, usuario, status=200, secao="", erro=None, ok="", digitado=None, codigos=None):
    """`secao` diz em que bloco da página o erro aparece."""
    criada = datetime.fromisoformat(usuario["criado_em"]).replace(tzinfo=timezone.utc)
    return pagina(request, "conta/configuracoes.html", usuario=usuario, status=status,
                  secao=secao, erro=erro, aviso=AVISOS.get(ok), digitado=digitado or {},
                  papel=PAPEIS[usuario["papel"]], criado_em=criada.astimezone(BRASILIA).strftime("%d/%m/%Y"),
                  temas=TEMAS, recuperacao=_recuperacao(con, usuario), codigos=codigos,
                  outras_sessoes=max(0, contar_sessoes(con, usuario["id"]) - 1))


def _voltar(ok: str):
    return RedirectResponse(f"/configuracoes?ok={ok}", 303)


@rotas.get("/configuracoes")
def configuracoes(request: Request, ok: str = "", usuario=Depends(usuario_atual), con=Depends(banco)):
    return _tela(request, con, usuario, ok=ok)


@rotas.post("/configuracoes/nome", dependencies=CSRF)
def salvar_nome(request: Request, nome: str = Form(""), usuario=Depends(usuario_atual),
                con=Depends(banco)):
    nome = nome.strip()
    if not nome or len(nome) > MAX_NOME:
        return _tela(request, con, usuario, 400, "dados",
                     f"Informe o seu nome, com até {MAX_NOME} caracteres.")
    if nome != usuario["nome"]:
        con.execute("UPDATE usuarios SET nome = ? WHERE id = ?", (nome, usuario["id"]))
        auditar(con, "nome alterado", usuario["id"], usuario["empresa_id"],
                f"usuário {usuario['id']}: {usuario['nome']} -> {nome}")
    return _voltar("nome")


# `def`: conferir a senha é lento e não pode travar o servidor.
@rotas.post("/configuracoes/email", dependencies=CSRF)
def salvar_email(request: Request, email: str = Form(""), senha_atual: str = Form(""),
                 usuario=Depends(usuario_atual), con=Depends(banco)):
    email = email.strip().lower()

    def recusar(mensagem, status=400):
        return _tela(request, con, usuario, status, "email", mensagem, digitado={"email": email})

    if not email_valido(email):
        return recusar(EMAIL_INVALIDO)
    if email == usuario["email"]:
        return recusar("Este já é o seu e-mail.")
    # A senha vem antes da consulta de e-mail repetido, e as tentativas são limitadas.
    if autenticar(con, usuario["email"], senha_atual, _ip(request)) is None:
        return recusar(SENHA_ATUAL_ERRADA)
    if not trocar_email(con, usuario["id"], email):
        return recusar("Já existe uma conta com esse e-mail. Use outro.", 409)
    encerrar_sessoes(con, usuario["id"])
    resposta = _voltar("email")
    abrir_sessao(con, resposta, usuario["id"])
    auditar(con, "e-mail alterado", usuario["id"], usuario["empresa_id"],
            f"usuário {usuario['id']}: {usuario['email']} -> {email}")
    return resposta


@rotas.post("/configuracoes/senha", dependencies=CSRF)
def salvar_senha(request: Request, senha_atual: str = Form(""), nova_senha: str = Form(""),
                 confirmacao: str = Form(""), usuario=Depends(usuario_atual), con=Depends(banco)):
    erro = trocar_senha_propria(con, usuario, senha_atual, nova_senha, confirmacao, _ip(request))
    if erro:
        return _tela(request, con, usuario, 400, "senha", erro)
    resposta = _voltar("senha")
    abrir_sessao(con, resposta, usuario["id"])
    auditar(con, "senha trocada", usuario["id"], usuario["empresa_id"])
    return resposta


@rotas.post("/configuracoes/codigos", dependencies=CSRF)
def novos_codigos(request: Request, senha_atual: str = Form(""), usuario=Depends(exigir_admin),
                  con=Depends(banco)):
    if autenticar(con, usuario["email"], senha_atual, _ip(request)) is None:
        return _tela(request, con, usuario, 400, "codigos", SENHA_ATUAL_ERRADA)
    codigos = gerar_codigos(con, usuario["id"])
    auditar(con, "códigos de recuperação gerados", usuario["id"])
    return _tela(request, con, usuario, codigos=codigos)  # sem redirecionar: só aparecem agora


def _sms_ligado() -> dict:
    dados = sms.configuracao()
    if dados is None:
        raise HTTPException(404, "Página não encontrada.")
    return dados


# `def`: conferir a senha e falar com a Twilio bloqueiam.
@rotas.post("/configuracoes/celular", dependencies=CSRF)
def cadastrar_celular(request: Request, numero: str = Form(""), senha_atual: str = Form(""),
                      usuario=Depends(exigir_admin), dados=Depends(_sms_ligado), con=Depends(banco)):
    def recusar(mensagem, status=400):
        return _tela(request, con, usuario, status, "celular", mensagem, digitado={"numero": numero})

    normalizado = normalizar_numero(numero)
    if normalizado is None:
        return recusar("Informe o celular com o DDD, como em 11 91234-5678. "
                       "De outro país, comece com + e o código do país.")
    ip = _ip(request)
    if autenticar(con, usuario["email"], senha_atual, ip) is None:
        return recusar(SENHA_ATUAL_ERRADA)
    if not (reservar_envio(con, f"ip:{ip}", MAX_SMS_IP)
            and reservar_envio(con, f"usuario:{usuario['id']}", MAX_SMS_CONTA)
            and reservar_total(con)):
        return recusar("Muitos SMS em pouco tempo. Aguarde uma hora e tente de novo.", 429)
    codigo = criar_codigo_sms(con, dados["chave"], usuario["id"], "cadastro", normalizado)
    try:
        sms.enviar(dados, normalizado, TEXTO_CONFIRMACAO.format(codigo=codigo))
    except Exception as erro:
        conhecido = isinstance(erro, sms.ErroSMS)
        motivo = str(erro) if conhecido else type(erro).__name__
        _log.error("Falha ao enviar o SMS de confirmação: %s", motivo)
        auditar(con, "falha no SMS de confirmação", usuario["id"], detalhe=motivo)
        apagar_codigo_sms(con, usuario["id"], "cadastro")
        return recusar(sms.explicar(erro) if conhecido else "Não foi possível enviar o SMS.", 502)
    return RedirectResponse("/configuracoes?ok=codigo_sms#celular", 303)


@rotas.post("/configuracoes/celular/confirmar", dependencies=CSRF)
def confirmar_celular(request: Request, codigo: str = Form(""), usuario=Depends(exigir_admin),
                      dados=Depends(_sms_ligado), con=Depends(banco)):
    numero = usar_codigo_sms(con, dados["chave"], usuario["id"], "cadastro", codigo)
    if numero is None:
        return _tela(request, con, usuario, 400, "celular",
                     "Código incorreto ou vencido. Depois de 5 erros, peça um código novo.")
    salvar_telefone(con, usuario["id"], numero)
    auditar(con, "celular de recuperação cadastrado", usuario["id"], detalhe=mascarar(numero))
    return RedirectResponse("/configuracoes?ok=celular#celular", 303)


@rotas.post("/configuracoes/celular/remover", dependencies=CSRF)
def remover_celular(request: Request, senha_atual: str = Form(""), usuario=Depends(exigir_admin),
                    con=Depends(banco)):
    if autenticar(con, usuario["email"], senha_atual, _ip(request)) is None:
        return _tela(request, con, usuario, 400, "celular", SENHA_ATUAL_ERRADA)
    remover_telefone(con, usuario["id"])
    auditar(con, "celular de recuperação removido", usuario["id"])
    return RedirectResponse("/configuracoes?ok=sem_celular#celular", 303)


@rotas.post("/configuracoes/tema", dependencies=CSRF)
def salvar_aparencia(request: Request, tema: str = Form(""), usuario=Depends(usuario_atual),
                     con=Depends(banco)):
    if tema not in TEMAS:
        return _tela(request, con, usuario, 400, "tema", "Escolha uma aparência da lista.")
    salvar_tema(con, usuario["id"], tema)
    resposta = _voltar("tema")
    gravar_cookie_tema(resposta, tema)
    return resposta


@rotas.post("/configuracoes/sessoes", dependencies=CSRF)
def sair_dos_outros(request: Request, usuario=Depends(usuario_atual), con=Depends(banco)):
    encerradas = encerrar_outras_sessoes(con, request, usuario["id"])
    auditar(con, "outras sessões encerradas", usuario["id"], usuario["empresa_id"], str(encerradas))
    return _voltar("sessoes")


@rotas.post("/menu", dependencies=CSRF)
def guardar_menu(request: Request, recolhido: str = Form(""), voltar: str = Form("/"),
                 usuario=Depends(usuario_atual), con=Depends(banco)):
    if recolhido not in ("0", "1"):
        raise HTTPException(400, "Escolha inválida.")
    salvar_menu(con, usuario["id"], recolhido == "1")
    if request.headers.get("x-estanque-parcial"):  # menu.js já atualizou a tela
        return Response(status_code=204)
    # Só um caminho deste site: nada de "//outro-site".
    if not re.fullmatch(r"/(?!/)[A-Za-z0-9/_.?=&-]*", voltar):
        voltar = "/"
    return RedirectResponse(voltar, 303)
