import copy
import json
import re

import pytest

from estanque.dados import gerar_ficticios
from estanque.relatorio import gerar_relatorio, relatorio_demonstracao
from web import analises
from web.paginas import PASTA

COMPACTO = "passos-compacto"
REABRIR = 'action="/primeiros-passos/reabrir"'
TITULOS = ["Prepare a planilha", "Verifique os dados", "Gere a análise",
           "Contate os primeiros clientes", "Depois de 60 dias, confira o acerto"]


@pytest.fixture(scope="module")
def demonstracao():
    return relatorio_demonstracao()


@pytest.fixture
def relatorio(demonstracao):
    return copy.deepcopy(demonstracao)


@pytest.fixture
def ana(criar_usuario, entrar_como, con):
    """Entra como cliente e devolve id, csrf e empresa."""
    usuario_id = criar_usuario("ana@acme.com", "Acme")
    csrf = entrar_como(usuario_id)
    empresa = con.execute("SELECT empresa_id FROM usuarios WHERE id = ?", (usuario_id,)).fetchone()[0]
    return {"id": usuario_id, "csrf": csrf, "empresa": empresa}


def _painel(http) -> str:
    resposta = http.get("/painel")
    assert resposta.status_code == 200
    return resposta.text


def _titulos(html) -> list[str]:
    """Os passos mostrados, na ordem."""
    return [t for t in re.findall(r"<h3>([^<]+?)\s*(?=<)", html) if t in TITULOS]


def _contatar(con, empresa):
    con.execute("INSERT INTO acompanhamento (empresa_id, cliente_id, situacao) VALUES (?, 'C1', 'contatado')",
                (empresa,))


def _conferir(con, empresa, analise_id, dias):
    con.execute("INSERT INTO verificacoes (analise_id, empresa_id, resultado) VALUES (?, ?, ?)",
                (analise_id, empresa, json.dumps({"dias": dias})))


def test_primeiro_acesso_mostra_o_passo_a_passo(cliente_http, ana):
    html = _painel(cliente_http)
    assert "Comece por aqui" in html and "Ainda não há análises" not in html
    assert _titulos(html) == TITULOS
    assert html.count("Faça agora") == 1 and ">Feito<" not in html
    assert html.index("Faça agora") < html.index("Verifique os dados")
    for destino in ("/importar#modelos", "/importar#verificar", "/esta-semana", "/resultados",
                    "/demonstracao", "/modelos/historico.xlsx", "/modelos/atuais.xlsx"):
        assert f'href="{destino}"' in html, destino
    assert COMPACTO not in html and REABRIR not in html


def test_o_progresso_vem_do_banco(cliente_http, con, ana, relatorio):
    analise = analises.salvar(con, ana["empresa"], "arquivo", relatorio)
    html = _painel(cliente_http)
    assert COMPACTO in html and "3 de 5 feitos" in html
    assert _titulos(html) == TITULOS[3:]
    assert "Comece por aqui" not in html

    _contatar(con, ana["empresa"])
    html = _painel(cliente_http)
    assert "4 de 5 feitos" in html and _titulos(html) == TITULOS[4:]

    _conferir(con, ana["empresa"], analise, dias=60)
    html = _painel(cliente_http)
    assert COMPACTO not in html and REABRIR not in html and "passos.css" not in html


def test_conferencia_antes_do_prazo_nao_conta(cliente_http, con, ana, relatorio):
    analise = analises.salvar(con, ana["empresa"], "arquivo", relatorio)
    _conferir(con, ana["empresa"], analise, dias=59)
    assert _titulos(_painel(cliente_http)) == TITULOS[3:]


def test_diz_a_partir_de_quando_conferir(cliente_http, con, ana, relatorio):
    analises.salvar(con, ana["empresa"], "arquivo", relatorio)
    # 02:00 UTC ainda é o dia anterior em Brasília.
    con.execute("UPDATE analises SET criada_em = '2999-01-02 02:00:00'")
    assert "a partir de 02/03/2999" in _painel(cliente_http)
    con.execute("UPDATE analises SET criada_em = '2000-01-02 12:00:00'")
    assert "já completou o prazo" in _painel(cliente_http)


def test_so_diagnostico_nao_promete_lista(cliente_http, con, ana, relatorio):
    pequeno = gerar_relatorio(gerar_ficticios(20, True), gerar_ficticios(5, False))
    assert pequeno["previsao"] is None
    analises.salvar(con, ana["empresa"], "arquivo", pequeno)
    html = _painel(cliente_http)
    assert "3 de 5 feitos" in html and "ainda não aponta quem atender" in html
    assert "pelo menos 30 clientes que cancelaram e 30" in html
    assert "Abrir Esta semana" not in html

    analises.salvar(con, ana["empresa"], "arquivo", relatorio)  # com previsão: volta ao normal
    assert "Abrir Esta semana" in _painel(cliente_http)


def test_outra_empresa_nao_conta(cliente_http, con, ana, relatorio, criar_usuario):
    criar_usuario("b@beta.com", "Beta")
    beta = con.execute("SELECT id FROM empresas WHERE nome = 'Beta'").fetchone()[0]
    _conferir(con, beta, analises.salvar(con, beta, "api", relatorio), dias=90)
    _contatar(con, beta)
    html = _painel(cliente_http)
    assert "Comece por aqui" in html and ">Feito<" not in html

    analises.salvar(con, ana["empresa"], "arquivo", relatorio)
    assert "3 de 5 feitos" in _painel(cliente_http)


def test_dispensar_e_reabrir_por_usuario(cliente_http, con, ana, relatorio, criar_usuario, entrar_como):
    analises.salvar(con, ana["empresa"], "arquivo", relatorio)
    for _ in range(2):  # repetir não dá erro
        r = cliente_http.post("/primeiros-passos/dispensar", data={"csrf": ana["csrf"]})
        assert r.status_code == 303 and r.headers["location"] == "/painel"
    html = _painel(cliente_http)
    assert COMPACTO not in html and REABRIR in html and "(3 de 5 feitos)" in html

    bia = criar_usuario("bia@acme.com", "Acme")
    entrar_como(bia)
    assert COMPACTO in _painel(cliente_http)

    csrf = entrar_como(ana["id"])
    assert REABRIR in _painel(cliente_http)
    # O usuário é o da sessão: campos enviados a mais são ignorados.
    r = cliente_http.post("/primeiros-passos/reabrir", data={"csrf": csrf, "usuario_id": str(bia)})
    assert r.status_code == 303 and COMPACTO in _painel(cliente_http)


def test_posts_exigem_csrf_sessao_e_cliente(cliente_http, con, ana, criar_usuario, entrar_como):
    caminhos = ("/primeiros-passos/dispensar", "/primeiros-passos/reabrir")
    for caminho in caminhos:
        for dados in ({}, {"csrf": "errado"}):
            assert cliente_http.post(caminho, data=dados).status_code == 403, caminho

    csrf = entrar_como(criar_usuario("adm@a.com"))
    for caminho in caminhos:
        assert cliente_http.post(caminho, data={"csrf": csrf}).status_code == 403, caminho

    cliente_http.cookies.clear()
    for caminho in caminhos:
        r = cliente_http.post(caminho, data={"csrf": csrf})
        assert r.status_code == 303 and r.headers["location"] == "/entrar"
    assert con.execute("SELECT COUNT(*) FROM passos_dispensados").fetchone()[0] == 0


@pytest.mark.parametrize("email, empresa, destino, rotulo", [
    (None, None, "/entrar", "Entrar"),
    ("c@a.com", "Acme", "/painel", "Voltar ao meu painel"),
    ("adm@a.com", None, "/admin", "Voltar à administração"),
])
def test_demonstracao_tem_como_voltar_e_nao_grava(cliente_http, criar_usuario, entrar_como,
                                                  conteudo_banco, email, empresa, destino, rotulo):
    if email:
        entrar_como(criar_usuario(email, empresa))
    antes = conteudo_banco()
    r = cliente_http.get("/demonstracao")
    assert r.status_code == 200 and "Dados fictícios" in r.text
    assert f'<a href="{destino}">{rotulo}</a>' in r.text
    assert f'<a class="botao-secundario" href="{destino}">{rotulo}</a>' in r.text
    assert 'class="menu"' not in r.text and "passos" not in r.text
    assert conteudo_banco() == antes


def test_demonstracao_com_cookie_vencido(cliente_http):
    cliente_http.cookies.set("estanque_sessao", "nada")
    r = cliente_http.get("/demonstracao")
    assert r.status_code == 200 and '<a href="/entrar">Entrar</a>' in r.text


def test_ajuda_na_importacao(cliente_http, ana):
    html = cliente_http.get("/importar").text
    ajuda = html[html.index('<details class="cartao ajuda">'):html.index("</details>")]
    for trecho in ("Histórico", "Clientes atuais", "31/01/2025", "01/02 a 01/04/2025",
                   "Ainda não tenho histórico", "não gera análise"):
        assert trecho in ajuda, trecho
    assert 'id="modelos"' in html and 'id="verificar"' in html


def test_admin_sem_empresas(cliente_http, con, criar_usuario, entrar_como):
    entrar_como(criar_usuario("adm@a.com"))
    html = cliente_http.get("/admin").text
    for trecho in ("Crie a empresa", "Crie o usuário", "Entregue a senha provisória",
                   'href="#nova-empresa"', 'id="nova-empresa"'):
        assert trecho in html, trecho

    con.execute("INSERT INTO empresas (nome) VALUES ('Acme')")
    html = cliente_http.get("/admin").text
    assert "Comece por aqui" not in html and "passos.css" not in html


def test_telas_dos_passos_sem_estilo_nem_script_inline():
    arquivos = list((PASTA / "templates" / "passos").glob("*.html"))
    assert len(arquivos) == 5
    for arquivo in arquivos:
        texto = arquivo.read_text(encoding="utf-8")
        assert not re.search(r"\s(style|on[a-z]+)\s*=", texto, re.I), arquivo.name
        assert "|safe" not in texto.replace(" ", "") and "<script" not in texto, arquivo.name
