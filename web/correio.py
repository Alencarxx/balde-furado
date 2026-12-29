"""Envio de e-mail por SMTP, sempre com TLS. Este módulo não registra mensagens nem senhas.

A porta 465 já abre a conexão cifrada; nas outras o STARTTLS é obrigatório. Se o servidor
não oferecer TLS, ou o certificado não conferir, nada é enviado.
"""
import os
import smtplib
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


def configuracao() -> dict | None:
    """Lida a cada pedido. None quando falta algo ou há um valor inválido."""
    dados = {nome: os.getenv(variavel, "").strip() for nome, variavel in (
        ("host", "SMTP_HOST"), ("usuario", "SMTP_USUARIO"), ("senha", "SMTP_SENHA"),
        ("remetente", "SMTP_REMETENTE"))}
    dados["url"] = _endereco_publico(os.getenv("ESTANQUE_URL", ""))
    porta = os.getenv("SMTP_PORT", "").strip() or "587"
    dados["porta"] = int(porta) if porta.isdecimal() else 0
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
