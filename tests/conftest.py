import pytest
from fastapi.testclient import TestClient

from web.banco import conectar
from web.seguranca import COOKIE, abrir_sessao, gerar_hash_senha

SENHA = "senha-de-teste-123"
_HASH = gerar_hash_senha(SENHA)


@pytest.fixture
def cliente_http(tmp_path, monkeypatch):
    monkeypatch.setenv("ESTANQUE_BANCO", str(tmp_path / "teste.db"))
    from web.app import app
    with TestClient(app, follow_redirects=False) as http:
        yield http


@pytest.fixture
def con(cliente_http):
    conexao = conectar()
    yield conexao
    conexao.close()


@pytest.fixture
def criar_usuario(con):
    """criar_usuario("a@a.com", empresa="Acme") ou criar_usuario("adm@a.com") -> id."""
    def criar(email, empresa=None, trocar_senha=0):
        empresa_id = None
        if empresa:
            con.execute("INSERT OR IGNORE INTO empresas (nome) VALUES (?)", (empresa,))
            empresa_id = con.execute("SELECT id FROM empresas WHERE nome = ?", (empresa,)).fetchone()[0]
        return con.execute(
            "INSERT INTO usuarios (empresa_id, nome, email, senha_hash, papel, trocar_senha) VALUES (?,?,?,?,?,?)",
            (empresa_id, "Teste", email, _HASH, "cliente" if empresa else "admin", trocar_senha),
        ).lastrowid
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
