"""Senhas, sessões, recuperação de senha, CSRF e chaves de API. Só hashes vão para o banco."""
import base64
import hashlib
import hmac
import os
import secrets
import time

from fastapi import Depends, HTTPException, Request

from web.banco import banco

COOKIE = "estanque_sessao"
DURACAO_SESSAO = 8 * 3600
JANELA_FALHAS = 15 * 60
MAX_FALHAS_CONTA = 5
MAX_FALHAS_IP = 30
VALIDADE_RECUPERACAO = 30 * 60
MAX_PEDIDOS_EMAIL = 3  # pedidos de senha nova dentro de JANELA_FALHAS
MAX_PEDIDOS_IP = 10
SENHA_MINIMA = 12
_SCRYPT = {"n": 2**15, "r": 8, "p": 1, "maxmem": 64 * 1024 * 1024}


class PrecisaEntrar(Exception):
    """Sem sessão válida: a aplicação redireciona para /entrar."""


class PrecisaTrocarSenha(Exception):
    """Senha provisória: a aplicação redireciona para /trocar-senha."""


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def gerar_hash_senha(senha: str) -> str:
    if len(senha) < SENHA_MINIMA or len(senha) > 200:
        raise ValueError(f"A senha deve ter de {SENHA_MINIMA} a 200 caracteres.")
    sal = secrets.token_bytes(16)
    resumo = hashlib.scrypt(senha.encode(), salt=sal, **_SCRYPT)
    return base64.b64encode(sal).decode() + "$" + base64.b64encode(resumo).decode()


def conferir_senha(senha: str, guardado: str) -> bool:
    sal, resumo = (base64.b64decode(p) for p in guardado.split("$"))
    calculado = hashlib.scrypt(senha[:200].encode(), salt=sal, **_SCRYPT)
    return hmac.compare_digest(calculado, resumo)


# Mantém o tempo de resposta parecido quando o e-mail não existe.
_HASH_FALSO = gerar_hash_senha(secrets.token_urlsafe(24))


def gerar_senha_provisoria() -> str:
    return secrets.token_urlsafe(12)


def autenticar(con, email: str, senha: str, ip: str):
    """Devolve o usuário, ou None. O motivo da recusa nunca é informado."""
    email = email.strip().lower()
    agora = time.time()
    con.execute("DELETE FROM falhas_login WHERE quando < ?", (agora - JANELA_FALHAS,))
    chave_conta, chave_ip = f"conta:{email}|{ip}", f"ip:{ip}"

    def falhas(chave):
        return con.execute("SELECT COUNT(*) FROM falhas_login WHERE chave = ?", (chave,)).fetchone()[0]

    if falhas(chave_conta) >= MAX_FALHAS_CONTA or falhas(chave_ip) >= MAX_FALHAS_IP:
        return None
    usuario = con.execute(
        """SELECT u.* FROM usuarios u LEFT JOIN empresas e ON e.id = u.empresa_id
           WHERE u.email = ? AND u.ativo = 1 AND (u.papel = 'admin' OR e.ativa = 1)""",
        (email,),
    ).fetchone()
    confere = conferir_senha(senha, usuario["senha_hash"] if usuario else _HASH_FALSO)
    if usuario and confere:
        con.execute("DELETE FROM falhas_login WHERE chave = ?", (chave_conta,))
        return usuario
    con.execute("INSERT INTO falhas_login VALUES (?, ?), (?, ?)", (chave_conta, agora, chave_ip, agora))
    return None


def _cookie_seguro() -> bool:
    return bool(os.getenv("VERCEL")) or os.getenv("ESTANQUE_HTTPS") == "1"


def abrir_sessao(con, resposta, usuario_id: int) -> None:
    token = secrets.token_urlsafe(32)
    con.execute("DELETE FROM sessoes WHERE expira_em < ?", (time.time(),))
    con.execute(
        "INSERT INTO sessoes VALUES (?, ?, ?, ?)",
        (_hash_token(token), usuario_id, secrets.token_urlsafe(32), time.time() + DURACAO_SESSAO),
    )
    resposta.set_cookie(
        COOKIE, token, max_age=DURACAO_SESSAO, httponly=True, samesite="lax", path="/",
        secure=_cookie_seguro(),
    )


def fechar_sessao(con, request: Request, resposta) -> None:
    con.execute("DELETE FROM sessoes WHERE token_hash = ?", (_hash_token(request.cookies.get(COOKIE, "")),))
    resposta.delete_cookie(COOKIE, path="/", secure=_cookie_seguro())


def encerrar_sessoes(con, usuario_id: int) -> None:
    """Chame ao desativar o usuário ou trocar/redefinir a senha.

    Também cancela os links de "esqueci minha senha" ainda não usados.
    """
    con.execute("DELETE FROM sessoes WHERE usuario_id = ?", (usuario_id,))
    con.execute("DELETE FROM recuperacoes WHERE usuario_id = ?", (usuario_id,))


def permitir_recuperacao(con, email: str, ip: str) -> bool:
    """Limita os pedidos por IP e por e-mail, exista a conta ou não.

    Usa a tabela `falhas_login`, com chaves próprias. Cada pedido é gravado antes de
    contado, para que pedidos simultâneos não passem todos do limite.
    """
    agora = time.time()
    con.execute("DELETE FROM falhas_login WHERE quando < ?", (agora - JANELA_FALHAS,))
    # O IP vem primeiro: um IP bloqueado não gasta a cota do e-mail de outra pessoa.
    for chave, maximo in ((f"rec-ip:{ip}", MAX_PEDIDOS_IP), (f"rec-email:{email}", MAX_PEDIDOS_EMAIL)):
        con.execute("INSERT INTO falhas_login VALUES (?, ?)", (chave, agora))
        if con.execute("SELECT COUNT(*) FROM falhas_login WHERE chave = ?", (chave,)).fetchone()[0] > maximo:
            con.execute("DELETE FROM falhas_login WHERE chave = ? AND quando = ?", (chave, agora))
            return False
    return True


def criar_recuperacao(con, email: str):
    """(usuário, token) para uma conta que pode entrar; senão, None. O token anterior deixa de valer."""
    con.execute("DELETE FROM recuperacoes WHERE expira_em < ?", (time.time(),))
    usuario = con.execute(
        """SELECT u.id, u.email, u.empresa_id FROM usuarios u LEFT JOIN empresas e ON e.id = u.empresa_id
           WHERE u.email = ? AND u.ativo = 1 AND (u.papel = 'admin' OR e.ativa = 1)""",
        (email,),
    ).fetchone()
    if usuario is None:
        return None
    token = secrets.token_urlsafe(32)
    con.execute("DELETE FROM recuperacoes WHERE usuario_id = ?", (usuario["id"],))
    con.execute("INSERT INTO recuperacoes VALUES (?, ?, ?)",
                (_hash_token(token), usuario["id"], time.time() + VALIDADE_RECUPERACAO))
    return usuario, token


def usuario_da_recuperacao(con, token: str):
    """Dono de um link ainda válido, ou None. Não gasta o link."""
    return con.execute(
        """SELECT u.id, u.email, u.empresa_id FROM recuperacoes r
           JOIN usuarios u ON u.id = r.usuario_id LEFT JOIN empresas e ON e.id = u.empresa_id
           WHERE r.token_hash = ? AND r.expira_em > ? AND u.ativo = 1
             AND (u.papel = 'admin' OR e.ativa = 1)""",
        (_hash_token(token), time.time()),
    ).fetchone()


def redefinir_senha(con, token: str, usuario, novo_hash: str, ip: str) -> bool:
    """Gasta o link e grava a senha nova. False se o link já foi usado ou venceu.

    `usuario` vem de usuario_da_recuperacao. O DELETE é o que garante o uso único:
    entre dois pedidos simultâneos, só um apaga a linha.
    """
    apagadas = con.execute(
        "DELETE FROM recuperacoes WHERE token_hash = ? AND expira_em > ? RETURNING usuario_id",
        (_hash_token(token), time.time()),
    ).fetchall()
    if not apagadas:
        return False
    con.execute("UPDATE usuarios SET senha_hash = ?, trocar_senha = 0 WHERE id = ?",
                (novo_hash, usuario["id"]))
    encerrar_sessoes(con, usuario["id"])
    # Quem errou a senha várias vezes antes de pedir outra não fica bloqueado.
    con.execute("DELETE FROM falhas_login WHERE chave = ?", (f"conta:{usuario['email']}|{ip}",))
    return True


def sessao_atual(request: Request, con=Depends(banco)):
    """Usuário com sessão válida, mesmo com senha provisória. Inclui `csrf`."""
    usuario = con.execute(
        """SELECT u.id, u.nome, u.email, u.papel, u.empresa_id, u.trocar_senha,
                  e.nome AS empresa_nome, s.csrf
           FROM sessoes s JOIN usuarios u ON u.id = s.usuario_id
           LEFT JOIN empresas e ON e.id = u.empresa_id
           WHERE s.token_hash = ? AND s.expira_em > ? AND u.ativo = 1
             AND (u.papel = 'admin' OR e.ativa = 1)""",
        (_hash_token(request.cookies.get(COOKIE, "")), time.time()),
    ).fetchone()
    if usuario is None:
        raise PrecisaEntrar
    return usuario


def usuario_atual(usuario=Depends(sessao_atual)):
    if usuario["trocar_senha"]:
        raise PrecisaTrocarSenha
    return usuario


def exigir_admin(usuario=Depends(usuario_atual)):
    if usuario["papel"] != "admin":
        raise HTTPException(403, "Acesso restrito.")
    return usuario


def exigir_cliente(usuario=Depends(usuario_atual)):
    if usuario["papel"] != "cliente":
        raise HTTPException(403, "Área das empresas clientes.")
    return usuario


async def verificar_csrf(request: Request, usuario=Depends(sessao_atual)) -> None:
    """Obrigatória em todo POST de página. O formulário envia o campo `csrf`."""
    enviado = (await request.form()).get("csrf", "")
    if not isinstance(enviado, str) or not hmac.compare_digest(enviado.encode(), usuario["csrf"].encode()):
        raise HTTPException(403, "Formulário expirado. Recarregue a página.")


def criar_chave_api(con, empresa_id: int, nome: str) -> str:
    """Devolve a chave completa, que só pode ser mostrada nesta hora."""
    chave = "est_" + secrets.token_urlsafe(32)
    con.execute(
        "INSERT INTO chaves_api (empresa_id, nome, prefixo, chave_hash) VALUES (?, ?, ?, ?)",
        (empresa_id, nome, chave[:10], _hash_token(chave)),
    )
    return chave


def empresa_da_chave(request: Request, con=Depends(banco)) -> int:
    """Dependência da API: `Authorization: Bearer est_...` -> id da empresa."""
    tipo, _, chave = request.headers.get("authorization", "").partition(" ")
    linha = None
    if tipo.lower() == "bearer":
        linha = con.execute(
            """SELECT c.id, c.empresa_id FROM chaves_api c JOIN empresas e ON e.id = c.empresa_id
               WHERE c.chave_hash = ? AND c.revogada_em IS NULL AND e.ativa = 1""",
            (_hash_token(chave.strip()),),
        ).fetchone()
    if linha is None:
        raise HTTPException(401, "Chave de API inválida.", headers={"WWW-Authenticate": "Bearer"})
    con.execute("UPDATE chaves_api SET ultimo_uso = CURRENT_TIMESTAMP WHERE id = ?", (linha["id"],))
    return linha["empresa_id"]
