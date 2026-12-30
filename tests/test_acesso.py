"""Acessos e área administrativa."""
import re

import pytest
from fastapi.testclient import TestClient

from tests.conftest import SENHA
from web import analises, criar_admin
from web.rotas import admin
from web.rotas.acesso import FALHA_LOGIN
from web.seguranca import COOKIE, criar_chave_api, empresa_da_chave

NOVA = "outra-senha-bem-longa"


def _entrar(http, email, senha=SENHA, **cabecalhos):
    http.cookies.clear()
    return http.post("/entrar", data={"email": email, "senha": senha}, headers=cabecalhos)


def _segredo(resposta):
    assert resposta.status_code == 200
    return re.search(r'<code id="segredo">([^<]+)</code>', resposta.text).group(1)


def _chave_vale(con, chave):
    class Pedido:
        headers = {"authorization": f"Bearer {chave}"}
    try:
        empresa_da_chave(Pedido, con)
    except Exception as erro:
        assert erro.status_code == 401
        return False
    return True


def _empresa_de(con, usuario_id):
    return con.execute("SELECT empresa_id FROM usuarios WHERE id = ?", (usuario_id,)).fetchone()[0]


def _auditoria(con):
    return str([tuple(linha) for linha in con.execute("SELECT * FROM auditoria")])


@pytest.fixture
def outro_http(cliente_http):
    """Um segundo navegador, para o usuário que o admin vai afetar."""
    return TestClient(cliente_http.app, follow_redirects=False)


@pytest.fixture
def como_admin(cliente_http, criar_usuario, entrar_como):
    """Autentica o cliente_http como admin e devolve um `post` que já manda o csrf."""
    csrf = entrar_como(criar_usuario("adm@a.com"))

    def post(url, **campos):
        return cliente_http.post(url, data={"csrf": csrf, **campos})
    return post


def test_login_certo_e_errado(cliente_http, criar_usuario):
    criar_usuario("a@a.com", "Acme")
    assert 'name="senha"' in cliente_http.get("/entrar").text

    r = _entrar(cliente_http, " A@a.com ")
    assert r.status_code == 303 and r.headers["location"] == "/"
    assert "HttpOnly" in r.headers["set-cookie"]
    assert cliente_http.get("/").headers["location"] == "/painel"

    for email, senha in [("a@a.com", "errada"), ("ninguem@a.com", SENHA), ("", "")]:
        r = _entrar(cliente_http, email, senha)
        assert r.status_code == 401 and FALHA_LOGIN in r.text
        assert "set-cookie" not in r.headers


def test_bloqueio_usa_a_mesma_mensagem(cliente_http, criar_usuario):
    criar_usuario("a@a.com", "Acme")
    for _ in range(5):
        _entrar(cliente_http, "a@a.com", "errada")
    r = _entrar(cliente_http, "a@a.com")
    assert r.status_code == 401 and FALHA_LOGIN in r.text


def test_login_recusa_origem_de_outro_site(cliente_http, con, criar_usuario):
    criar_usuario("a@a.com", "Acme")
    for origem in ["https://malicioso.example", "http://testserver.malicioso.example", "null"]:
        assert _entrar(cliente_http, "a@a.com", origin=origem).status_code == 403
    assert con.execute("SELECT COUNT(*) FROM sessoes").fetchone()[0] == 0
    assert _entrar(cliente_http, "a@a.com", origin="http://testserver").status_code == 303


def test_sair(cliente_http, con, criar_usuario, entrar_como):
    csrf = entrar_como(criar_usuario("a@a.com", "Acme"))
    r = cliente_http.post("/sair", data={"csrf": csrf})
    assert r.status_code == 303 and r.headers["location"] == "/entrar"
    assert con.execute("SELECT COUNT(*) FROM sessoes").fetchone()[0] == 0


def test_post_sem_csrf(cliente_http, con, criar_usuario, entrar_como):
    cliente = criar_usuario("a@a.com", "Acme")
    criar_chave_api(con, 1, "Teste")
    entrar_como(criar_usuario("adm@a.com"))
    urls = [rota.path.format(empresa_id=1, usuario_id=cliente, chave_id=1)
            for rota in admin.rotas.routes if "POST" in rota.methods]
    assert len(urls) == 12
    for url in [*urls, "/sair", "/trocar-senha"]:
        for dados in [{}, {"csrf": "errado"}]:
            assert cliente_http.post(url, data={"nome": "x", "confirmo": "sim", **dados}).status_code == 403
    assert con.execute("SELECT COUNT(*) FROM empresas").fetchone()[0] == 1
    assert con.execute("SELECT COUNT(*) FROM sessoes").fetchone()[0] == 1
    assert _auditoria(con) == "[]"


def test_cliente_recebe_403_em_todo_o_admin(cliente_http, con, criar_usuario, entrar_como):
    cliente = criar_usuario("a@a.com", "Acme")
    criar_chave_api(con, 1, "Teste")
    csrf = entrar_como(cliente)
    for rota in admin.rotas.routes:
        url = rota.path.format(empresa_id=1, usuario_id=cliente, chave_id=1)
        for metodo in rota.methods:
            dados = {"csrf": csrf, "nome": "x", "confirmo": "sim"} if metodo == "POST" else None
            assert cliente_http.request(metodo, url, data=dados).status_code == 403, url
    assert _auditoria(con) == "[]"


def test_senha_provisoria_obriga_a_troca(cliente_http, con, outro_http, como_admin):
    como_admin("/admin/empresas", nome="Acme")
    provisoria = _segredo(como_admin("/admin/empresas/1/usuarios", nome="Ana", email=" Ana@Acme.com "))

    http = outro_http
    assert _entrar(http, "ana@acme.com", provisoria).status_code == 303
    assert http.get("/").headers["location"] == "/trocar-senha"
    assert http.get("/admin").headers["location"] == "/trocar-senha"
    pagina_troca = http.get("/trocar-senha")
    assert pagina_troca.status_code == 200 and 'action="/sair"' in pagina_troca.text
    csrf = re.search(r'name="csrf" value="([^"]+)"', pagina_troca.text).group(1)

    def trocar(atual, nova, confirmacao):
        return http.post("/trocar-senha", data={"csrf": csrf, "senha_atual": atual,
                                                "nova_senha": nova, "confirmacao": confirmacao})

    for atual, nova, confirmacao, mensagem in [
        ("errada", NOVA, NOVA, "Senha atual incorreta"),
        (provisoria, NOVA, NOVA + "x", "confirmação"),
        (provisoria, provisoria, provisoria, "diferente"),
        (provisoria, "curta", "curta", "12 a 200"),
    ]:
        r = trocar(atual, nova, confirmacao)
        assert r.status_code == 400 and mensagem in r.text

    cookie_antigo = http.cookies[COOKIE]
    r = trocar(provisoria, NOVA, NOVA)
    assert r.status_code == 303 and r.headers["location"] == "/"
    assert http.cookies[COOKIE] != cookie_antigo
    assert http.get("/").headers["location"] == "/painel"
    assert con.execute("SELECT COUNT(*) FROM sessoes WHERE usuario_id = "
                       "(SELECT id FROM usuarios WHERE email = 'ana@acme.com')").fetchone()[0] == 1
    assert _entrar(http, "ana@acme.com", provisoria).status_code == 401
    assert _entrar(http, "ana@acme.com", NOVA).status_code == 303
    assert "senha trocada" in _auditoria(con)
    assert provisoria not in _auditoria(con) and NOVA not in _auditoria(con)


def test_redefinir_e_desativar_derrubam_a_sessao(con, criar_usuario, outro_http, como_admin):
    usuario = criar_usuario("c@a.com", "Acme")
    base = f"/admin/empresas/{_empresa_de(con, usuario)}"
    http = outro_http

    def logado():
        return http.get("/").headers["location"] == "/painel"

    _entrar(http, "c@a.com")
    assert logado()
    assert como_admin(f"{base}/usuarios/{usuario}/situacao", ativo="0", confirmo="sim").status_code == 303
    assert not logado()
    assert _entrar(http, "c@a.com").status_code == 401
    assert como_admin(f"{base}/usuarios/{usuario}/situacao", ativo="1").status_code == 303
    assert not logado()

    _entrar(http, "c@a.com")
    assert como_admin(f"{base}/situacao", ativa="0", confirmo="sim").status_code == 303
    assert como_admin(f"{base}/situacao", ativa="1").status_code == 303
    assert not logado()  # reativar a empresa não ressuscita a sessão

    _entrar(http, "c@a.com")
    assert logado()
    nova = _segredo(como_admin(f"{base}/usuarios/{usuario}/senha", confirmo="sim"))
    assert not logado()
    assert _entrar(http, "c@a.com").status_code == 401
    assert _entrar(http, "c@a.com", nova).status_code == 303
    assert http.get("/").headers["location"] == "/trocar-senha"
    assert nova not in _auditoria(con)


def test_acoes_destrutivas_exigem_confirmacao(con, criar_usuario, como_admin):
    usuario = criar_usuario("c@a.com", "Acme")
    chave = criar_chave_api(con, 1, "Teste")
    antes = tuple(con.execute("SELECT * FROM usuarios WHERE id = ?", (usuario,)).fetchone())
    for url, campos in [("/admin/empresas/1/situacao", {"ativa": "0"}),
                        (f"/admin/empresas/1/usuarios/{usuario}/situacao", {"ativo": "0"}),
                        (f"/admin/empresas/1/usuarios/{usuario}/senha", {}),
                        ("/admin/empresas/1/chaves/1/revogar", {})]:
        r = como_admin(url, **campos)
        assert r.status_code == 400 and "Confirmo" in r.text
    assert con.execute("SELECT ativa FROM empresas").fetchone()[0] == 1
    assert tuple(con.execute("SELECT * FROM usuarios WHERE id = ?", (usuario,)).fetchone()) == antes
    assert _chave_vale(con, chave)
    assert _auditoria(con) == "[]"


def test_nao_altera_pela_url_de_outra_empresa(cliente_http, con, criar_usuario, como_admin):
    criar_usuario("a@a.com", "A")
    b = criar_usuario("b@b.com", "B")
    empresa_a, empresa_b = 1, _empresa_de(con, b)
    chave_b = criar_chave_api(con, empresa_b, "Da B")
    admin_id = con.execute("SELECT id FROM usuarios WHERE papel = 'admin'").fetchone()[0]
    antes = [tuple(linha) for linha in con.execute("SELECT * FROM usuarios")]

    for alvo in [b, admin_id, 999]:
        base = f"/admin/empresas/{empresa_a}/usuarios/{alvo}"
        assert como_admin(f"{base}/senha", confirmo="sim").status_code == 404
        assert como_admin(f"{base}/situacao", ativo="0", confirmo="sim").status_code == 404
    assert como_admin(f"/admin/empresas/{empresa_a}/chaves/1/revogar", confirmo="sim").status_code == 404

    assert [tuple(linha) for linha in con.execute("SELECT * FROM usuarios")] == antes
    assert _chave_vale(con, chave_b)
    assert "b@b.com" not in cliente_http.get(f"/admin/empresas/{empresa_a}").text


def test_chave_criada_uma_vez_e_revogada_deixa_de_valer(cliente_http, con, como_admin):
    como_admin("/admin/empresas", nome="Acme")
    r = como_admin("/admin/empresas/1/chaves", nome="Integração")
    chave = _segredo(r)
    assert chave.startswith("est_") and _chave_vale(con, chave)
    depois = cliente_http.get("/admin/empresas/1").text
    assert chave not in depois and chave[:10] in depois and "Integração" in depois

    assert como_admin("/admin/empresas/1/chaves/1/revogar", confirmo="sim").status_code == 303
    assert not _chave_vale(con, chave)
    assert "Revogada" in cliente_http.get("/admin/empresas/1").text
    assert chave not in _auditoria(con) and chave[:10] not in _auditoria(con)


def test_senha_e_chave_nao_aparecem_na_auditoria(cliente_http, con, como_admin):
    como_admin("/admin/empresas", nome="Acme")
    senha = _segredo(como_admin("/admin/empresas/1/usuarios", nome="Ana", email="ana@acme.com"))
    usuario = con.execute("SELECT id FROM usuarios WHERE email = 'ana@acme.com'").fetchone()[0]
    nova = _segredo(como_admin(f"/admin/empresas/1/usuarios/{usuario}/senha", confirmo="sim"))
    chave = _segredo(como_admin("/admin/empresas/1/chaves", nome="Integração"))

    r = cliente_http.get("/admin/auditoria")
    assert r.status_code == 200
    for acao in ["empresa criada", "usuário criado", "senha redefinida", "chave de API criada"]:
        assert acao in r.text
    for segredo in [senha, nova, chave]:
        assert segredo not in r.text and segredo not in _auditoria(con)


def test_repetidos_invalidos_e_inexistentes(cliente_http, con, como_admin):
    assert como_admin("/admin/empresas", nome="Acme").headers["location"] == "/admin/empresas/1"
    r = como_admin("/admin/empresas", nome=" Acme ")
    assert r.status_code == 409 and "Já existe uma empresa" in r.text
    _segredo(como_admin("/admin/empresas/1/usuarios", nome="Ana", email="ana@acme.com"))
    r = como_admin("/admin/empresas/1/usuarios", nome="Ana", email="ANA@acme.com")
    assert r.status_code == 409 and "Já existe um usuário" in r.text

    assert como_admin("/admin/empresas", nome="  ").status_code == 400
    assert como_admin("/admin/empresas/1/usuarios", nome="Ana", email="sem-arroba").status_code == 400
    assert como_admin("/admin/empresas/1/chaves", nome="").status_code == 400

    for numero in [999, 10**30]:
        assert cliente_http.get(f"/admin/empresas/{numero}").status_code == 404
        assert como_admin(f"/admin/empresas/{numero}/usuarios", nome="x", email="x@x.com").status_code == 404
        assert como_admin(f"/admin/empresas/{numero}/chaves", nome="x").status_code == 404
        assert como_admin(f"/admin/empresas/{numero}/situacao", ativa="1").status_code == 404
        assert como_admin(f"/admin/empresas/1/chaves/{numero}/revogar", confirmo="sim").status_code == 404


def test_lista_mostra_so_contagens(cliente_http, con, criar_usuario, como_admin):
    criar_usuario("c@a.com", "<b>Acme</b>")
    analises.salvar(con, 1, "api", {"segredo_do_cliente": "conteudo-confidencial"})
    for url in ["/admin", "/admin/empresas/1", "/admin/auditoria"]:
        r = cliente_http.get(url)
        assert r.status_code == 200 and "conteudo-confidencial" not in r.text
        assert "<b>Acme</b>" not in r.text and 'style="' not in r.text
    assert "&lt;b&gt;Acme&lt;/b&gt;" in cliente_http.get("/admin").text


def test_paginas_fora_do_openapi(cliente_http):
    caminhos = cliente_http.get("/api/openapi.json").json()["paths"]
    assert not [c for c in caminhos if c.startswith(("/admin", "/entrar", "/sair", "/trocar-senha"))]


def test_criar_admin_pelo_terminal(cliente_http, con, monkeypatch):
    def rodar(email, senha, repetida):
        respostas = iter(["Chefe", email, "n"])  # "n": não trocar a senha de quem já existe
        senhas = iter([senha, repetida])
        monkeypatch.setattr("builtins.input", lambda _: next(respostas))
        monkeypatch.setattr(criar_admin, "getpass", lambda _: next(senhas))
        criar_admin.main()

    with pytest.raises(SystemExit, match="não são iguais"):
        rodar("chefe@a.com", SENHA, SENHA + "x")
    with pytest.raises(SystemExit, match="12 a 200"):
        rodar("chefe@a.com", "curta", "curta")
    rodar(" Chefe@A.com ", SENHA, SENHA)
    with pytest.raises(SystemExit, match="Nada foi alterado"):
        rodar("chefe@a.com", SENHA, SENHA)

    linhas = con.execute("SELECT email, papel, empresa_id, trocar_senha FROM usuarios").fetchall()
    assert [tuple(linha) for linha in linhas] == [("chefe@a.com", "admin", None, 0)]
    assert _entrar(cliente_http, "chefe@a.com").status_code == 303
    assert cliente_http.get("/").headers["location"] == "/admin/inicio"
    assert SENHA not in _auditoria(con)
