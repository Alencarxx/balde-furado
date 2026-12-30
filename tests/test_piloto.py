"""Página pública do piloto, o formulário e os interessados na administração."""
import re
import smtplib

import pytest
from fastapi.testclient import TestClient

from web import correio, piloto
from web.paginas import PASTA
from web.rotas import acesso
from web.rotas import piloto as rotas

IP = "203.0.113.77"
CONTATO = {"nome": "Visitante NOME-SECRETO", "empresa": "Acme EMPRESA-SECRETA",
           "email": "visitante@contato-secreto.test", "faixa": "101_500",
           "mensagem": "Quero saber mais MENSAGEM-SECRETA", "consentimento": "sim"}


@pytest.fixture(autouse=True)
def ambiente_limpo(monkeypatch):
    for nome in ("SMTP_HOST", "SMTP_SENHA", "ESTANQUE_URL", "VERCEL_PROJECT_PRODUCTION_URL"):
        monkeypatch.delenv(nome, raising=False)


@pytest.fixture
def emails(monkeypatch):
    """Liga o envio e guarda o que sairia."""
    enviados = []
    monkeypatch.setattr(correio, "configuracao", lambda: {"url": "https://estanque.example"})
    monkeypatch.setattr(correio, "enviar",
                        lambda dados, para, assunto, texto: enviados.append((para, assunto, texto)))
    return enviados


@pytest.fixture
def admin(cliente_http, criar_usuario, entrar_como):
    """Entra como administrador e devolve o csrf."""
    return entrar_como(criar_usuario("adm@a.com"))


def _enviar(http, cabecalhos=None, **mudancas):
    return http.post("/piloto", data={**CONTATO, **mudancas}, headers=cabecalhos)


def _linhas(con):
    return con.execute("SELECT * FROM interessados ORDER BY id").fetchall()


def _origem(monkeypatch, ip):
    monkeypatch.setattr(acesso, "_ip", lambda request: ip)


# A página

def test_pagina_publica(cliente_http):
    r = cliente_http.get("/piloto")
    assert r.status_code == 200
    assert "default-src 'self'" in r.headers["content-security-policy"]
    html = r.text
    assert 'lang="pt-BR"' in html and "<title>Teste o Estanque por 60 dias, sem custo" in html
    assert '<meta name="description"' in html and 'property="og:title"' in html
    assert 'property="og:description"' in html
    assert 'href="/demonstracao"' in html and 'href="/entrar"' in html
    assert "30 que cancelaram e 30 que ficaram" in html
    assert "ainda não temos clientes" in html and "Exemplo com dados fictícios" in html
    assert "acordo de tratamento de dados" in html and "12 meses" in html
    assert "Não cole senhas nem dados de clientes" in html


def test_pagina_sem_estilo_nem_script_inline_e_sem_nada_de_fora(cliente_http):
    html = cliente_http.get("/piloto").text
    assert not re.search(r"<[^>]*\s(style|on[a-z]+)\s*=", html, re.I) and "<style" not in html
    assert all(' src="/static/' in marca for marca in re.findall(r"<script[^>]*>", html))
    # Sem ESTANQUE_URL não há nenhum endereço absoluto: nem CDN, nem fonte, nem imagem de fora.
    assert not re.search(r'(href|src|content)="(https?:)?//', html)
    modelo = (PASTA / "templates" / "piloto" / "pagina.html").read_text(encoding="utf-8")
    assert "|safe" not in modelo.replace(" ", "")
    css = (PASTA / "static" / "piloto.css").read_text(encoding="utf-8")
    assert "url(" not in css and "@import" not in css


@pytest.mark.parametrize("variavel, valor", [
    ("ESTANQUE_URL", "https://estanque.example/"), ("VERCEL_PROJECT_PRODUCTION_URL", "estanque.example")])
def test_open_graph_com_endereco_configurado(cliente_http, monkeypatch, variavel, valor):
    monkeypatch.setenv(variavel, valor)
    html = cliente_http.get("/piloto").text
    assert 'content="https://estanque.example/piloto"' in html
    assert 'content="https://estanque.example/static/piloto-capa.png"' in html


def test_open_graph_nao_confia_no_host_do_pedido(cliente_http):
    html = cliente_http.get("/piloto", headers={"host": "invasor.example"}).text
    assert "invasor.example" not in html and "og:url" not in html
    imagem = cliente_http.get("/static/piloto-capa.png")
    assert imagem.status_code == 200 and imagem.content.startswith(b"\x89PNG")


def test_pagina_publica_ignora_a_sessao_e_a_raiz_nao_muda(cliente_http, admin):
    html = cliente_http.get("/piloto").text
    assert 'class="menu"' not in html and admin not in html
    assert cliente_http.get("/").headers["location"] == "/admin/inicio"


# O formulário

def test_envio_grava_e_redireciona(cliente_http, con):
    r = _enviar(cliente_http)
    assert r.status_code == 303 and r.headers["location"] == "/piloto?enviado=1#interesse"
    [linha] = _linhas(con)
    assert (linha["nome"], linha["email"], linha["faixa"], linha["situacao"], linha["termo"]) == (
        CONTATO["nome"], CONTATO["email"], "101_500", "novo", piloto.TERMO)
    # Atualizar a página de confirmação é um GET: não envia de novo.
    for _ in range(2):
        confirmacao = cliente_http.get(r.headers["location"])
        assert "Recebemos o seu contato" in confirmacao.text and "<form" not in confirmacao.text
    assert len(_linhas(con)) == 1


def test_opcionais_podem_faltar_e_os_textos_sao_limpos(cliente_http, con):
    r = cliente_http.post("/piloto", data={
        "nome": "  Maria\r\nda \x00 Silva ", "empresa": "Acme\tSA", "email": " Maria@Empresa.TEST ",
        "consentimento": "sim"})
    assert r.status_code == 303
    [linha] = _linhas(con)
    assert (linha["nome"], linha["empresa"], linha["email"]) == ("Maria da Silva", "Acme SA",
                                                                 "maria@empresa.test")
    assert linha["faixa"] == linha["mensagem"] == ""


def test_mensagem_no_limite_com_emojis_cabe(cliente_http, con):
    assert _enviar(cliente_http, mensagem="😀" * piloto.MAX_MENSAGEM).status_code == 303
    assert len(_linhas(con)[0]["mensagem"]) == piloto.MAX_MENSAGEM


@pytest.mark.parametrize("campo, valor", [
    ("nome", ""), ("nome", "A"), ("nome", "N" * 121), ("empresa", " "), ("empresa", "E" * 121),
    ("email", "sem-arroba"), ("email", "a@semponto"), ("email", "a@b.test\r\nBcc: outro@c.test"),
    ("email", "a@b.test,outro@c.test"), ("email", "a@b.test?bcc=outro@c.test"),
    ("email", "a" * 250 + "@b.test"), ("faixa", "um_milhao"), ("mensagem", "m" * 601),
    ("consentimento", ""), ("consentimento", "nao"),
])
def test_valor_invalido_nao_grava(cliente_http, con, campo, valor):
    r = _enviar(cliente_http, **{campo: valor})
    assert r.status_code == 400 and 'role="alert"' in r.text
    assert _linhas(con) == []


def test_erro_devolve_o_que_foi_digitado_sem_executar(cliente_http):
    r = _enviar(cliente_http, nome='"><script>alert(1)</script>', consentimento="")
    assert "<script>alert" not in r.text and "&lt;script&gt;" in r.text
    assert CONTATO["empresa"] in r.text and CONTATO["mensagem"] in r.text


def test_campo_armadilha(cliente_http, con, emails, admin):
    r = _enviar(cliente_http, nao_preencher="http://spam.example")
    assert r.status_code == 303 and r.headers["location"].startswith("/piloto?enviado=1")
    assert _linhas(con) == [] and emails == []


def test_outro_site_nao_envia(cliente_http, con):
    assert _enviar(cliente_http, {"origin": "https://invasor.example"}).status_code == 403
    assert _enviar(cliente_http, {"origin": "null"}).status_code == 403
    assert _linhas(con) == []
    assert _enviar(cliente_http, {"origin": "http://testserver"}).status_code == 303


def test_tamanho_do_envio(cliente_http, con):
    r = _enviar(cliente_http, sobra="x" * rotas.MAX_CORPO_FORMULARIO)
    assert r.status_code == 413
    arquivo = cliente_http.post("/piloto", data=CONTATO, files={"anexo": ("a.txt", b"x")})
    assert arquivo.status_code == 400
    assert _linhas(con) == []


def test_limite_por_origem(cliente_http, con, monkeypatch):
    _origem(monkeypatch, IP)
    for _ in range(piloto.MAX_POR_ORIGEM):
        assert _enviar(cliente_http).status_code == 303
    r = _enviar(cliente_http)
    assert r.status_code == 429 and "muitos envios" in r.text
    assert CONTATO["mensagem"] in r.text  # não perde o que a pessoa escreveu
    _origem(monkeypatch, "198.51.100.5")
    assert _enviar(cliente_http).status_code == 303
    assert len(_linhas(con)) == piloto.MAX_POR_ORIGEM + 1


def test_erro_de_preenchimento_nao_gasta_o_limite(cliente_http):
    for _ in range(piloto.MAX_POR_ORIGEM + 2):
        assert _enviar(cliente_http, email="errado").status_code == 400
    assert _enviar(cliente_http).status_code == 303


def test_ipv6_conta_pela_rede(cliente_http, monkeypatch):
    for final in range(piloto.MAX_POR_ORIGEM):
        _origem(monkeypatch, f"2001:db8:1:2::{final + 1}")
        assert _enviar(cliente_http).status_code == 303
    _origem(monkeypatch, "2001:db8:1:2:ffff::9")
    assert _enviar(cliente_http).status_code == 429
    _origem(monkeypatch, "2001:db8:1:3::1")
    assert _enviar(cliente_http).status_code == 303


def test_teto_global_e_quem_esta_bloqueado_nao_o_gasta(cliente_http, con, monkeypatch):
    monkeypatch.setattr(piloto, "MAX_POR_DIA", piloto.MAX_POR_ORIGEM + 1)
    _origem(monkeypatch, "192.0.2.1")
    for _ in range(piloto.MAX_POR_ORIGEM + 5):
        _enviar(cliente_http)
    _origem(monkeypatch, "192.0.2.2")
    assert _enviar(cliente_http).status_code == 303
    _origem(monkeypatch, "192.0.2.3")
    assert _enviar(cliente_http).status_code == 429
    assert len(_linhas(con)) == piloto.MAX_POR_ORIGEM + 1


def test_ip_nao_vai_para_o_banco(cliente_http, conteudo_banco, monkeypatch):
    monkeypatch.setattr(acesso, "NA_VERCEL", True)  # o endereço vem do X-Forwarded-For
    assert _enviar(cliente_http, {"x-forwarded-for": IP}).status_code == 303
    assert IP not in conteudo_banco()
    assert len(piloto._resumo_da_origem(IP)) == 32


# E-mail

def test_avisa_so_administradores_sem_nada_do_visitante(cliente_http, criar_usuario, emails, con):
    criar_usuario("adm@a.com")
    criar_usuario("outro-adm@a.com")
    criar_usuario("cliente@acme.test", "Acme")
    con.execute("UPDATE usuarios SET ativo = 0 WHERE id = ?", (criar_usuario("saiu@a.com"),))
    assert _enviar(cliente_http).status_code == 303
    assert [para for para, _, _ in emails] == ["adm@a.com", "outro-adm@a.com"]
    for _, assunto, texto in emails:
        assert "https://estanque.example/admin/interessados" in texto
        for valor in CONTATO.values():
            if len(valor) > 8:
                assert valor not in assunto + texto


@pytest.mark.parametrize("erro", [smtplib.SMTPServerDisconnected(CONTATO["email"]), TimeoutError(),
                                  ValueError("qualquer")])
def test_falha_no_email_nao_perde_o_contato(cliente_http, con, criar_usuario, monkeypatch, erro):
    criar_usuario("adm@a.com")

    def falhar(*_):
        raise erro

    monkeypatch.setattr(correio, "configuracao", lambda: {"url": "https://estanque.example"})
    monkeypatch.setattr(correio, "enviar", falhar)
    assert _enviar(cliente_http).status_code == 303
    assert len(_linhas(con)) == 1
    detalhe = con.execute(
        "SELECT detalhe FROM auditoria WHERE acao = 'falha no aviso do piloto'").fetchone()[0]
    assert type(erro).__name__ in detalhe and CONTATO["email"] not in detalhe


def test_texto_do_visitante_fica_so_na_tabela(cliente_http, con, conteudo_banco):
    _enviar(cliente_http)
    con.execute("DELETE FROM interessados")
    resto = conteudo_banco()
    for segredo in ("NOME-SECRETO", "EMPRESA-SECRETA", "MENSAGEM-SECRETA", "contato-secreto"):
        assert segredo not in resto


# Administração

@pytest.fixture
def interessado(cliente_http, con):
    _enviar(cliente_http)
    return _linhas(con)[0]["id"]


def test_so_administrador(cliente_http, con, interessado, criar_usuario, entrar_como):
    caminhos = [f"/admin/interessados/{interessado}/{acao}" for acao in ("situacao", "excluir")]
    assert cliente_http.get("/admin/interessados").headers["location"] == "/entrar"
    for caminho in caminhos:
        assert cliente_http.post(caminho).status_code == 303
    csrf = entrar_como(criar_usuario("c@a.com", "Acme"))
    r = cliente_http.get("/admin/interessados")
    assert r.status_code == 403 and "SECRET" not in r.text
    for caminho in caminhos:
        dados = {"csrf": csrf, "situacao": "encerrado", "confirmo": "sim"}
        assert cliente_http.post(caminho, data=dados).status_code == 403
    assert _linhas(con)[0]["situacao"] == "novo"
    assert "/admin/interessados" not in cliente_http.get("/painel").text


def test_exige_csrf(cliente_http, con, interessado, admin):
    for acao in ("situacao", "excluir"):
        r = cliente_http.post(f"/admin/interessados/{interessado}/{acao}",
                              data={"csrf": "errado", "situacao": "encerrado", "confirmo": "sim"})
        assert r.status_code == 403
    assert _linhas(con)[0]["situacao"] == "novo"


def test_lista_situacao_e_contagem(cliente_http, con, interessado, admin):
    inicio = cliente_http.get("/admin/inicio").text
    assert re.search(r"Novos interessados no piloto</h2>\s*<p class=\"valor\">1</p>", inicio)
    lista = cliente_http.get("/admin/interessados").text
    for texto in (CONTATO["nome"], CONTATO["empresa"], CONTATO["mensagem"], "101 a 500", "1 novo."):
        assert texto in lista
    url = f"/admin/interessados/{interessado}/situacao"
    assert cliente_http.post(url, data={"csrf": admin, "situacao": "qualquer"}).status_code == 400
    r = cliente_http.post(url, data={"csrf": admin, "situacao": "em_conversa"})
    assert r.status_code == 303
    assert "Situação salva." in cliente_http.get(r.headers["location"]).text
    assert _linhas(con)[0]["situacao"] == "em_conversa"
    inicio = cliente_http.get("/admin/inicio").text
    assert re.search(r"Novos interessados no piloto</h2>\s*<p class=\"valor\">0</p>", inicio)


def test_lista_escapa_o_texto_do_visitante(cliente_http, entrar_como, criar_usuario):
    ataque = "<script>alert(1)</script>"
    _enviar(cliente_http, nome=ataque, empresa=ataque, mensagem=ataque)
    entrar_como(criar_usuario("adm@a.com"))
    html = cliente_http.get("/admin/interessados").text
    assert ataque not in html and "&lt;script&gt;" in html


def test_excluir_pede_confirmacao_e_apaga_de_verdade(cliente_http, con, interessado, admin, conteudo_banco):
    url = f"/admin/interessados/{interessado}/excluir"
    r = cliente_http.post(url, data={"csrf": admin})
    assert r.status_code == 400 and "Confirmo" in r.text and len(_linhas(con)) == 1
    r = cliente_http.post(url, data={"csrf": admin, "confirmo": "sim"})
    assert r.status_code == 303 and _linhas(con) == []
    assert "SECRET" not in conteudo_banco()
    assert cliente_http.post(url, data={"csrf": admin, "confirmo": "sim"}).status_code == 404


def test_numero_inexistente(cliente_http, admin):
    for numero, status in ((999, 404), (0, 422), (2**63, 422)):
        r = cliente_http.post(f"/admin/interessados/{numero}/situacao",
                              data={"csrf": admin, "situacao": "novo"})
        assert r.status_code == status


@pytest.mark.parametrize("quando", ["lista", "inicio", "novo envio"])
def test_apaga_depois_de_12_meses(cliente_http, con, interessado, admin, quando):
    con.execute("UPDATE interessados SET criado_em = '2000-01-01 00:00:00'")
    if quando == "novo envio":
        _enviar(cliente_http, nome="Outra Pessoa")
        assert [linha["nome"] for linha in _linhas(con)] == ["Outra Pessoa"]
    else:
        cliente_http.get("/admin/interessados" if quando == "lista" else "/admin/inicio")
        assert _linhas(con) == []


def test_recente_nao_e_apagado(con, interessado):
    piloto.apagar_vencidos(con)
    assert len(_linhas(con)) == 1
