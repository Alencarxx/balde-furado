"""Senhas, sessões, recuperação de senha, CSRF e chaves de API. Só hashes vão para o banco."""
import base64
import hashlib
import hmac
import os
import secrets
import sqlite3
import time

import psycopg
from fastapi import Depends, HTTPException, Request

from web.banco import banco

COOKIE = "estanque_sessao"
# Só a aparência: faz a tela de entrar seguir o tema de quem usou este navegador.
COOKIE_TEMA = "estanque_tema"
TEMAS = {"sistema": "Seguir o computador", "claro": "Claro", "escuro": "Escuro"}
DURACAO_SESSAO = 8 * 3600
JANELA_FALHAS = 15 * 60
MAX_FALHAS_CONTA = 5
MAX_FALHAS_IP = 30
VALIDADE_RECUPERACAO = 30 * 60
MAX_PEDIDOS_EMAIL = 3  # pedidos de senha nova dentro de JANELA_FALHAS
MAX_PEDIDOS_IP = 10
SENHA_MINIMA = 12
SENHA_ATUAL_ERRADA = "Senha atual incorreta, ou muitas tentativas. Aguarde alguns minutos."
_SCRYPT = {"n": 2**15, "r": 8, "p": 1, "maxmem": 64 * 1024 * 1024}


class PrecisaEntrar(Exception):
    """Sem sessão válida: a aplicação redireciona para /entrar."""


class PrecisaTrocarSenha(Exception):
    """Senha provisória: a aplicação redireciona para /trocar-senha."""


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def problema_na_senha(senha: str) -> str | None:
    """O motivo para recusar uma senha nova, ou None. Não custa nada, ao contrário do resumo."""
    if len(senha) < SENHA_MINIMA or len(senha) > 200:
        return f"A senha deve ter de {SENHA_MINIMA} a 200 caracteres."
    return None


def gerar_hash_senha(senha: str) -> str:
    if problema := problema_na_senha(senha):
        raise ValueError(problema)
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
    preferencia = con.execute("SELECT tema FROM preferencias WHERE usuario_id = ?", (usuario_id,)).fetchone()
    gravar_cookie_tema(resposta, preferencia["tema"] if preferencia else "sistema")


def gravar_cookie_tema(resposta, tema: str) -> None:
    resposta.set_cookie(
        COOKIE_TEMA, tema, max_age=365 * 86400, httponly=True, samesite="lax", path="/",
        secure=_cookie_seguro(),
    )


def salvar_tema(con, usuario_id: int, tema: str) -> None:
    """`tema` precisa ser uma das chaves de TEMAS."""
    con.execute("INSERT INTO preferencias (usuario_id, tema) VALUES (?, ?) "
                "ON CONFLICT (usuario_id) DO UPDATE SET tema = excluded.tema", (usuario_id, tema))


def salvar_menu(con, usuario_id: int, recolhido: bool) -> None:
    con.execute("INSERT INTO preferencias (usuario_id, menu_recolhido) VALUES (?, ?) "
                "ON CONFLICT (usuario_id) DO UPDATE SET menu_recolhido = excluded.menu_recolhido",
                (usuario_id, int(recolhido)))


def fechar_sessao(con, request: Request, resposta) -> None:
    con.execute("DELETE FROM sessoes WHERE token_hash = ?", (_hash_token(request.cookies.get(COOKIE, "")),))
    resposta.delete_cookie(COOKIE, path="/", secure=_cookie_seguro())


def encerrar_sessoes(con, usuario_id: int) -> None:
    """Chame ao desativar o usuário ou trocar/redefinir a senha.

    Também cancela os links e os códigos por SMS ainda não usados. Os códigos de
    recuperação continuam: só mudam quando o administrador gera outros.
    """
    con.execute("DELETE FROM sessoes WHERE usuario_id = ?", (usuario_id,))
    con.execute("DELETE FROM recuperacoes WHERE usuario_id = ?", (usuario_id,))
    con.execute("DELETE FROM codigos_sms WHERE usuario_id = ?", (usuario_id,))


def encerrar_outras_sessoes(con, request: Request, usuario_id: int) -> int:
    """Mantém só a sessão deste navegador. Devolve quantas foram encerradas."""
    return con.execute(
        "DELETE FROM sessoes WHERE usuario_id = ? AND token_hash <> ?",
        (usuario_id, _hash_token(request.cookies.get(COOKIE, ""))),
    ).rowcount


def contar_sessoes(con, usuario_id: int) -> int:
    return con.execute("SELECT COUNT(*) FROM sessoes WHERE usuario_id = ? AND expira_em > ?",
                       (usuario_id, time.time())).fetchone()[0]


def trocar_senha_propria(con, usuario, senha_atual: str, nova_senha: str, confirmacao: str,
                         ip: str) -> str | None:
    """A troca de senha feita pelo próprio usuário. Devolve o motivo da recusa, ou None.

    Quando grava, derruba todas as sessões dele: abra uma nova para este navegador.
    """
    # `autenticar` também limita as tentativas de adivinhar a senha atual.
    if autenticar(con, usuario["email"], senha_atual, ip) is None:
        return SENHA_ATUAL_ERRADA
    if nova_senha != confirmacao:
        return "A confirmação não é igual à nova senha."
    if nova_senha == senha_atual:
        return "A nova senha deve ser diferente da atual."
    try:
        novo_hash = gerar_hash_senha(nova_senha)
    except ValueError as erro:
        return str(erro)
    con.execute("UPDATE usuarios SET senha_hash = ?, trocar_senha = 0 WHERE id = ?",
                (novo_hash, usuario["id"]))
    encerrar_sessoes(con, usuario["id"])
    return None


def trocar_email(con, usuario_id: int, email: str) -> bool:
    """False se o e-mail já é de outra conta. Depois de trocar, chame encerrar_sessoes."""
    try:
        con.execute("UPDATE usuarios SET email = ? WHERE id = ?", (email, usuario_id))
    except (sqlite3.IntegrityError, psycopg.IntegrityError):
        return False
    return True


def dentro_do_limite(con, *limites: tuple[str, int]) -> bool:
    """Conta um pedido em cada (chave, máximo), dentro de JANELA_FALHAS. False se um estourou.

    Usa a tabela `falhas_login`, com chaves próprias. Cada pedido é gravado antes de
    contado, para que pedidos simultâneos não passem todos do limite. Depois do primeiro
    limite estourado, as chaves seguintes não são gastas.
    """
    agora = time.time()
    con.execute("DELETE FROM falhas_login WHERE quando < ?", (agora - JANELA_FALHAS,))
    for chave, maximo in limites:
        con.execute("INSERT INTO falhas_login VALUES (?, ?)", (chave, agora))
        if con.execute("SELECT COUNT(*) FROM falhas_login WHERE chave = ?", (chave,)).fetchone()[0] > maximo:
            con.execute("DELETE FROM falhas_login WHERE chave = ? AND quando = ?", (chave, agora))
            return False
    return True


def permitir_recuperacao(con, email: str, ip: str) -> bool:
    """Limita os pedidos de link por IP e por e-mail, exista a conta ou não."""
    # O IP vem primeiro: um IP bloqueado não gasta a cota do e-mail de outra pessoa.
    return dentro_do_limite(con, (f"rec-ip:{ip}", MAX_PEDIDOS_IP), (f"rec-email:{email}", MAX_PEDIDOS_EMAIL))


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
    gravar_senha_recuperada(con, usuario, novo_hash, ip)
    return True


def gravar_senha_recuperada(con, usuario, novo_hash: str, ip: str) -> None:
    """Depois de provada a identidade: troca a senha e derruba sessões, links e códigos por SMS."""
    con.execute("UPDATE usuarios SET senha_hash = ?, trocar_senha = 0 WHERE id = ?",
                (novo_hash, usuario["id"]))
    encerrar_sessoes(con, usuario["id"])
    # Quem errou a senha várias vezes antes de pedir outra não fica bloqueado.
    con.execute("DELETE FROM falhas_login WHERE chave = ?", (f"conta:{usuario['email']}|{ip}",))


def sessao_atual(request: Request, con=Depends(banco)):
    """Usuário com sessão válida, mesmo com senha provisória. Inclui `csrf`."""
    usuario = con.execute(
        """SELECT u.id, u.nome, u.email, u.papel, u.empresa_id, u.trocar_senha, u.criado_em,
                  e.nome AS empresa_nome, s.csrf,
                  COALESCE(p.tema, 'sistema') AS tema, COALESCE(p.menu_recolhido, 0) AS menu_recolhido
           FROM sessoes s JOIN usuarios u ON u.id = s.usuario_id
           LEFT JOIN empresas e ON e.id = u.empresa_id
           LEFT JOIN preferencias p ON p.usuario_id = u.id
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
