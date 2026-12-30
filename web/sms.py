"""Envio de SMS pela Twilio, só com a biblioteca padrão. Este módulo não registra nada.

Todo o que é do provedor fica aqui: para trocar, reescreva `configuracao`, `faltando`,
`enviar` e `explicar`, mantendo o que cada uma devolve.
"""
import base64
import json
import os
import re
import urllib.error
import urllib.request
from urllib.parse import urlencode

PRAZO = 10  # segundos para a conversa com a Twilio
VARIAVEIS = ("TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_REMETENTE")
ENDERECO = "https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"


class ErroSMS(Exception):
    """Falha no envio. Leva só números: o texto da Twilio pode repetir o telefone."""

    def __init__(self, status: int = 0, codigo: int = 0, tipo: str = ""):
        super().__init__(" ".join(str(p) for p in (tipo or "HTTP", status or "", codigo or "") if p))
        self.status, self.codigo = status, codigo


def _valores() -> dict:
    return {nome: os.getenv(nome, "").strip() for nome in VARIAVEIS}


def faltando() -> list[str]:
    """Nomes das variáveis vazias ou inválidas. Nunca os valores."""
    valores = _valores()
    if not re.fullmatch(r"AC[0-9A-Za-z]+", valores["TWILIO_ACCOUNT_SID"]):
        valores["TWILIO_ACCOUNT_SID"] = ""  # o SID entra no endereço: só letras e números
    return [nome for nome, valor in valores.items() if not valor]


def configuracao() -> dict | None:
    """Lida a cada pedido. None quando o SMS está desligado.

    `chave` é o segredo com que os códigos são embaralhados antes de ir para o banco.
    """
    if faltando():
        return None
    valores = _valores()
    return {"sid": valores["TWILIO_ACCOUNT_SID"], "chave": valores["TWILIO_AUTH_TOKEN"],
            "remetente": valores["TWILIO_REMETENTE"]}


def enviar(dados: dict, para: str, texto: str) -> None:
    """`dados` vem de configuracao(); `para` no formato +5511999999999. Falha vira ErroSMS."""
    remetente = dados["remetente"]
    # Um "Messaging Service" da Twilio começa com MG e vai em outro campo.
    origem = "MessagingServiceSid" if re.fullmatch(r"MG[0-9a-fA-F]{32}", remetente) else "From"
    # ValidityPeriod: um código que ficou na fila além da validade não é mais entregue.
    corpo = urlencode({"To": para, origem: remetente, "Body": texto, "ValidityPeriod": 600})
    pedido = urllib.request.Request(ENDERECO.format(sid=dados["sid"]), corpo.encode(), method="POST")
    credencial = base64.b64encode(f"{dados['sid']}:{dados['chave']}".encode()).decode()
    # "unredirected": a senha não segue para outro endereço num redirecionamento.
    pedido.add_unredirected_header("Authorization", f"Basic {credencial}")
    try:
        with urllib.request.urlopen(pedido, timeout=PRAZO):  # o certificado é conferido
            pass
    except urllib.error.HTTPError as erro:
        raise ErroSMS(erro.code, _codigo_da_twilio(erro)) from None
    except Exception as erro:
        raise ErroSMS(tipo=type(erro).__name__) from None


def _codigo_da_twilio(erro) -> int:
    try:
        return int(json.loads(erro.read()).get("code", 0))
    except Exception:  # corpo vazio ou que não é JSON
        return 0


def explicar(erro: ErroSMS) -> str:
    """O que dizer ao administrador. Os códigos são os da Twilio."""
    if erro.status == 401 or erro.codigo == 20003:
        motivo = "A Twilio recusou o acesso. Confira TWILIO_ACCOUNT_SID e TWILIO_AUTH_TOKEN."
    elif erro.codigo in (10002, 14111, 21608):
        motivo = ("A conta da Twilio parece ser de teste, que só envia os textos prontos dela. "
                  "Ative a conta paga.")
    elif erro.codigo == 21408:
        motivo = "O envio para o país deste número está desligado na Twilio (Geo Permissions)."
    elif erro.codigo in (21211, 21614):
        motivo = "A Twilio não aceitou o número. Confira se é um celular."
    elif erro.status == 0:
        motivo = "Não consegui falar com a Twilio. Tente de novo em alguns minutos."
    else:
        motivo = "A Twilio recusou o envio. Confira TWILIO_REMETENTE e o registro de mensagens dela."
    return f"{motivo} (detalhe técnico: {erro})"
