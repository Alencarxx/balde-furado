"""Configurações, tema, menu e a administração dos usuários."""
import re

import pytest
from fastapi.testclient import TestClient

from tests.conftest import SENHA
from web.paginas import PASTA
from web.rotas import conta
from web.seguranca import COOKIE, COOKIE_TEMA, criar_recuperacao, usuario_da_recuperacao

NOVA = "outra-senha-bem-longa"


@pytest.fixture
def outro_http(cliente_http):
    """Um segundo navegador."""
    return TestClient(cliente_http.app, follow_redirects=False)


def _entrar(http, email, senha=SENHA):
    http.cookies.clear()
    return http.post("/entrar", data={"email": email, "senha": senha})


def _csrf(http):
    return re.search(r'name="csrf" value="([^"]+)"', http.get("/configuracoes").text).group(1)


def _post(http, url, **campos):
    return http.post(url, data={"csrf": _csrf(http), **campos})


def _usuario(con, id_):
    return dict(con.execute("SELECT * FROM usuarios WHERE id = ?", (id_,)).fetchone())


def _auditoria(con):
    return "\n".join(f"{linha['acao']} | {linha['detalhe']}"
                     for linha in con.execute("SELECT acao, detalhe FROM auditoria ORDER BY id"))


def _sessoes(con, id_):
    return con.execute("SELECT COUNT(*) FROM sessoes WHERE usuario_id = ?", (id_,)).fetchone()[0]


def _html(resposta):
    return re.search(r"<html[^>]*>", resposta.text).group(0)


@pytest.fixture
def ana(cliente_http, criar_usuario):
    """Usuária da Acme, já com a sessão aberta no cliente_http."""
    id_ = criar_usuario("ana@acme.com", "Acme")
    assert _entrar(cliente_http, "ana@acme.com").status_code == 303
    return id_


def test_sem_sessao_ou_com_senha_provisoria(cliente_http, criar_usuario):
    assert cliente_http.get("/configuracoes").headers["location"] == "/entrar"
    criar_usuario("n@acme.com", "Acme", trocar_senha=1)
    _entrar(cliente_http, "n@acme.com")
    assert cliente_http.get("/configuracoes").headers["location"] == "/trocar-senha"
    assert "menu.js" not in cliente_http.get("/trocar-senha").text


def test_pagina_mostra_os_dados_da_conta(cliente_http, con, ana):
    con.execute("UPDATE usuarios SET criado_em = '2026-03-10 02:00:00' WHERE id = ?", (ana,))
    r = cliente_http.get("/configuracoes")
    assert r.status_code == 200
    for trecho in ["Acme", "Cliente", "09/03/2026", "ana@acme.com", 'value="Teste"',
                   'href="/configuracoes" aria-current="page"', "Só este dispositivo"]:
        assert trecho in r.text, trecho
    assert "senha_hash" not in r.text and _usuario(con, ana)["senha_hash"] not in r.text


def test_admin_tambem_tem_configuracoes(cliente_http, criar_usuario):
    criar_usuario("adm@a.com")
    _entrar(cliente_http, "adm@a.com")
    r = cliente_http.get("/configuracoes")
    assert r.status_code == 200 and "Administrador" in r.text and "Auditoria" in r.text
    assert "Importar dados" not in r.text


def test_troca_o_nome(cliente_http, con, ana):
    r = _post(cliente_http, "/configuracoes/nome", nome="  Ana Souza ")
    assert r.headers["location"] == "/configuracoes?ok=nome"
    assert _usuario(con, ana)["nome"] == "Ana Souza"
    assert "Nome atualizado." in cliente_http.get(r.headers["location"]).text
    assert f"nome alterado | usuário {ana}: Teste -> Ana Souza" in _auditoria(con)
    for errado in ["", "   ", "x" * 121]:
        assert _post(cliente_http, "/configuracoes/nome", nome=errado).status_code == 400
    assert _usuario(con, ana)["nome"] == "Ana Souza"


def test_troca_o_email(cliente_http, con, outro_http, criar_usuario, ana):
    criar_usuario("outra@beta.com", "Beta")
    _entrar(outro_http, "ana@acme.com")
    _, link = criar_recuperacao(con, "ana@acme.com")

    for email, senha, status, mensagem in [
        ("sem-arroba", SENHA, 400, "precisa ter @"),
        ("ANA@acme.com ", SENHA, 400, "já é o seu e-mail"),
        ("nova@acme.com", "errada", 400, "Senha atual incorreta"),
        ("Outra@Beta.com", SENHA, 409, "Já existe uma conta"),
    ]:
        r = _post(cliente_http, "/configuracoes/email", email=email, senha_atual=senha)
        assert r.status_code == status and mensagem in r.text, email
    assert _usuario(con, ana)["email"] == "ana@acme.com" and usuario_da_recuperacao(con, link)

    antes = cliente_http.cookies[COOKIE]
    r = _post(cliente_http, "/configuracoes/email", email=" Nova@Acme.com ", senha_atual=SENHA)
    assert r.headers["location"] == "/configuracoes?ok=email"
    assert _usuario(con, ana)["email"] == "nova@acme.com"
    # Este navegador continua dentro, com outra sessão; o resto é cancelado.
    assert cliente_http.cookies[COOKIE] != antes and _sessoes(con, ana) == 1
    assert cliente_http.get("/configuracoes").status_code == 200
    assert outro_http.get("/configuracoes").headers["location"] == "/entrar"
    assert usuario_da_recuperacao(con, link) is None
    assert f"e-mail alterado | usuário {ana}: ana@acme.com -> nova@acme.com" in _auditoria(con)
    assert _entrar(outro_http, "ana@acme.com").status_code == 401
    assert _entrar(outro_http, "nova@acme.com").status_code == 303


def test_tentativas_de_senha_sao_limitadas_na_troca_de_email(cliente_http, con, ana):
    for _ in range(5):
        _post(cliente_http, "/configuracoes/email", email="x@acme.com", senha_atual="errada")
    r = _post(cliente_http, "/configuracoes/email", email="x@acme.com", senha_atual=SENHA)
    assert r.status_code == 400 and _usuario(con, ana)["email"] == "ana@acme.com"


def test_troca_a_senha_com_as_mesmas_regras(cliente_http, con, outro_http, ana):
    _entrar(outro_http, "ana@acme.com")

    def trocar(atual, nova, confirmacao):
        return _post(cliente_http, "/configuracoes/senha", senha_atual=atual, nova_senha=nova,
                     confirmacao=confirmacao)

    for atual, nova, confirmacao, mensagem in [
        ("errada", NOVA, NOVA, "Senha atual incorreta"),
        (SENHA, NOVA, NOVA + "x", "confirmação"),
        (SENHA, SENHA, SENHA, "diferente"),
        (SENHA, "curta", "curta", "12 a 200"),
    ]:
        r = trocar(atual, nova, confirmacao)
        assert r.status_code == 400 and mensagem in r.text

    r = trocar(SENHA, NOVA, NOVA)
    assert r.headers["location"] == "/configuracoes?ok=senha"
    assert cliente_http.get("/configuracoes").status_code == 200
    assert outro_http.get("/configuracoes").headers["location"] == "/entrar"
    assert _entrar(outro_http, "ana@acme.com", SENHA).status_code == 401
    assert _entrar(outro_http, "ana@acme.com", NOVA).status_code == 303
    assert "senha trocada" in _auditoria(con)
    assert NOVA not in _auditoria(con) and SENHA not in _auditoria(con)


def test_sair_dos_outros_dispositivos(cliente_http, con, outro_http, criar_usuario, ana):
    _entrar(outro_http, "ana@acme.com")
    bia = criar_usuario("bia@acme.com", "Acme")
    terceiro = TestClient(cliente_http.app, follow_redirects=False)
    _entrar(terceiro, "bia@acme.com")

    assert "1 outra sessão aberta" in cliente_http.get("/configuracoes").text
    r = _post(cliente_http, "/configuracoes/sessoes")
    assert r.headers["location"] == "/configuracoes?ok=sessoes"
    assert cliente_http.get("/configuracoes").status_code == 200
    assert outro_http.get("/configuracoes").headers["location"] == "/entrar"
    assert _sessoes(con, bia) == 1


def test_tema_vem_do_servidor(cliente_http, con, outro_http, criar_usuario, ana):
    assert "data-tema" not in _html(cliente_http.get("/configuracoes"))
    criar_usuario("bia@acme.com", "Acme")
    _entrar(outro_http, "bia@acme.com")

    for tema, atributo, esquema in [("escuro", 'data-tema="escuro"', "dark"),
                                    ("claro", 'data-tema="claro"', "light"),
                                    ("sistema", None, "light dark")]:
        r = _post(cliente_http, "/configuracoes/tema", tema=tema)
        assert r.headers["location"] == "/configuracoes?ok=tema"
        for caminho in ["/configuracoes", "/painel", "/importar"]:
            pagina = cliente_http.get(caminho)
            assert (atributo in _html(pagina)) if atributo else ("data-tema" not in _html(pagina))
            assert f'<meta name="color-scheme" content="{esquema}">' in pagina.text
        assert f'value="{tema}" checked' in cliente_http.get("/configuracoes").text
    assert "data-tema" not in _html(outro_http.get("/configuracoes"))
    assert _post(cliente_http, "/configuracoes/tema", tema="roxo").status_code == 400
    assert con.execute("SELECT tema FROM preferencias WHERE usuario_id = ?", (ana,)).fetchone()[0] == "sistema"


def test_tela_de_entrar_segue_o_ultimo_tema(cliente_http, ana):
    _post(cliente_http, "/configuracoes/tema", tema="escuro")
    _post(cliente_http, "/sair")
    assert 'data-tema="escuro"' in _html(cliente_http.get("/entrar"))
    assert 'data-tema="escuro"' in _html(cliente_http.get("/esqueci-senha"))
    assert 'data-tema="escuro"' in _html(cliente_http.get("/redefinir-senha"))
    # Em outro navegador, o login já devolve o tema salvo.
    cliente_http.cookies.clear()
    _entrar(cliente_http, "ana@acme.com")
    assert cliente_http.cookies[COOKIE_TEMA] == "escuro"


def test_cookie_de_tema_estranho_e_ignorado(cliente_http):
    cliente_http.cookies.set(COOKIE_TEMA, "x-inventado")
    r = cliente_http.get("/entrar")
    assert "data-tema" not in _html(r) and "x-inventado" not in r.text


def test_menu_agrupado(cliente_http, ana):
    texto = cliente_http.get("/configuracoes").text
    for destino, rotulo in [("/painel", "Painel"), ("/esta-semana", "Esta semana"),
                            ("/clientes", "Clientes em risco"), ("/resultados", "Resultados"),
                            ("/importar", "Importar dados"), ("/atualizar", "Atualizar clientes"),
                            ("/simular", "Simular cliente"), ("/configuracoes", "Configurações")]:
        assert re.search(rf'<a href="{destino}"[^>]*><svg.*?</svg><span class="rotulo-menu">{rotulo}</span>', texto)
    assert "Acompanhar" in texto and "Dados</p>" in texto
    assert texto.index('href="/configuracoes"') < texto.index('action="/sair"')


def test_menu_recolhido_persiste(cliente_http, con, outro_http, criar_usuario, ana):
    criar_usuario("bia@acme.com", "Acme")
    _entrar(outro_http, "bia@acme.com")
    assert "data-menu" not in _html(cliente_http.get("/painel"))

    r = _post(cliente_http, "/menu", recolhido="1", voltar="/painel")
    assert r.status_code == 303 and r.headers["location"] == "/painel"
    assert 'data-menu="recolhido"' in _html(cliente_http.get("/painel"))
    assert "data-menu" not in _html(outro_http.get("/painel"))
    # Vale também depois de sair e entrar de novo.
    _post(cliente_http, "/sair")
    _entrar(cliente_http, "ana@acme.com")
    assert 'data-menu="recolhido"' in _html(cliente_http.get("/painel"))

    r = cliente_http.post("/menu", data={"csrf": _csrf(cliente_http), "recolhido": "0"},
                          headers={"X-Estanque-Parcial": "1"})
    assert r.status_code == 204
    assert "data-menu" not in _html(cliente_http.get("/painel"))
    assert _post(cliente_http, "/menu", recolhido="talvez").status_code == 400


def test_menu_e_tema_nao_apagam_um_ao_outro(cliente_http, ana):
    _post(cliente_http, "/configuracoes/tema", tema="escuro")
    _post(cliente_http, "/menu", recolhido="1")
    assert _html(cliente_http.get("/painel")) == '<html lang="pt-BR" data-tema="escuro" data-menu="recolhido">'
    _post(cliente_http, "/configuracoes/tema", tema="claro")
    assert 'data-menu="recolhido"' in _html(cliente_http.get("/painel"))


@pytest.mark.parametrize("destino", ["//mau.example", "https://mau.example", "/\\mau.example", "/\t/mau.example", ""])
def test_menu_nao_redireciona_para_fora(cliente_http, ana, destino):
    assert _post(cliente_http, "/menu", recolhido="1", voltar=destino).headers["location"] == "/"


def test_todo_post_exige_csrf(cliente_http, con, outro_http, criar_usuario, ana):
    criar_usuario("bia@acme.com", "Acme")
    _entrar(outro_http, "bia@acme.com")
    caminhos = [rota.path for rota in conta.rotas.routes if "POST" in rota.methods]
    assert len(caminhos) == 10
    antes = _usuario(con, ana)
    dados = {"nome": "x", "email": "x@x.com", "senha_atual": SENHA, "nova_senha": NOVA,
             "confirmacao": NOVA, "tema": "escuro", "recolhido": "1"}
    for caminho in caminhos:
        for csrf in [{}, {"csrf": "errado"}, {"csrf": _csrf(outro_http)}]:
            assert cliente_http.post(caminho, data={**dados, **csrf}).status_code == 403, caminho
    assert _usuario(con, ana) == antes and _auditoria(con) == ""
    assert con.execute("SELECT COUNT(*) FROM preferencias").fetchone()[0] == 0


def test_um_usuario_nao_altera_outro(cliente_http, con, criar_usuario, ana):
    bia = criar_usuario("bia@beta.com", "Beta")
    antes = _usuario(con, bia)
    # Campos que o servidor não pede são ignorados: vale a sessão.
    alvo = {"usuario_id": str(bia), "id": str(bia), "empresa_id": str(antes["empresa_id"])}
    _post(cliente_http, "/configuracoes/nome", nome="Mudei", **alvo)
    _post(cliente_http, "/configuracoes/email", email="mudei@acme.com", senha_atual=SENHA, **alvo)
    _post(cliente_http, "/configuracoes/senha", senha_atual=SENHA, nova_senha=NOVA, confirmacao=NOVA, **alvo)
    _post(cliente_http, "/configuracoes/tema", tema="escuro", **alvo)
    _post(cliente_http, "/menu", recolhido="1", **alvo)
    assert _usuario(con, bia) == antes
    assert [linha[0] for linha in con.execute("SELECT usuario_id FROM preferencias")] == [ana]
    assert _usuario(con, ana)["email"] == "mudei@acme.com"
    assert _usuario(con, ana)["empresa_id"] != antes["empresa_id"]


# Administrador

@pytest.fixture
def acme(cliente_http, outro_http, criar_usuario):
    """Admin no cliente_http; Ana, da Acme, no outro_http. Devolve (url da Ana, id dela)."""
    ana = criar_usuario("ana@acme.com", "Acme")
    criar_usuario("adm@a.com")
    _entrar(cliente_http, "adm@a.com")
    _entrar(outro_http, "ana@acme.com")
    return f"/admin/empresas/1/usuarios/{ana}", ana


def _dados(**campos):
    return {"nome": "Teste", "email": "ana@acme.com", "tema": "sistema", **campos}


def test_admin_ve_o_usuario_sem_senha(cliente_http, con, acme):
    url, ana = acme
    r = cliente_http.get(url)
    assert r.status_code == 200
    assert "ana@acme.com" in r.text and "1 sessão aberta" in r.text
    assert _usuario(con, ana)["senha_hash"] not in r.text
    assert f'href="{url}"' in cliente_http.get("/admin/empresas/1").text


def test_admin_atualiza_nome_e_tema_sem_derrubar(cliente_http, con, outro_http, acme):
    url, ana = acme
    r = _post(cliente_http, f"{url}/dados", **_dados(nome="Ana Souza", tema="escuro"))
    assert r.headers["location"] == f"{url}?ok=dados"
    assert _usuario(con, ana)["nome"] == "Ana Souza"
    pagina = outro_http.get("/painel")
    assert pagina.status_code == 200 and 'data-tema="escuro"' in _html(pagina)
    registro = _auditoria(con)
    assert f"nome do usuário alterado | usuário {ana}: Teste -> Ana Souza" in registro
    assert f"tema do usuário alterado | usuário {ana}: sistema -> escuro" in registro
    assert "e-mail" not in registro


def test_admin_troca_o_email_e_invalida_sessoes_e_links(cliente_http, con, outro_http, acme):
    url, ana = acme
    _, link = criar_recuperacao(con, "ana@acme.com")
    r = _post(cliente_http, f"{url}/dados", **_dados(email=" Ana.Nova@Acme.com "))
    assert r.headers["location"] == f"{url}?ok=email"
    assert _usuario(con, ana)["email"] == "ana.nova@acme.com"
    assert _sessoes(con, ana) == 0 and usuario_da_recuperacao(con, link) is None
    assert outro_http.get("/painel").headers["location"] == "/entrar"
    assert f"usuário {ana}: ana@acme.com -> ana.nova@acme.com" in _auditoria(con)
    assert "ana.nova@acme.com" in cliente_http.get("/admin/auditoria").text


def test_admin_email_repetido_ou_invalido_nao_muda_nada(cliente_http, con, criar_usuario, acme):
    url, ana = acme
    criar_usuario("bia@beta.com", "Beta")
    antes = _usuario(con, ana)
    for email, status in [("bia@beta.com", 409), ("adm@a.com", 409), ("sem-arroba", 400)]:
        r = _post(cliente_http, f"{url}/dados", **_dados(nome="Outro", email=email, tema="escuro"))
        assert r.status_code == status, email
    assert _post(cliente_http, f"{url}/dados", **_dados(nome=" ")).status_code == 400
    assert _post(cliente_http, f"{url}/dados", **_dados(tema="roxo")).status_code == 400
    assert _usuario(con, ana) == antes and _sessoes(con, ana) == 1 and _auditoria(con) == ""


def test_admin_encerra_sessoes(cliente_http, con, outro_http, acme):
    url, ana = acme
    _, link = criar_recuperacao(con, "ana@acme.com")
    r = _post(cliente_http, f"{url}/sessoes")
    assert r.headers["location"] == f"{url}?ok=sessoes"
    assert outro_http.get("/painel").headers["location"] == "/entrar"
    assert usuario_da_recuperacao(con, link) is None
    assert f"sessões do usuário encerradas | usuário {ana} (ana@acme.com)" in _auditoria(con)


def test_admin_renomeia_a_empresa(cliente_http, con, criar_usuario, acme):
    criar_usuario("bia@beta.com", "Beta")
    r = _post(cliente_http, "/admin/empresas/1/nome", nome="  Acme Software ")
    assert r.headers["location"] == "/admin/empresas/1?ok=nome"
    assert "Acme Software" in cliente_http.get("/admin").text
    assert "empresa renomeada | Acme -> Acme Software" in _auditoria(con)
    assert _post(cliente_http, "/admin/empresas/1/nome", nome="Beta").status_code == 409
    assert _post(cliente_http, "/admin/empresas/1/nome", nome=" ").status_code == 400
    assert con.execute("SELECT nome FROM empresas WHERE id = 1").fetchone()[0] == "Acme Software"


def test_admin_nao_alcanca_usuario_por_outra_empresa(cliente_http, con, criar_usuario, acme):
    bia = criar_usuario("bia@beta.com", "Beta")
    adm = con.execute("SELECT id FROM usuarios WHERE papel = 'admin'").fetchone()[0]
    antes = [tuple(linha) for linha in con.execute("SELECT * FROM usuarios")]
    for alvo in [bia, adm, 999, 2**70]:
        url = f"/admin/empresas/1/usuarios/{alvo}"
        assert cliente_http.get(url).status_code == 404
        assert _post(cliente_http, f"{url}/dados", **_dados(email="x@x.com")).status_code == 404
        assert _post(cliente_http, f"{url}/sessoes").status_code == 404
    assert [tuple(linha) for linha in con.execute("SELECT * FROM usuarios")] == antes


# Aparência

def _cores():
    css = (PASTA / "static" / "estilo.css").read_text(encoding="utf-8")
    pares = re.findall(r"--([\w-]+): light-dark\((#\w{6}), (#\w{6})\);", css)
    fixas = re.findall(r"--([\w-]+): (#\w{6});", css)
    return {nome: (claro, escuro) for nome, claro, escuro in pares} | {nome: (c, c) for nome, c in fixas}


def _luz(cor):
    canais = [int(cor[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = [c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in canais]
    return .2126 * r + .7152 * g + .0722 * b


@pytest.mark.parametrize("texto, fundo", [
    ("texto", "fundo"), ("texto", "superficie"), ("texto", "destaque"),
    ("texto-suave", "fundo"), ("texto-suave", "superficie"), ("texto-suave", "destaque"),
    ("acao", "fundo"), ("acao", "superficie"), ("sobre-acao", "acao"), ("sobre-perigo", "perigo"),
])
def test_contraste_nos_dois_temas(texto, fundo):
    cores = _cores()
    for tema, indice in [("claro", 0), ("escuro", 1)]:
        maior, menor = sorted((_luz(cores[texto][indice]), _luz(cores[fundo][indice])), reverse=True)
        assert (maior + .05) / (menor + .05) >= 4.5, tema


def test_impressao_sempre_clara():
    css = (PASTA / "static" / "estilo.css").read_text(encoding="utf-8")
    assert ":root, :root[data-tema] { color-scheme: light; }" in css[css.index("@media print"):]


def test_telas_sem_estilo_nem_script_inline():
    modelos = PASTA / "templates"
    arquivos = [modelos / "_menu.html", *(modelos / "conta").glob("*.html"),
                *(modelos / "admin").glob("*.html")]
    assert len(arquivos) == 7
    for arquivo in arquivos:
        texto = arquivo.read_text(encoding="utf-8")
        assert not re.search(r"\s(style|on[a-z]+)\s*=", texto, re.I), arquivo.name
        assert "|safe" not in texto.replace(" ", "") and "<script" not in texto, arquivo.name
