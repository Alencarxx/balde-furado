import os
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import make_conninfo

from web.banco import conectar
from web.seguranca import COOKIE, abrir_sessao, gerar_hash_senha

SENHA = "senha-de-teste-123"
_HASH = gerar_hash_senha(SENHA)


@pytest.fixture
def banco_teste(tmp_path, monkeypatch):
    """Ignore o banco da aplicação. Cada teste recebe um arquivo ou esquema exclusivo."""
    # Sem as variáveis de e-mail e SMS do computador, nenhum teste envia nada de verdade.
    for nome in ("DATABASE_URL", "POSTGRES_URL", "VERCEL", "ESTANQUE_HTTPS", "SMTP_HOST", "SMTP_SENHA",
                 "TWILIO_ACCOUNT_SID", "TWILIO_AUTH_TOKEN", "TWILIO_REMETENTE"):
        monkeypatch.delenv(nome, raising=False)
    monkeypatch.setenv("ESTANQUE_BANCO", str(tmp_path / "teste.db"))
    url = os.getenv("ESTANQUE_TESTE_POSTGRES")
    if not url:
        yield
        return

    nome = "teste_" + uuid4().hex
    esquema = sql.Identifier(nome)
    with psycopg.connect(url, autocommit=True) as controle:
        controle.execute(sql.SQL("CREATE SCHEMA {}").format(esquema))
        try:
            monkeypatch.setenv("DATABASE_URL", make_conninfo(url, options=f"-c search_path={nome}"))
            yield
        finally:
            controle.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(esquema))


@pytest.fixture
def cliente_http(banco_teste):
    from web.app import app
    with TestClient(app, follow_redirects=False) as http:
        yield http


@pytest.fixture
def con(cliente_http):
    conexao = conectar()
    yield conexao
    conexao.close()


@pytest.fixture
def conteudo_banco(con):
    """Permite verificar se um dado foi persistido em qualquer tabela do teste."""
    def ler():
        if not isinstance(con, psycopg.Connection):
            return "\n".join(con.iterdump())
        tabelas = con.execute("SELECT tablename FROM pg_tables WHERE schemaname = current_schema()")
        linhas = []
        with con.cursor() as cursor:
            for (nome,) in tabelas:
                cursor.execute(sql.SQL("SELECT * FROM {}").format(sql.Identifier(nome)))
                linhas.extend(str(tuple(linha)) for linha in cursor)
        return "\n".join(linhas)
    return ler


@pytest.fixture
def criar_usuario(con):
    """criar_usuario("a@a.com", empresa="Acme") ou criar_usuario("adm@a.com") -> id."""
    def criar(email, empresa=None, trocar_senha=0):
        empresa_id = None
        if empresa:
            con.execute("INSERT INTO empresas (nome) VALUES (?) ON CONFLICT (nome) DO NOTHING", (empresa,))
            empresa_id = con.execute("SELECT id FROM empresas WHERE nome = ?", (empresa,)).fetchone()[0]
        return con.execute(
            """INSERT INTO usuarios (empresa_id, nome, email, senha_hash, papel, trocar_senha)
               VALUES (?,?,?,?,?,?) RETURNING id""",
            (empresa_id, "Teste", email, _HASH, "cliente" if empresa else "admin", trocar_senha),
        ).fetchone()[0]
    return criar


@pytest.fixture
def entrar_como(cliente_http, con):
    """entrar_como(usuario_id) autentica o cliente_http e devolve o csrf."""
    def entrar(usuario_id):
        class Resposta:
            def set_cookie(self, nome, valor, **_):
                cliente_http.cookies.set(nome, valor)
        cliente_http.cookies.delete(COOKIE) if COOKIE in cliente_http.cookies else None
        abrir_sessao(con, Resposta(), usuario_id)
        return con.execute("SELECT csrf FROM sessoes WHERE usuario_id = ? ORDER BY expira_em DESC",
                           (usuario_id,)).fetchone()[0]
    return entrar
