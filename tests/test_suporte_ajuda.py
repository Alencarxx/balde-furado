"""Suporte por chamados, central de ajuda e a identidade da administração."""
import re
import smtplib

import pytest
from fastapi.testclient import TestClient

from web import ajuda, correio, recuperacao, sms, suporte
from web.paginas import PASTA
from web.rotas import admin as rotas_admin
from web.rotas import ajuda as rotas_ajuda
from web.rotas import suporte as rotas_suporte

DESCRICAO = "A planilha nao abre DESCRICAO-SECRETA"
ASSUNTO = "Erro ao importar ASSUNTO-SECRETO"
NOTA = "cliente parece irritado NOTA-INTERNA"


@pytest.fixture(autouse=True)
def sem_email(monkeypatch):
    """Nenhum teste envia e-mail de verdade, mesmo com SMTP no computador."""
    for nome in ("SMTP_HOST", "SMTP_SENHA"):
        monkeypatch.delenv(nome, raising=False)


class Pessoa:
    """Um navegador já autenticado."""

    def __init__(self, app, usuario_id, con, entrar_como, base):
        self.id = usuario_id
        self.csrf = entrar_como(usuario_id)
        self.http = TestClient(app, follow_redirects=False)
        self.http.cookies.update(base.cookies)
        base.cookies.clear()

    def get(self, url, **kwargs):
        return self.http.get(url, **kwargs)

    def post(self, url, **campos):
        return self.http.post(url, data={"csrf": self.csrf, **campos})


@pytest.fixture
def pessoas(cliente_http, con, criar_usuario, entrar_como):
    def nova(email, empresa=None):
        return Pessoa(cliente_http.app, criar_usuario(email, empresa), con, entrar_como, cliente_http)
    return nova


@pytest.fixture
def ana(pessoas):
    return pessoas("ana@acme.com", "Acme")


@pytest.fixture
def admin(pessoas):
    return pessoas("adm@a.com")


@pytest.fixture
def emails(monkeypatch):
    """Liga o envio e guarda o que sairia."""
    enviados = []
    monkeypatch.setattr(correio, "configuracao", lambda: {"url": "https://estanque.example"})
    monkeypatch.setattr(correio, "enviar",
                        lambda dados, para, assunto, texto: enviados.append((para, assunto, texto)))
    return enviados


def _abrir(pessoa, assunto=ASSUNTO, descricao=DESCRICAO, categoria="dados"):
    return pessoa.post("/suporte", categoria=categoria, assunto=assunto, descricao=descricao)


def _numero(resposta):
    assert resposta.status_code == 303, resposta.text
    return int(re.search(r"/suporte/(\d+)", resposta.headers["location"]).group(1))


def _chamado(con, numero):
    return dict(con.execute("SELECT * FROM chamados WHERE id = ?", (numero,)).fetchone())


def _auditoria(con):
    return "\n".join(f"{linha['acao']} | {linha['detalhe']}"
                     for linha in con.execute("SELECT acao, detalhe FROM auditoria ORDER BY id"))


def _selo(html, destino):
    """O número de novidades no link do menu, ou 0."""
    link = re.search(rf'<a href="{destino}"[^>]*>.*?</a>', html, re.S)
    assert link, destino
    achado = re.search(r'class="novidade">(\d+)<', link.group(0))
    return int(achado.group(1)) if achado else 0


# Chamados

def test_abrir_acompanhar_responder_e_encerrar(con, ana, admin):
    numero = _numero(_abrir(ana))
    chamado = _chamado(con, numero)
    assert (chamado["empresa_id"], chamado["usuario_id"], chamado["situacao"]) == (1, ana.id, "aberto")
    assert ASSUNTO in ana.get("/suporte").text and DESCRICAO in ana.get(f"/suporte/{numero}").text

    # O administrador vê na fila, com o selo no menu, que some ao abrir.
    fila = admin.get("/admin/chamados").text
    assert ASSUNTO in fila and "Acme" in fila and _selo(fila, "/admin/chamados") == 1
    tela = admin.get(f"/admin/chamados/{numero}").text
    assert DESCRICAO in tela and "ana@acme.com" in tela and _selo(tela, "/admin/chamados") == 0

    r = admin.post(f"/admin/chamados/{numero}/responder", texto="Tente o formato xlsx.",
                   situacao="aguardando_cliente")
    assert r.status_code == 303
    assert _selo(ana.get("/painel").text, "/suporte") == 1
    tela = ana.get(f"/suporte/{numero}").text
    assert "Tente o formato xlsx." in tela and "Suporte do Estanque" in tela and "adm@a.com" not in tela
    assert "Aguardando cliente" in tela and _selo(tela, "/suporte") == 0

    ana.post(f"/suporte/{numero}/responder", texto="Funcionou?")
    assert _chamado(con, numero)["situacao"] == "em_andamento"
    ana.post(f"/suporte/{numero}/encerrar")
    assert _chamado(con, numero)["situacao"] == "resolvido"
    assert ASSUNTO not in admin.get("/admin/chamados").text  # a fila padrão esconde os resolvidos
    assert ASSUNTO in admin.get("/admin/chamados?situacao=resolvido").text
    ana.post(f"/suporte/{numero}/responder", texto="Voltou a acontecer.")
    assert _chamado(con, numero)["situacao"] == "aberto"


def test_outra_empresa_recebe_404(con, ana, pessoas, admin):
    numero = _numero(_abrir(ana))
    admin.post(f"/admin/chamados/{numero}/nota", nota=NOTA)
    beto = pessoas("beto@beta.com", "Beta")
    antes = _chamado(con, numero)
    assert beto.get(f"/suporte/{numero}").status_code == 404
    assert beto.post(f"/suporte/{numero}/responder", texto="oi").status_code == 404
    assert beto.post(f"/suporte/{numero}/encerrar").status_code == 404
    assert beto.get("/suporte/999999").status_code == 404
    assert ASSUNTO not in beto.get("/suporte").text
    assert _selo(beto.get("/suporte").text, "/suporte") == 0
    assert _chamado(con, numero) == antes
    # Um colega da mesma empresa vê.
    carla = pessoas("carla@acme.com", "Acme")
    assert carla.get(f"/suporte/{numero}").status_code == 200


def test_empresa_e_usuario_vem_da_sessao(con, ana, pessoas):
    beto = pessoas("beto@beta.com", "Beta")
    r = ana.post("/suporte", categoria="duvida", assunto="Meu chamado", descricao="x",
                 empresa_id="2", usuario_id=str(beto.id), prioridade="urgente", situacao="resolvido")
    chamado = _chamado(con, _numero(r))
    assert (chamado["empresa_id"], chamado["usuario_id"]) == (1, ana.id)
    assert (chamado["prioridade"], chamado["situacao"]) == ("normal", "aberto")


def test_cliente_nao_entra_na_fila_nem_admin_abre_chamado(ana, admin):
    numero = _numero(_abrir(ana))
    for url in ["/admin/chamados", f"/admin/chamados/{numero}", "/admin/inicio"]:
        assert ana.get(url).status_code == 403, url
    assert ana.post(f"/admin/chamados/{numero}/responder", texto="x", situacao="aberto").status_code == 403
    assert ana.post(f"/admin/chamados/{numero}/nota", nota="x").status_code == 403
    assert admin.get("/suporte").status_code == 403
    assert _abrir(admin).status_code == 403


def test_nota_interna_nao_vaza(con, ana, admin, emails):
    numero = _numero(_abrir(ana))
    ana.get(f"/suporte/{numero}")
    emails.clear()
    antes = _chamado(con, numero)
    assert admin.post(f"/admin/chamados/{numero}/nota", nota=NOTA).status_code == 303
    assert admin.post(f"/admin/chamados/{numero}/prioridade", prioridade="urgente").status_code == 303
    depois = _chamado(con, numero)
    # Nada que o cliente enxergue muda, nem a data de atualização.
    for campo in ("situacao", "atualizado_em", "versao", "novo_para_cliente"):
        assert depois[campo] == antes[campo], campo
    assert emails == []

    assert NOTA in admin.get(f"/admin/chamados/{numero}").text
    for url in ["/suporte", f"/suporte/{numero}", f"/suporte/{numero}?ok=respondido", "/painel"]:
        html = ana.get(url).text
        assert NOTA not in html and "Nota interna" not in html, url
        assert "urgente" not in html.lower(), url
    assert _selo(ana.get("/painel").text, "/suporte") == 0

    # Mesmo com a situação mudando depois, o e-mail não leva nota nem texto algum.
    admin.post(f"/admin/chamados/{numero}/responder", texto="RESPOSTA-SECRETA", situacao="resolvido")
    assert len(emails) == 1
    tudo = " ".join(" ".join(e) for e in emails)
    for segredo in (NOTA, "RESPOSTA-SECRETA", DESCRICAO, ASSUNTO):
        assert segredo not in tudo, segredo


def test_auditoria_sem_o_texto(con, ana, admin):
    numero = _numero(_abrir(ana))
    ana.post(f"/suporte/{numero}/responder", texto="RESPOSTA-DO-CLIENTE")
    admin.post(f"/admin/chamados/{numero}/responder", texto="RESPOSTA-DO-ADMIN", situacao="em_andamento")
    admin.post(f"/admin/chamados/{numero}/nota", nota=NOTA)
    admin.post(f"/admin/chamados/{numero}/prioridade", prioridade="alta")
    ana.post(f"/suporte/{numero}/encerrar")
    registro = _auditoria(con)
    for acao in ("chamado aberto", "chamado respondido", "nota interna no chamado",
                 "situação do chamado", "prioridade do chamado", "chamado encerrado pelo cliente"):
        assert acao in registro, acao
    for texto in (ASSUNTO, DESCRICAO, "RESPOSTA-DO-CLIENTE", "RESPOSTA-DO-ADMIN", NOTA):
        assert texto not in registro, texto
        for url in ["/admin/auditoria", "/admin/inicio"]:
            assert texto not in admin.get(url).text


def test_html_digitado_aparece_como_texto(ana, admin):
    mau = '<img src=x onerror="alert(1)">'
    numero = _numero(_abrir(ana, assunto=mau, descricao=mau))
    admin.post(f"/admin/chamados/{numero}/responder", texto=mau, situacao="aberto")
    for pessoa, url in [(ana, "/suporte"), (ana, f"/suporte/{numero}"), (admin, "/admin/chamados"),
                        (admin, f"/admin/chamados/{numero}")]:
        html = pessoa.get(url).text
        assert "<img src=x" not in html and "&lt;img src=x" in html, url


def test_limites_de_tamanho(con, ana, admin):
    for campos in [{"categoria": "inventada"}, {"assunto": "oi"}, {"assunto": "a" * 121},
                   {"descricao": "   "}, {"descricao": "a" * 4001}]:
        r = _abrir(ana, **campos)
        assert r.status_code == 400, campos
    assert con.execute("SELECT COUNT(*) FROM chamados").fetchone()[0] == 0
    # Quebras de linha contam um caractere, como no navegador, e o nulo é descartado.
    numero = _numero(_abrir(ana, descricao="a\r\n" * 2000 + "\x00"))
    assert len(_chamado(con, numero)["descricao"]) <= 4000
    assert ana.post(f"/suporte/{numero}/responder", texto="a" * 4001).status_code == 400
    assert ana.post(f"/suporte/{numero}/responder", texto=" ").status_code == 400
    assert admin.post(f"/admin/chamados/{numero}/nota", nota="a" * 4001).status_code == 400
    r = admin.post(f"/admin/chamados/{numero}/responder", texto="a" * 4001, situacao="aberto")
    assert r.status_code == 400
    r = admin.post(f"/admin/chamados/{numero}/responder", texto="", situacao="aberto")
    assert r.status_code == 400  # nada mudou
    assert admin.post(f"/admin/chamados/{numero}/responder", texto="x", situacao="sumiu").status_code == 400
    assert admin.post(f"/admin/chamados/{numero}/prioridade", prioridade="máxima").status_code == 400
    assert con.execute("SELECT COUNT(*) FROM mensagens_chamado").fetchone()[0] == 0


def test_limite_por_hora(con, ana, pessoas):
    primeiro = _numero(_abrir(ana))
    for _ in range(suporte.MAX_CHAMADOS_HORA - 1):
        _numero(_abrir(ana))
    r = _abrir(ana, descricao="o sexto")
    assert r.status_code == 429 and "o sexto" in r.text  # o que foi digitado não se perde
    assert con.execute("SELECT COUNT(*) FROM chamados").fetchone()[0] == suporte.MAX_CHAMADOS_HORA
    # O limite é por usuário, e a janela anda.
    _numero(_abrir(pessoas("carla@acme.com", "Acme")))
    con.execute("UPDATE chamados SET criado_em = '2020-01-01 00:00:00'")
    _numero(_abrir(ana))

    for _ in range(suporte.MAX_RESPOSTAS_HORA):
        assert ana.post(f"/suporte/{primeiro}/responder", texto="mais").status_code == 303
    r = ana.post(f"/suporte/{primeiro}/responder", texto="demais")
    assert r.status_code == 429 and "demais" in r.text
    total = con.execute("SELECT COUNT(*) FROM mensagens_chamado").fetchone()[0]
    assert total == suporte.MAX_RESPOSTAS_HORA


def test_filtros_da_fila(ana, pessoas, admin):
    beto = pessoas("beto@beta.com", "Beta")
    da_acme = _numero(_abrir(ana, assunto="Chamado da Acme"))
    _numero(_abrir(beto, assunto="Chamado da Beta"))
    admin.post(f"/admin/chamados/{da_acme}/prioridade", prioridade="urgente")

    def vistos(consulta=""):
        html = admin.get("/admin/chamados" + consulta).text
        return [n for n in ("Acme", "Beta") if f"Chamado da {n}" in html]

    assert vistos() == ["Acme", "Beta"]
    html = admin.get("/admin/chamados").text
    assert html.index("Chamado da Acme") < html.index("Chamado da Beta")  # urgente primeiro
    assert vistos("?empresa=2") == ["Beta"]
    assert vistos("?prioridade=urgente") == ["Acme"]
    assert vistos("?prioridade=baixa") == []
    assert vistos("?situacao=resolvido") == []
    assert vistos("?situacao=todas") == ["Acme", "Beta"]
    assert vistos("?situacao=xyz&empresa=abc&prioridade=%27") == ["Acme", "Beta"]
    assert vistos("?empresa=" + "9" * 40) == ["Acme", "Beta"]


def test_novidade_que_chega_durante_a_leitura_nao_se_perde(con, ana, admin):
    numero = _numero(_abrir(ana))
    antigo = suporte.para_o_admin(con, numero)
    ana.post(f"/suporte/{numero}/responder", texto="chegou enquanto o admin abria")
    suporte.marcar_lido(con, antigo, para_admin=True)
    assert _chamado(con, numero)["novo_para_admin"] == 1
    admin.get(f"/admin/chamados/{numero}")
    assert _chamado(con, numero)["novo_para_admin"] == 0


def test_todo_post_exige_csrf(con, ana, admin):
    numero = _numero(_abrir(ana))
    admin.post("/ajuda/artigos", titulo="Um", publico="todos", texto="x")
    antes = (_chamado(con, numero), con.execute("SELECT COUNT(*) FROM artigos_ajuda").fetchone()[0])
    caminhos = [rota.path.format(chamado_id=numero, artigo_id=1)
                for rotas in (rotas_suporte.rotas, rotas_ajuda.rotas)
                for rota in rotas.routes if "POST" in rota.methods]
    assert len(caminhos) == 9
    campos = {"categoria": "duvida", "assunto": "Assunto", "descricao": "d", "texto": "t", "titulo": "t",
              "publico": "todos", "situacao": "resolvido", "nota": "n", "prioridade": "alta",
              "confirmo": "sim"}
    for caminho in caminhos:
        quem = admin if caminho.startswith(("/admin", "/ajuda")) else ana
        for extra in ({}, {"csrf": "errado"}):
            r = quem.http.post(caminho, data={**campos, **extra})
            assert r.status_code == 403, caminho
    assert (_chamado(con, numero), con.execute("SELECT COUNT(*) FROM artigos_ajuda").fetchone()[0]) == antes


def test_sem_sessao(cliente_http):
    for url in ["/suporte", "/suporte/1", "/admin/chamados", "/admin/inicio", "/ajuda",
                "/ajuda/usuario/primeiros-passos", "/ajuda/admin/empresas", "/ajuda/artigos/1"]:
        assert cliente_http.get(url).headers["location"] == "/entrar", url


# E-mail

def test_aviso_por_email_sem_o_texto(ana, admin, pessoas, emails):
    pessoas("outro@adm.com")
    numero = _numero(_abrir(ana))
    assert sorted(e[0] for e in emails) == ["adm@a.com", "outro@adm.com"]
    for _, assunto, texto in emails:
        assert f"https://estanque.example/admin/chamados/{numero}" in texto
        assert str(numero) in assunto
        assert ASSUNTO not in assunto + texto and DESCRICAO not in assunto + texto
    emails.clear()

    # Um aviso por vez: outro só depois que o chamado for aberto.
    ana.post(f"/suporte/{numero}/responder", texto="um")
    assert emails == []
    admin.get(f"/admin/chamados/{numero}")
    ana.post(f"/suporte/{numero}/responder", texto="dois")
    assert len(emails) == 2
    emails.clear()

    admin.post(f"/admin/chamados/{numero}/responder", texto="RESPOSTA", situacao="em_andamento")
    admin.post(f"/admin/chamados/{numero}/responder", texto="OUTRA", situacao="em_andamento")
    assert [e[0] for e in emails] == ["ana@acme.com"]
    assert f"https://estanque.example/suporte/{numero}" in emails[0][2]
    assert "RESPOSTA" not in emails[0][1] + emails[0][2]


def test_usuario_desativado_nao_recebe(con, ana, admin, emails):
    numero = _numero(_abrir(ana))
    con.execute("UPDATE usuarios SET ativo = 0 WHERE id = ?", (ana.id,))
    emails.clear()
    admin.post(f"/admin/chamados/{numero}/responder", texto="oi", situacao="aberto")
    assert emails == []


def test_falha_no_email_nao_quebra(con, ana, admin, emails, monkeypatch, caplog):
    def falhar(*_):
        raise smtplib.SMTPAuthenticationError(535, b"SEGREDO-DO-SERVIDOR ana@acme.com")
    monkeypatch.setattr(correio, "enviar", falhar)
    numero = _numero(_abrir(ana))
    r = admin.post(f"/admin/chamados/{numero}/responder", texto="oi", situacao="aberto")
    assert r.status_code == 303
    registro = _auditoria(con)
    assert f"falha no aviso de chamado | chamado {numero}: SMTPAuthenticationError 535" in registro
    assert "SEGREDO-DO-SERVIDOR" not in registro + caplog.text


def test_sem_email_configurado(ana, admin, monkeypatch):
    monkeypatch.setattr(correio, "enviar", lambda *_: pytest.fail("não deveria enviar"))
    numero = _numero(_abrir(ana))
    assert admin.post(f"/admin/chamados/{numero}/responder", texto="oi",
                      situacao="aberto").status_code == 303


# Central de ajuda

def test_manuais_por_papel(ana, admin):
    indice = ana.get("/ajuda").text
    assert "Manual do usuário" in indice and "Manual do administrador" not in indice
    assert "/ajuda/admin/" not in indice and "/ajuda/artigos/novo" not in indice
    indice = admin.get("/ajuda").text
    assert "Manual do usuário" in indice and "Manual do administrador" in indice

    for artigo in ajuda.manual("usuario"):
        assert ana.get(artigo["endereco"]).status_code == 200, artigo["endereco"]
        assert artigo["endereco"] in ana.get("/ajuda").text
    for artigo in ajuda.manual("admin"):
        assert ana.get(artigo["endereco"]).status_code == 404, artigo["endereco"]
        assert admin.get(artigo["endereco"]).status_code == 200
    for url in ["/ajuda/admin/nao-existe", "/ajuda/outro/primeiros-passos", "/ajuda/usuario/nao-existe",
                "/ajuda/artigos/novo", "/ajuda/artigos/1/editar", "/ajuda/artigos/999"]:
        assert ana.get(url).status_code == 404, url


def test_artigos_que_acompanham_o_sistema(ana, admin):
    temas = {"usuario": ["primeiros-passos", "preparar-planilha", "verificar-e-importar", "ler-o-painel",
                         "esta-semana", "atualizar-e-simular", "resultados", "conta-e-senha", "suporte"],
             "admin": ["empresas", "usuarios", "senhas", "chaves-de-api", "auditoria", "chamados",
                       "artigos-de-ajuda"]}
    for nome, slugs in temas.items():
        artigos = ajuda.manual(nome)
        assert [a["slug"] for a in artigos] == slugs
        for artigo in artigos:
            assert artigo["titulo"] and artigo["resumo"] and artigo["texto"].strip()
            assert "{" not in artigo["texto"], artigo["slug"]  # nenhum valor ficou por preencher
            # O botão do artigo leva a uma tela que existe para quem lê.
            if artigo["tela"]:
                quem = ana if nome == "usuario" else admin
                assert quem.get(artigo["tela"]["destino"]).status_code == 200, artigo["tela"]["destino"]


def test_ajuda_bate_com_os_limites_do_sistema():
    def texto(nome, slug):
        return next(a["texto"] for a in ajuda.manual(nome) if a["slug"] == slug)

    ajuda_suporte = texto("usuario", "suporte")
    assert f"até {suporte.MAX_CHAMADOS_HORA} chamados" in ajuda_suporte
    assert f"até {suporte.MAX_RESPOSTAS_HORA} respostas" in ajuda_suporte
    for situacao in suporte.SITUACOES.values():
        assert situacao in ajuda_suporte and situacao in texto("admin", "chamados")
    for coluna in ("cliente_id", "meses_de_casa", "nps", "cancelou", "data_foto", "tipo_cancelamento"):
        assert coluna in texto("usuario", "preparar-planilha")


def test_busca(ana, admin):
    r = ana.get("/ajuda", params={"q": "SENHA provisoria"})
    assert "/ajuda/usuario/primeiros-passos" in r.text and "/ajuda/admin/" not in r.text
    assert "/ajuda/admin/senhas" in admin.get("/ajuda", params={"q": "senha provisória"}).text
    assert "0 resultados" in ana.get("/ajuda", params={"q": "zzzz-nada"}).text
    r = ana.get("/ajuda", params={"q": '"><script>alert(1)</script>'})
    assert r.status_code == 200 and "<script>alert" not in r.text
    assert ana.get("/ajuda", params={"q": "a" * 5000}).status_code == 200


def test_admin_cria_edita_e_apaga_artigos(con, ana, admin):
    texto = "Primeiro paragrafo.\n\n## Passos\n- um <script>alert(1)</script>\n- dois\n\n1. tres"
    r = admin.post("/ajuda/artigos", titulo="Cobrança PALAVRA-UNICA", publico="admin", texto=texto)
    assert r.status_code == 303
    numero = int(re.search(r"/ajuda/artigos/(\d+)", r.headers["location"]).group(1))
    url = f"/ajuda/artigos/{numero}"
    html = admin.get(url).text
    assert "<h2>Passos</h2>" in html and "<li>dois</li>" in html and "<ol><li>tres</li></ol>" in html
    assert "<script>alert" not in html and "&lt;script&gt;" in html

    # Só de administrador: o cliente não vê, não acha e não altera.
    assert ana.get(url).status_code == 404
    assert "PALAVRA-UNICA" not in ana.get("/ajuda").text
    assert "0 resultados" in ana.get("/ajuda", params={"q": "paragrafo palavra-unica"}).text
    assert ana.post(url, titulo="x", publico="todos", texto="y").status_code == 404
    assert ana.post(f"{url}/apagar", confirmo="sim").status_code == 404
    assert ana.post("/ajuda/artigos", titulo="x", publico="todos", texto="y").status_code == 404

    assert admin.post(url, titulo="Cobrança PALAVRA-UNICA", publico="todos", texto=texto).status_code == 303
    html = ana.get(url).text
    assert "PALAVRA-UNICA" in html and "Editar artigo" not in html
    assert "PALAVRA-UNICA" in ana.get("/ajuda").text

    assert admin.post(f"{url}/apagar").status_code == 400  # sem "Confirmo"
    assert admin.post(f"{url}/apagar", confirmo="sim").status_code == 303
    assert admin.get(url).status_code == 404
    registro = _auditoria(con)
    for acao in ("criado", "alterado", "apagado"):
        assert f"artigo de ajuda {acao} | artigo {numero}" in registro
    assert "PALAVRA-UNICA" not in registro


def test_artigo_invalido(con, admin):
    for campos in [{"titulo": " "}, {"titulo": "a" * 121}, {"publico": "ninguem"}, {"texto": " "},
                   {"texto": "a" * 20001}]:
        r = admin.post("/ajuda/artigos", **{"titulo": "T", "publico": "todos", "texto": "x", **campos})
        assert r.status_code == 400, campos
    assert con.execute("SELECT COUNT(*) FROM artigos_ajuda").fetchone()[0] == 0


def test_blocos():
    assert ajuda.blocos("a\nb\n\n- c\n- d\n## E\n1. f\n2. g\nh") == [
        ("paragrafo", "a b"), ("lista", ["c", "d"]), ("titulo", "E"), ("numerada", ["f", "g"]),
        ("paragrafo", "h")]


# Identidade da administração

def test_admin_e_reconhecivel_e_o_cliente_nao(ana, admin):
    for url in ["/admin/inicio", "/admin", "/admin/auditoria", "/admin/chamados", "/ajuda",
                "/configuracoes"]:
        html = admin.get(url).text
        assert 'data-area="admin"' in html, url
        assert '<div class="faixa-admin">' in html and ">Administração</strong>" in html, url
        assert "<title>Administração · " in html, url
        assert "/static/admin.css" in html, url
    for url in ["/painel", "/suporte", "/ajuda", "/configuracoes"]:
        html = ana.get(url).text
        assert "faixa-admin" not in html and "data-area" not in html and "admin.css" not in html, url
        assert "<title>Administração" not in html, url


def test_menu_dos_dois_lados(ana, admin):
    html = admin.get("/admin/inicio").text
    for destino in ["/admin/inicio", "/admin/chamados", "/admin", "/admin/auditoria", "/ajuda"]:
        assert f'href="{destino}"' in html, destino
    assert 'href="/suporte"' not in html
    html = ana.get("/painel").text
    assert 'href="/ajuda"' in html and 'href="/suporte"' in html and "/admin/" not in html


def test_inicio_do_admin(con, ana, admin, pessoas):
    pessoas("beto@beta.com", "Beta")
    con.execute("UPDATE empresas SET ativa = 0 WHERE nome = 'Beta'")
    _abrir(ana)
    html = admin.get("/admin/inicio").text

    def valor(titulo):
        return re.search(rf"<h2>{titulo}</h2>\s*<p class=\"valor\">(\d+)</p>", html).group(1)

    assert valor("Empresas ativas") == "1" and "1 desativada ·" in html
    assert valor("Usuários ativos") == "2" and valor("Chamados abertos") == "1"
    assert "chamado aberto" in html and "1 com novidade" in html
    assert DESCRICAO not in html and ASSUNTO not in html


def _cores(arquivo):
    css = (PASTA / "static" / arquivo).read_text(encoding="utf-8")
    pares = re.findall(r"--([\w-]+): light-dark\((#\w{6}), (#\w{6})\);", css)
    fixas = re.findall(r"--([\w-]+): (#\w{6});", css)
    return {nome: (claro, escuro) for nome, claro, escuro in pares} | {nome: (c, c) for nome, c in fixas}


def _luz(cor):
    canais = [int(cor[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = [c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in canais]
    return .2126 * r + .7152 * g + .0722 * b


@pytest.mark.parametrize("texto, fundo", [
    ("texto", "destaque"), ("texto-suave", "destaque"), ("acao", "fundo"), ("acao", "superficie"),
    ("acao", "destaque"), ("sobre-acao", "acao"), ("sobre-faixa-admin", "faixa-admin"),
])
def test_contraste_da_administracao(texto, fundo):
    cores = _cores("estilo.css") | _cores("admin.css")
    for tema, indice in [("claro", 0), ("escuro", 1)]:
        maior, menor = sorted((_luz(cores[texto][indice]), _luz(cores[fundo][indice])), reverse=True)
        assert (maior + .05) / (menor + .05) >= 4.5, tema


def test_telas_novas_sem_estilo_nem_script_inline():
    modelos = PASTA / "templates"
    arquivos = [modelos / "_faixa_admin.html",
                *(a for pasta in ("suporte", "ajuda", "inicio_admin")
                  for a in (modelos / pasta).glob("*.html"))]
    assert len(arquivos) == 10
    for arquivo in arquivos:
        texto = arquivo.read_text(encoding="utf-8")
        assert not re.search(r"\s(style|on[a-z]+)\s*=", texto, re.I), arquivo.name
        assert "|safe" not in texto.replace(" ", "") and "<script" not in texto, arquivo.name


# Junção com a recuperação de acesso

def test_pagina_inicial_leva_as_secoes_de_acesso(con, admin):
    html = admin.get("/admin/inicio").text
    for destino in ("/admin/email", "/configuracoes#codigos", "/ajuda/admin/senhas", "/ajuda"):
        assert f'href="{destino}"' in html, destino
    assert "não configurado" in html and "desligado" in html and "ainda não tem códigos" in html
    recuperacao.gerar_codigos(con, admin.id)
    html = admin.get("/admin/inicio").text
    assert "Seus códigos sem uso: <strong>10</strong>" in html and "ainda não tem códigos" not in html


def test_faixa_nas_telas_de_acesso_do_admin(ana, admin):
    for url in ["/admin/email", "/configuracoes"]:
        html = admin.get(url).text
        assert 'data-area="admin"' in html and 'class="faixa-admin"' in html and "senha.js" in html, url
    assert 'href="/admin/email"' in admin.get("/admin/inicio").text
    html = ana.get("/configuracoes").text
    assert 'data-area="admin"' not in html and "/admin/email" not in html


def test_telas_sem_sessao_com_chamado_pendente(cliente_http, ana, monkeypatch):
    _abrir(ana)  # há novidade para o administrador, mas ninguém entrou nestas telas
    for nome, valor in (("TWILIO_ACCOUNT_SID", "ACteste"), ("TWILIO_AUTH_TOKEN", "x"),
                        ("TWILIO_REMETENTE", "+15550001111")):
        monkeypatch.setenv(nome, valor)
    for url in ["/entrar", "/esqueci-senha", "/recuperar/codigo", "/recuperar/sms", "/redefinir-senha",
                "/nao-existe"]:
        r = cliente_http.get(url)
        assert r.status_code == (404 if url == "/nao-existe" else 200), url
        assert 'class="novidade"' not in r.text and "faixa-admin" not in r.text, url
        assert "senha.js" in r.text, url
    politica = cliente_http.get("/redefinir-senha").headers["Content-Security-Policy"]
    assert "script-src 'sha256-" in politica and "'self'" in politica.split("script-src", 1)[1]


def test_ajuda_bate_com_a_recuperacao_de_acesso():
    def texto(nome, slug):
        return next(a["texto"] for a in ajuda.manual(nome) if a["slug"] == slug)

    senhas = texto("admin", "senhas")
    assert f"São {recuperacao.QUANTOS_CODIGOS} códigos" in senhas
    assert f"vale {recuperacao.VALIDADE_SMS // 60} minutos e aceita {recuperacao.MAX_TENTATIVAS_SMS}" in senhas
    assert f"limite de {recuperacao.MAX_SMS_CONTA} pedidos por conta e {recuperacao.MAX_SMS_IP} por" in senhas
    assert f"{recuperacao.MAX_SMS_DIA} SMS por dia" in senhas
    assert f"até {rotas_admin.MAX_ENVIOS} envios" in senhas and f"até {rotas_admin.MAX_ENVIOS} testes" in senhas
    for variavel in (*sms.VARIAVEIS, *correio.VARIAVEIS.values()):
        assert variavel in senhas, variavel
    assert "conta paga na Twilio" in senhas and "desligado sem configuração" in senhas
    assert "Mostrar a senha" in texto("usuario", "conta-e-senha")
