"""Recuperação do administrador: códigos guardados e códigos por SMS.

No banco ficam só os resumos dos códigos. Nada aqui vale para contas de cliente.
"""
import hashlib
import hmac
import re
import secrets
import time

QUANTOS_CODIGOS = 10
# Sem 0, 1, I, L, O e U, que se confundem ao copiar do papel. 16 letras: cerca de 78 bits.
ALFABETO = "23456789ABCDEFGHJKMNPQRSTVWXYZ"
VALIDADE_SMS = 10 * 60
MAX_TENTATIVAS_SMS = 5
# Cada SMS custa dinheiro. Os limites contam numa janela de 1 hora, e o total em 24 horas.
MAX_SMS_CONTA = 3
MAX_SMS_IP = 5
MAX_SMS_DIA = 20
HORA, DIA = 3600, 24 * 3600


def admin_por_email(con, email: str):
    """O administrador ativo com esse e-mail, ou None."""
    return con.execute(
        "SELECT id, email, empresa_id FROM usuarios WHERE email = ? AND papel = 'admin' AND ativo = 1",
        (email,),
    ).fetchone()


# Códigos de recuperação

def _resumo_do_codigo(codigo: str) -> str:
    """Aceita o código digitado com ou sem traços e espaços, em qualquer caixa."""
    limpo = re.sub(r"[\s-]", "", codigo[:100]).upper()
    return hashlib.sha256(f"codigo-de-recuperacao:{limpo}".encode()).hexdigest()


def gerar_codigos(con, usuario_id: int) -> list[str]:
    """Apaga os anteriores e devolve os novos, que só podem ser mostrados nesta hora."""
    codigos = []
    for _ in range(QUANTOS_CODIGOS):
        letras = "".join(secrets.choice(ALFABETO) for _ in range(16))
        codigos.append("-".join(letras[i:i + 4] for i in range(0, 16, 4)))
    con.execute("DELETE FROM codigos_recuperacao WHERE usuario_id = ?", (usuario_id,))
    for codigo in codigos:
        con.execute("INSERT INTO codigos_recuperacao (codigo_hash, usuario_id) VALUES (?, ?)",
                    (_resumo_do_codigo(codigo), usuario_id))
    return codigos


def contar_codigos(con, usuario_id: int) -> int:
    return con.execute("SELECT COUNT(*) FROM codigos_recuperacao WHERE usuario_id = ?",
                       (usuario_id,)).fetchone()[0]


def usar_codigo(con, usuario_id: int, codigo: str) -> bool:
    """Gasta o código. O DELETE garante o uso único entre pedidos simultâneos."""
    return bool(con.execute(
        "DELETE FROM codigos_recuperacao WHERE usuario_id = ? AND codigo_hash = ? RETURNING usuario_id",
        (usuario_id, _resumo_do_codigo(codigo)),
    ).fetchall())


# Telefone

def normalizar_numero(texto: str) -> str | None:
    """Formato internacional (+5511999999999). Sem o "+", o número é tratado como do Brasil."""
    numero = re.sub(r"[\s().-]", "", texto.strip()[:40])
    if not numero.startswith("+"):
        numero = "+55" + numero
    if not re.fullmatch(r"\+[1-9][0-9]{7,14}", numero):
        return None
    if numero.startswith("+55") and not re.fullmatch(r"\+55[1-9][0-9]9[0-9]{8}", numero):
        return None  # no Brasil, só celular: DDD, 9 e mais 8 algarismos
    return numero


def mascarar(numero: str) -> str:
    return f"{numero[:3]} ••••• {numero[-4:]}"


def telefone_de(con, usuario_id: int) -> str | None:
    linha = con.execute("SELECT numero FROM telefones WHERE usuario_id = ?", (usuario_id,)).fetchone()
    return linha["numero"] if linha else None


def salvar_telefone(con, usuario_id: int, numero: str) -> None:
    con.execute("INSERT INTO telefones (usuario_id, numero) VALUES (?, ?) "
                "ON CONFLICT (usuario_id) DO UPDATE SET numero = excluded.numero", (usuario_id, numero))


def remover_telefone(con, usuario_id: int) -> None:
    con.execute("DELETE FROM telefones WHERE usuario_id = ?", (usuario_id,))
    con.execute("DELETE FROM codigos_sms WHERE usuario_id = ?", (usuario_id,))


# Códigos por SMS

def reservar_envio(con, chave: str, maximo: int, janela: int = HORA) -> bool:
    """Conta um envio em `chave`. False quando ela já chegou ao máximo na janela.

    Grava antes de contar, para que pedidos simultâneos não passem todos do limite.
    """
    agora = time.time()
    con.execute("DELETE FROM envios_sms WHERE quando < ?", (agora - DIA,))
    con.execute("INSERT INTO envios_sms (chave, quando) VALUES (?, ?)", (chave, agora))
    usados = con.execute("SELECT COUNT(*) FROM envios_sms WHERE chave = ? AND quando > ?",
                         (chave, agora - janela)).fetchone()[0]
    if usados <= maximo:
        return True
    con.execute("DELETE FROM envios_sms WHERE chave = ? AND quando = ?", (chave, agora))
    return False


def reservar_total(con) -> bool:
    """O teto do dia para o site inteiro. Chame só quando um SMS for mesmo sair."""
    return reservar_envio(con, "total", MAX_SMS_DIA, DIA)


def _resumo_sms(chave: str, usuario_id: int, finalidade: str, codigo: str) -> str:
    # HMAC com segredo de fora do banco: 6 algarismos seriam adivinhados de um resumo simples.
    return hmac.new(chave.encode(), f"{usuario_id}:{finalidade}:{codigo}".encode(), hashlib.sha256).hexdigest()


def criar_codigo_sms(con, chave: str, usuario_id: int, finalidade: str, numero: str) -> str:
    """O código novo substitui o anterior da mesma finalidade, com as tentativas zeradas."""
    codigo = f"{secrets.randbelow(10**6):06d}"
    con.execute(
        """INSERT INTO codigos_sms (usuario_id, finalidade, codigo_hash, numero, expira_em, tentativas)
           VALUES (?, ?, ?, ?, ?, 0)
           ON CONFLICT (usuario_id, finalidade) DO UPDATE SET codigo_hash = excluded.codigo_hash,
               numero = excluded.numero, expira_em = excluded.expira_em, tentativas = 0""",
        (usuario_id, finalidade, _resumo_sms(chave, usuario_id, finalidade, codigo), numero,
         time.time() + VALIDADE_SMS),
    )
    return codigo


def apagar_codigo_sms(con, usuario_id: int, finalidade: str) -> None:
    con.execute("DELETE FROM codigos_sms WHERE usuario_id = ? AND finalidade = ?", (usuario_id, finalidade))


def numero_pendente(con, usuario_id: int) -> str | None:
    """O celular que ainda espera o código de confirmação."""
    linha = con.execute(
        """SELECT numero FROM codigos_sms WHERE usuario_id = ? AND finalidade = 'cadastro'
           AND expira_em > ? AND tentativas < ?""",
        (usuario_id, time.time(), MAX_TENTATIVAS_SMS),
    ).fetchone()
    return linha["numero"] if linha else None


def usar_codigo_sms(con, chave: str, usuario_id: int, finalidade: str, codigo: str) -> str | None:
    """Gasta uma tentativa. Devolve o número para onde o código foi, se ele conferir."""
    # A tentativa é contada antes da comparação: pedidos simultâneos não passam de 5.
    linhas = con.execute(
        """UPDATE codigos_sms SET tentativas = tentativas + 1
           WHERE usuario_id = ? AND finalidade = ? AND expira_em > ? AND tentativas < ?
           RETURNING codigo_hash""",
        (usuario_id, finalidade, time.time(), MAX_TENTATIVAS_SMS),
    ).fetchall()
    resumo = _resumo_sms(chave, usuario_id, finalidade, re.sub(r"\s", "", codigo[:20]))
    if not linhas or not hmac.compare_digest(linhas[0]["codigo_hash"], resumo):
        return None
    apagadas = con.execute(
        "DELETE FROM codigos_sms WHERE usuario_id = ? AND finalidade = ? AND codigo_hash = ? RETURNING numero",
        (usuario_id, finalidade, resumo),
    ).fetchall()
    return apagadas[0]["numero"] if apagadas else None
