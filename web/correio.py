"""Envio de e-mail por SMTP, sempre com TLS. Este módulo não registra mensagens nem senhas.

A porta 465 já abre a conexão cifrada; nas outras o STARTTLS é obrigatório. Se o servidor
não oferecer TLS, ou o certificado não conferir, nada é enviado.
"""
import os
import smtplib
import socket
import ssl
from email.message import EmailMessage
from email.utils import formatdate
from urllib.parse import urlsplit

PRAZO = 10  # segundos para cada conversa com o servidor


def _endereco_publico(valor: str) -> str | None:
    """Só https, porque o link dá acesso à conta. http vale apenas neste computador."""
    valor = valor.strip().rstrip("/")
    try:
        partes = urlsplit(valor)
    except ValueError:
        return None
    local = partes.scheme == "http" and partes.hostname in ("localhost", "127.0.0.1")
    if not partes.hostname or partes.query or partes.fragment or not (partes.scheme == "https" or local):
        return None
    return valor


def endereco_do_site() -> str | None:
    """Para links de divulgação: ESTANQUE_URL ou, na Vercel, o endereço de produção."""
    if valor := _endereco_publico(os.getenv("ESTANQUE_URL", "")):
        return valor
    producao = os.getenv("VERCEL_PROJECT_PRODUCTION_URL", "").strip()
    return _endereco_publico(f"https://{producao}") if producao else None


VARIAVEIS = {"host": "SMTP_HOST", "usuario": "SMTP_USUARIO", "senha": "SMTP_SENHA",
             "remetente": "SMTP_REMETENTE", "url": "ESTANQUE_URL"}


def _ler() -> dict:
    """Os valores atuais; o que falta ou não vale fica vazio."""
    dados = {nome: os.getenv(variavel, "").strip() for nome, variavel in VARIAVEIS.items()}
    dados["url"] = _endereco_publico(dados["url"])
    porta = os.getenv("SMTP_PORT", "").strip() or "587"
    dados["porta"] = int(porta) if porta.isdecimal() else 0
    return dados


def faltando() -> list[str]:
    """Nomes das variáveis vazias ou inválidas. Nunca os valores."""
    dados = _ler()
    nomes = [variavel for nome, variavel in VARIAVEIS.items() if not dados[nome]]
    return nomes if dados["porta"] else [*nomes, "SMTP_PORT"]


def configuracao() -> dict | None:
    """Lida a cada pedido. None quando falta algo ou há um valor inválido."""
    dados = _ler()
    return dados if all(dados.values()) else None


def enviar(dados: dict, para: str, assunto: str, texto: str) -> None:
    """`dados` vem de configuracao(). Qualquer falha vira exceção."""
    mensagem = EmailMessage()
    mensagem["From"], mensagem["To"], mensagem["Subject"] = dados["remetente"], para, assunto
    mensagem["Date"] = formatdate()
    mensagem.set_content(texto)

    tls = ssl.create_default_context()  # confere o certificado e o nome do servidor
    direto = dados["porta"] == 465
    if direto:
        servidor = smtplib.SMTP_SSL(dados["host"], dados["porta"], timeout=PRAZO, context=tls)
    else:
        servidor = smtplib.SMTP(dados["host"], dados["porta"], timeout=PRAZO)
    with servidor:
        if not direto:
            servidor.starttls(context=tls)  # levanta exceção se o servidor não tiver TLS
        servidor.login(dados["usuario"], dados["senha"])
        servidor.send_message(mensagem, to_addrs=[para])


def motivo(erro: Exception) -> str:
    """Só o tipo e o código: o texto do erro pode trazer o e-mail ou dados do servidor."""
    return f"{type(erro).__name__} {getattr(erro, 'smtp_code', '')}".strip()


def explicar(erro: Exception) -> str:
    """O que dizer ao administrador quando um envio falha."""
    sem_conexao = (TimeoutError, ConnectionError, socket.gaierror, smtplib.SMTPServerDisconnected,
                   smtplib.SMTPConnectError)
    if isinstance(erro, smtplib.SMTPAuthenticationError):
        texto = ("O servidor de e-mail recusou o usuário ou a senha. No Gmail, SMTP_SENHA precisa ser "
                 "a senha de app (16 letras, sem espaços), não a senha normal.")
    elif isinstance(erro, smtplib.SMTPSenderRefused):
        texto = "O servidor recusou o remetente. Confira SMTP_REMETENTE."
    elif isinstance(erro, smtplib.SMTPRecipientsRefused):
        texto = "O servidor recusou o endereço de destino. Confira o e-mail da conta."
    elif isinstance(erro, (smtplib.SMTPNotSupportedError, ssl.SSLError)):
        texto = "Não foi possível abrir uma conexão segura. Confira SMTP_HOST e SMTP_PORT."
    elif isinstance(erro, sem_conexao):
        texto = "Não consegui falar com o servidor de e-mail. Confira SMTP_HOST e SMTP_PORT."
    else:
        texto = "O envio falhou. Confira as variáveis SMTP_* e publique o site de novo."
    return f"{texto} (detalhe técnico: {motivo(erro)})"
