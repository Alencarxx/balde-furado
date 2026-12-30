"""Recuperar a senha do administrador sem e-mail: código guardado ou código por SMS.

A resposta é a mesma exista a conta ou não.
"""
import logging
import time

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse

from web import sms
from web.banco import auditar, banco
from web.paginas import pagina
from web.recuperacao import (MAX_SMS_CONTA, MAX_SMS_IP, admin_por_email, apagar_codigo_sms, criar_codigo_sms,
                             reservar_envio, reservar_total, telefone_de, usar_codigo, usar_codigo_sms)
from web.rotas import acesso
from web.seguranca import dentro_do_limite, gerar_hash_senha, gravar_senha_recuperada, problema_na_senha

# Tentativas de código a cada 15 minutos (ver web/seguranca.py).
MAX_TENTATIVAS_IP = 15
MAX_TENTATIVAS_EMAIL = 10
CODIGO_RECUSADO = "E-mail ou código não conferem, ou houve muitas tentativas. Aguarde alguns minutos."
SMS_RECUSADO = ("Código incorreto ou vencido, ou houve muitas tentativas. "
                "Depois de 5 erros, peça um código novo.")
# Sem acentos: com eles o SMS encolhe, e nem toda operadora entrega.
TEXTO_SMS = "Estanque: seu codigo e {codigo}. Vale por 10 minutos. Se nao foi voce, ignore."

_log = logging.getLogger(__name__)

rotas = APIRouter(prefix="/recuperar", include_in_schema=False)
MESMA_ORIGEM = [Depends(acesso.mesma_origem)]


def _email(valor: str) -> str:
    return valor.strip().lower()[:254]


def _recusa_da_senha(nova: str, confirmacao: str) -> str | None:
    """Vem antes de gastar tentativa ou código: não depende de a conta existir."""
    if nova != confirmacao:
        return "A confirmação não é igual à nova senha."
    return problema_na_senha(nova)


def _pode_tentar(con, email: str, ip: str) -> bool:
    return dentro_do_limite(con, (f"cod-ip:{ip}", MAX_TENTATIVAS_IP),
                            (f"cod-email:{email}", MAX_TENTATIVAS_EMAIL))


def _concluir(con, usuario, novo_hash: str, ip: str, como: str):
    gravar_senha_recuperada(con, usuario, novo_hash, ip)
    auditar(con, como, usuario["id"], usuario["empresa_id"])
    return RedirectResponse("/entrar?redefinida=1", 303)


def _tela_codigo(request: Request, status: int = 200, erro=None, email=""):
    return pagina(request, "acesso/codigo.html", status=status, erro=erro, email=email,
                  sms=sms.configuracao() is not None)


@rotas.get("/codigo")
def formulario_codigo(request: Request):
    return _tela_codigo(request)


# `def`: o resumo da senha é lento e não pode travar o servidor.
@rotas.post("/codigo", dependencies=MESMA_ORIGEM)
def usar_codigo_guardado(request: Request, email: str = Form(""), codigo: str = Form(""),
                         nova_senha: str = Form(""), confirmacao: str = Form(""), con=Depends(banco)):
    email, ip = _email(email), acesso._ip(request)
    if erro := _recusa_da_senha(nova_senha, confirmacao):
        return _tela_codigo(request, 400, erro, email)
    if not _pode_tentar(con, email, ip):  # antes do resumo da senha, que custa caro
        return _tela_codigo(request, 400, CODIGO_RECUSADO, email)
    novo_hash = gerar_hash_senha(nova_senha)  # exista a conta ou não: o tempo não a denuncia
    usuario = admin_por_email(con, email)
    if usuario is None or not usar_codigo(con, usuario["id"], codigo):
        return _tela_codigo(request, 400, CODIGO_RECUSADO, email)
    return _concluir(con, usuario, novo_hash, ip, "senha redefinida por código de recuperação")


def _sms_ligado() -> dict:
    dados = sms.configuracao()
    if dados is None:
        raise HTTPException(404, "Página não encontrada.")
    return dados


def _tela_sms(request: Request, status: int = 200, erro=None, email="", enviado=False):
    return pagina(request, "acesso/sms.html", status=status, erro=erro, email=email, enviado=enviado)


def _mandar_codigo(con, dados: dict, email: str) -> None:
    usuario = admin_por_email(con, email)
    if usuario is None:
        return
    numero = telefone_de(con, usuario["id"])
    if numero is None:
        return
    if not reservar_total(con):
        auditar(con, "limite diário de SMS atingido", usuario["id"])
        return
    codigo = criar_codigo_sms(con, dados["chave"], usuario["id"], "senha", numero)
    try:
        sms.enviar(dados, numero, TEXTO_SMS.format(codigo=codigo))
    except Exception as erro:  # um erro 500 só apareceria para contas que existem
        motivo = str(erro) if isinstance(erro, sms.ErroSMS) else type(erro).__name__
        _log.error("Falha ao enviar o SMS de recuperação de senha: %s", motivo)
        apagar_codigo_sms(con, usuario["id"], "senha")
        auditar(con, "falha no SMS de recuperação", usuario["id"], detalhe=motivo)
    else:
        auditar(con, "recuperação por SMS pedida", usuario["id"])


@rotas.get("/sms", dependencies=[Depends(_sms_ligado)])
def formulario_sms(request: Request):
    return _tela_sms(request)


@rotas.post("/sms", dependencies=MESMA_ORIGEM)
def pedir_sms(request: Request, email: str = Form(""), dados=Depends(_sms_ligado), con=Depends(banco)):
    inicio = time.monotonic()
    email, ip = _email(email), acesso._ip(request)
    # O IP vem primeiro: um IP bloqueado não gasta a cota do e-mail de outra pessoa.
    if (reservar_envio(con, f"ip:{ip}", MAX_SMS_IP)
            and reservar_envio(con, f"email:{email}", MAX_SMS_CONTA)):
        _mandar_codigo(con, dados, email)
        # O mesmo piso do e-mail: sem ele, o tempo diria se a conta existe.
        time.sleep(max(0.0, inicio + acesso.TEMPO_RESPOSTA - time.monotonic()))
    return _tela_sms(request, email=email, enviado=True)


@rotas.post("/sms/senha", dependencies=MESMA_ORIGEM)
def usar_sms(request: Request, email: str = Form(""), codigo: str = Form(""), nova_senha: str = Form(""),
             confirmacao: str = Form(""), dados=Depends(_sms_ligado), con=Depends(banco)):
    email, ip = _email(email), acesso._ip(request)
    if erro := _recusa_da_senha(nova_senha, confirmacao):
        return _tela_sms(request, 400, erro, email, enviado=True)
    if not _pode_tentar(con, email, ip):
        return _tela_sms(request, 400, SMS_RECUSADO, email, enviado=True)
    novo_hash = gerar_hash_senha(nova_senha)
    usuario = admin_por_email(con, email)
    if usuario is None or usar_codigo_sms(con, dados["chave"], usuario["id"], "senha", codigo) is None:
        return _tela_sms(request, 400, SMS_RECUSADO, email, enviado=True)
    return _concluir(con, usuario, novo_hash, ip, "senha redefinida por SMS")
