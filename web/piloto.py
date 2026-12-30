"""Interesse no piloto: o formulário público de /piloto e a lista do administrador.

O que o visitante escreve fica só no banco: não vai para a auditoria, o log nem o e-mail.
Por isso, excluir na administração apaga o único lugar onde o sistema guardou o texto.
"""
import hashlib
import hmac
import ipaddress
import logging
import os
import re
import secrets
from datetime import datetime, timedelta, timezone

from web import correio
from web.banco import auditar
from web.recuperacao import DIA, HORA, reservar_envio
from web.suporte import MAX_AVISADOS, limpar

FAIXAS = {
    "ate_100": "Até 100",
    "101_500": "101 a 500",
    "501_2000": "501 a 2.000",
    "2001_10000": "2.001 a 10.000",
    "mais_10000": "Mais de 10.000",
}
SITUACOES = {"novo": "Novo", "em_conversa": "Em conversa", "encerrado": "Encerrado"}
MIN_NOME = 2
MAX_NOME = 120  # nome e empresa
MAX_EMAIL = 254
MAX_MENSAGEM = 600
# Sem vírgula, "?" ou "&": o endereço vai para um link mailto na administração.
_EMAIL = re.compile(r"[\w.+'-]+@[\w-]+(\.[\w-]+)+")

MAX_POR_ORIGEM = 3  # envios por endereço de rede em 1 hora
MAX_POR_DIA = 50  # envios do site inteiro em 24 horas
GUARDA_DIAS = 365  # o que o texto de consentimento promete
# Mude junto com o texto em templates/piloto/pagina.html: fica gravado em cada envio.
TERMO = "2026-12"
MAX_NA_LISTA = 200

ASSUNTO_EMAIL = "Estanque: novo interesse no piloto"
TEXTO_EMAIL = """Olá!

Alguém preencheu o formulário do piloto. Para ver, entre no sistema:

{link}

Por segurança, os dados do contato não vão por e-mail.
"""

_log = logging.getLogger(__name__)
# Só para o banco local: na Vercel o segredo vem do endereço do banco.
_SEGREDO_LOCAL = secrets.token_bytes(32)


def _uma_linha(texto: str) -> str:
    """Sem quebras de linha nem caracteres de controle."""
    return " ".join("".join(c for c in texto if c.isprintable() or c.isspace()).split())


def conferir(campos: dict) -> tuple[dict, str | None]:
    """(valores limpos, o que dizer ao visitante ou None)."""
    valores = {
        "nome": _uma_linha(campos.get("nome", "")),
        "empresa": _uma_linha(campos.get("empresa", "")),
        "email": campos.get("email", "").strip().lower(),
        "faixa": campos.get("faixa", ""),
        "mensagem": limpar(campos.get("mensagem", "")),
        "consentimento": campos.get("consentimento", ""),
    }
    erro = None
    if not MIN_NOME <= len(valores["nome"]) <= MAX_NOME:
        erro = f"Informe o seu nome, com {MIN_NOME} a {MAX_NOME} caracteres."
    elif not MIN_NOME <= len(valores["empresa"]) <= MAX_NOME:
        erro = f"Informe o nome da empresa, com {MIN_NOME} a {MAX_NOME} caracteres."
    elif len(valores["email"]) > MAX_EMAIL or not _EMAIL.fullmatch(valores["email"]):
        erro = "Confira o e-mail. Ele deve ser como nome@empresa.com.br."
    elif valores["faixa"] and valores["faixa"] not in FAIXAS:
        erro = "Escolha uma das faixas de clientes, ou deixe em branco."
    elif len(valores["mensagem"]) > MAX_MENSAGEM:
        erro = f"A mensagem tem {len(valores['mensagem'])} caracteres. O limite é de {MAX_MENSAGEM}."
    elif valores["consentimento"] != "sim":
        erro = "Para enviar, marque a caixa que autoriza guardar o seu contato."
    return valores, erro


def _resumo_da_origem(ip: str) -> str:
    """Resumo com segredo de fora do banco: um resumo simples de IP seria fácil de reverter."""
    try:
        endereco = ipaddress.ip_address(ip)
        if endereco.version == 6:  # um visitante costuma ter a rede /64 inteira
            ip = str(ipaddress.ip_network(f"{ip}/64", strict=False).network_address)
    except ValueError:
        pass
    url = os.getenv("DATABASE_URL") or os.getenv("POSTGRES_URL")
    segredo = hashlib.sha256(f"piloto:{url}".encode()).digest() if url else _SEGREDO_LOCAL
    return hmac.new(segredo, ip.encode(), hashlib.sha256).hexdigest()[:32]


def dentro_do_limite(con, ip: str) -> bool:
    """Conta um envio. A origem vem primeiro: quem está bloqueado não gasta o teto de todos.

    Usa a tabela `envios_sms`, com chaves próprias.
    """
    return (reservar_envio(con, f"piloto:{_resumo_da_origem(ip)}", MAX_POR_ORIGEM, HORA)
            and reservar_envio(con, "piloto-total", MAX_POR_DIA, DIA))


def apagar_vencidos(con) -> None:
    """Cumpre o prazo de guarda. Não há agendador: chamada quando a tabela é usada."""
    limite = datetime.now(timezone.utc) - timedelta(days=GUARDA_DIAS)
    con.execute("DELETE FROM interessados WHERE criado_em < ?", (limite.strftime("%Y-%m-%d %H:%M:%S"),))


def gravar(con, valores: dict) -> int:
    """`valores` vem de conferir(), sem erro."""
    apagar_vencidos(con)
    numero = con.execute(
        """INSERT INTO interessados (nome, empresa, email, faixa, mensagem, termo)
           VALUES (?, ?, ?, ?, ?, ?) RETURNING id""",
        (valores["nome"], valores["empresa"], valores["email"], valores["faixa"], valores["mensagem"],
         TERMO),
    ).fetchone()[0]
    auditar(con, "interesse no piloto recebido", detalhe=f"interessado {numero}")
    return numero


def avisar_administradores(con, numero: int) -> None:
    """Nunca lança exceção: o contato já está gravado. O e-mail não leva nada do visitante."""
    try:
        dados = correio.configuracao()
        if dados is None:
            return
        texto = TEXTO_EMAIL.format(link=f"{dados['url']}/admin/interessados")
        for linha in con.execute(
            "SELECT email FROM usuarios WHERE papel = 'admin' AND ativo = 1 ORDER BY id LIMIT ?",
            (MAX_AVISADOS,),
        ).fetchall():
            correio.enviar(dados, linha["email"], ASSUNTO_EMAIL, texto)
    except Exception as erro:
        motivo = correio.motivo(erro)
        _log.error("Falha no aviso do interessado %s: %s", numero, motivo)
        auditar(con, "falha no aviso do piloto", detalhe=f"interessado {numero}: {motivo}")


# Administração

def contar(con, situacao: str) -> int:
    return con.execute("SELECT COUNT(*) FROM interessados WHERE situacao = ?", (situacao,)).fetchone()[0]


def lista(con):
    """Os novos primeiro, depois os em conversa; dentro de cada um, do mais recente."""
    return con.execute(
        """SELECT * FROM interessados
           ORDER BY CASE situacao WHEN 'novo' THEN 0 WHEN 'em_conversa' THEN 1 ELSE 2 END, id DESC
           LIMIT ?""",
        (MAX_NA_LISTA,),
    ).fetchall()


def mudar_situacao(con, admin_id: int, numero: int, situacao: str) -> bool:
    """`situacao` é uma chave de SITUACOES. False se o registro não existe."""
    mudou = con.execute("UPDATE interessados SET situacao = ? WHERE id = ?", (situacao, numero)).rowcount
    if mudou:
        auditar(con, "situação do interessado", admin_id, detalhe=f"interessado {numero}: {situacao}")
    return bool(mudou)


def excluir(con, admin_id: int, numero: int) -> bool:
    """Apaga a linha, sem marcação de "excluído"."""
    apagou = con.execute("DELETE FROM interessados WHERE id = ?", (numero,)).rowcount
    if apagou:
        auditar(con, "interessado excluído", admin_id, detalhe=f"interessado {numero}")
    return bool(apagou)
