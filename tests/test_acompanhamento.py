"""A2: responsável, prazo e histórico de contatos."""
import copy
import re
from datetime import date, timedelta

import pytest

from estanque.relatorio import relatorio_demonstracao
from web import analises, contatos
from web.paginas import PASTA

NOTA = "Pediu proposta nova até sexta"


@pytest.fixture(scope="module")
def demonstracao():
    return relatorio_demonstracao()


@pytest.fixture
def cenario(con, criar_usuario, entrar_como, demonstracao):
    """Ana e Bia na Acme, Caio na Beta. Entra como Ana."""
    ids = {nome: criar_usuario(f"{nome}@a.com", "Beta" if nome == "caio" else "Acme")
           for nome in ("ana", "bia", "caio")}
    for nome, id_ in ids.items():
        con.execute("UPDATE usuarios SET nome = ? WHERE id = ?", (nome.capitalize(), id_))
    empresa, beta = (con.execute("SELECT id FROM empresas WHERE nome = ?", (n,)).fetchone()[0]
                     for n in ("Acme", "Beta"))
    relatorio = copy.deepcopy(demonstracao)
    relatorio["previsao"]["clientes"][0]["cliente_id"] = "Açaí/01 & <b>?x=1#y"
    analise = analises.salvar(con, empresa, "api", relatorio)
    alheia = analises.salvar(con, beta, "api", relatorio)
    return {"ids": ids, "empresa": empresa, "beta": beta, "analise": analise, "alheia": alheia,
            "relatorio": relatorio, "csrf": entrar_como(ids["ana"]),
            "codigo": relatorio["previsao"]["clientes"][0]["cliente_id"]}


def _url(cenario, caminho="", linha=0, analise=None):
    return f"/cliente{caminho}?analise={analise or cenario['analise']}&linha={linha}"


def _contato(http, cenario, linha=0, **campos):
    dados = {"csrf": cenario["csrf"], "canal": "ligacao", "resultado": "sem_resposta", "nota": "", **campos}
    return http.post(_url(cenario, "/contatos", linha), data=dados)


def _dono(http, cenario, responsavel="", prazo="", linha=0, **extra):
    return http.post(_url(cenario, "/responsavel", linha),
                     data={"csrf": cenario["csrf"], "responsavel": responsavel, "prazo": prazo, **extra})


def _quantos(con, tabela="contatos"):
    return con.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0]


def _situacao(con):
    return [tuple(linha) for linha in con.execute("SELECT situacao FROM acompanhamento").fetchall()]


def test_pagina_do_cliente_com_codigo_estranho(cliente_http, cenario):
    link = f'href="/cliente?analise={cenario["analise"]}&amp;linha=0"'
    for caminho in ("/clientes", "/esta-semana", "/relatorio"):
        texto = cliente_http.get(caminho).text
        assert link in texto and "<b>?x=1" not in texto, caminho
    pagina = cliente_http.get(_url(cenario))
    assert pagina.status_code == 200 and "Açaí/01 &amp; &lt;b&gt;?x=1#y" in pagina.text
    assert "Motivo e ação" in pagina.text and "Nenhum contato registrado" in pagina.text
    assert "default-src 'self'" in pagina.headers["content-security-policy"]
    assert 'href="/clientes" aria-current="page"' in pagina.text


def test_registrar_contato_marca_contatado_e_entra_na_linha_do_tempo(cliente_http, con, cenario,
                                                                     conteudo_banco):
    r = _contato(cliente_http, cenario, canal="reuniao", resultado="retorno_combinado",
                 nota=f"  {NOTA}\r\nSegunda linha ")
    assert r.status_code == 303 and r.headers["location"] == _url(cenario) + "#linha-do-tempo"
    assert _situacao(con) == [("contatado",)]
    linha = con.execute("SELECT * FROM contatos").fetchone()
    assert (linha["usuario_id"], linha["empresa_id"], linha["cliente_id"]) == (
        cenario["ids"]["ana"], cenario["empresa"], cenario["codigo"])
    assert linha["nota"] == f"{NOTA}\nSegunda linha"
    texto = cliente_http.get(_url(cenario)).text
    for trecho in ("Ana", "Reunião · Retorno combinado", NOTA, "Excluir este registro", " às "):
        assert trecho in texto
    semana = cliente_http.get("/esta-semana").text
    assert "Último contato:" in semana and "por Ana (Reunião: retorno combinado)" in semana
    assert NOTA not in semana
    auditoria = str([tuple(x) for x in con.execute("SELECT acao, detalhe FROM auditoria")])
    assert "contato registrado" in auditoria and "Pediu" not in auditoria and "Açaí" not in auditoria

    # Quem já está resolvido continua resolvido.
    con.execute("UPDATE acompanhamento SET situacao = 'resolvido'")
    _contato(cliente_http, cenario)
    assert _situacao(con) == [("resolvido",)] and _quantos(con) == 2


@pytest.mark.parametrize("campos,mensagem", [
    ({"canal": "pombo"}, "Escolha o canal"),
    ({"resultado": ""}, "Escolha o canal"),
    ({"nota": "x" * 281}, "O limite é de 280"),
])
def test_contato_invalido_nao_grava(cliente_http, con, cenario, campos, mensagem):
    r = _contato(cliente_http, cenario, **campos)
    assert r.status_code == 400 and mensagem in r.text
    assert _quantos(con) == 0 and _situacao(con) == []
    if "nota" in campos:
        assert "x" * 281 in r.text  # o que foi digitado não se perde


def test_nota_no_limite_e_escapada(cliente_http, con, cenario):
    nota = "<script>alert(1)</script>".ljust(278, "a") + "\r\nb"  # 280 para o navegador
    assert _contato(cliente_http, cenario, nota=nota).status_code == 303
    texto = cliente_http.get(_url(cenario)).text
    assert "<script>alert" not in texto and "&lt;script&gt;alert" in texto


def test_so_quem_criou_exclui(cliente_http, con, cenario, entrar_como):
    _contato(cliente_http, cenario, nota=NOTA)
    numero = con.execute("SELECT id FROM contatos").fetchone()[0]
    caminho = _url(cenario, f"/contatos/{numero}/excluir")
    csrf = entrar_como(cenario["ids"]["bia"])
    assert "Excluir este registro" not in cliente_http.get(_url(cenario)).text
    assert cliente_http.post(caminho, data={"csrf": csrf}).status_code == 403
    # Nem pelo endereço de outro cliente, nem por outra empresa.
    csrf = entrar_como(cenario["ids"]["ana"])
    assert cliente_http.post(_url(cenario, f"/contatos/{numero}/excluir", 1),
                             data={"csrf": csrf}).status_code == 404
    csrf = entrar_como(cenario["ids"]["caio"])
    assert cliente_http.post(_url(cenario, f"/contatos/{numero}/excluir", analise=cenario["alheia"]),
                             data={"csrf": csrf}).status_code == 404
    assert _quantos(con) == 1
    csrf = entrar_como(cenario["ids"]["ana"])
    r = cliente_http.post(caminho, data={"csrf": csrf})
    assert r.status_code == 303 and _quantos(con) == 0
    assert "contato excluído" in str([tuple(x) for x in con.execute("SELECT acao FROM auditoria")])


def test_responsavel_so_da_propria_empresa_e_ativo(cliente_http, con, cenario, criar_usuario):
    ids = cenario["ids"]
    admin = criar_usuario("adm@a.com")
    texto = cliente_http.get(_url(cenario)).text
    assert f'<option value="{ids["bia"]}">Bia</option>' in texto and "Caio" not in texto
    for alheio in (ids["caio"], admin, 999999, 2**70, "x", -1):
        r = _dono(cliente_http, cenario, alheio)
        assert r.status_code == 400 and "pessoa ativa da sua empresa" in r.text, alheio
    assert _quantos(con, "responsaveis") == 0
    r = _dono(cliente_http, cenario, ids["bia"], "2030-05-20", empresa_id=cenario["beta"])
    assert r.status_code == 303
    linha = con.execute("SELECT * FROM responsaveis").fetchone()
    assert (linha["empresa_id"], linha["responsavel_id"], linha["prazo"]) == (
        cenario["empresa"], ids["bia"], "2030-05-20")
    assert "Responsável: Bia" in cliente_http.get("/clientes").text

    # Desativada: continua no registro, mas não pode ser escolhida de novo.
    con.execute("UPDATE usuarios SET ativo = 0 WHERE id = ?", (ids["bia"],))
    texto = cliente_http.get(_url(cenario)).text
    assert "<option selected disabled>Bia (desativado)</option>" in texto
    assert f'value="{ids["bia"]}"' not in texto
    assert _dono(cliente_http, cenario, ids["bia"], linha=1).status_code == 400
    assert _dono(cliente_http, cenario, ids["bia"]).status_code == 400
    # Mudar só o prazo (o campo bloqueado não é enviado) mantém quem estava.
    r = cliente_http.post(_url(cenario, "/responsavel"),
                          data={"csrf": cenario["csrf"], "prazo": "2030-06-01"})
    assert r.status_code == 303
    assert con.execute("SELECT responsavel_id, prazo FROM responsaveis").fetchone()[1] == "2030-06-01"
    assert con.execute("SELECT responsavel_id FROM responsaveis").fetchone()[0] == ids["bia"]
    # Sem responsável e sem prazo, não sobra registro.
    assert _dono(cliente_http, cenario).status_code == 303 and _quantos(con, "responsaveis") == 0


@pytest.mark.parametrize("prazo", ["amanhã", "2030-13-01", "1900-01-01"])
def test_prazo_invalido(cliente_http, con, cenario, prazo):
    r = _dono(cliente_http, cenario, cenario["ids"]["bia"], prazo)
    assert r.status_code == 400 and "Confira o prazo" in r.text and _quantos(con, "responsaveis") == 0


def test_usuario_desativado_aparece_no_historico(cliente_http, con, cenario, entrar_como):
    _contato(cliente_http, cenario)
    con.execute("UPDATE usuarios SET ativo = 0 WHERE id = ?", (cenario["ids"]["ana"],))
    entrar_como(cenario["ids"]["bia"])
    assert "Ana (desativado)" in cliente_http.get(_url(cenario)).text


def test_csrf_em_todo_post(cliente_http, con, cenario):
    _contato(cliente_http, cenario)
    numero = con.execute("SELECT id FROM contatos").fetchone()[0]
    for caminho in ("/responsavel", "/contatos", f"/contatos/{numero}/excluir"):
        for csrf in ({}, {"csrf": "errado"}):
            r = cliente_http.post(_url(cenario, caminho), data={
                "canal": "email", "resultado": "sem_resposta", "prazo": "2030-01-01", **csrf})
            assert r.status_code == 403, caminho
    assert _quantos(con) == 1 and _quantos(con, "responsaveis") == 0


def test_cliente_de_outra_empresa_da_404(cliente_http, con, cenario, criar_usuario, entrar_como):
    for analise, linha in [(cenario["alheia"], 0), (cenario["analise"], 300), (999999, 0)]:
        assert cliente_http.get(_url(cenario, linha=linha, analise=analise)).status_code == 404
        for caminho in ("/responsavel", "/contatos", "/contatos/1/excluir"):
            r = cliente_http.post(_url(cenario, caminho, linha, analise), data={
                "csrf": cenario["csrf"], "canal": "email", "resultado": "sem_resposta"})
            assert r.status_code == 404, caminho
    assert _quantos(con) == 0 and _quantos(con, "responsaveis") == 0
    # O histórico de uma empresa não aparece na outra, mesmo com o mesmo código.
    _contato(cliente_http, cenario, nota=NOTA)
    _dono(cliente_http, cenario, cenario["ids"]["bia"], "2020-01-01")
    entrar_como(cenario["ids"]["caio"])
    for caminho in (_url(cenario, analise=cenario["alheia"]), "/esta-semana", "/clientes"):
        texto = cliente_http.get(caminho).text
        assert NOTA not in texto and "Bia" not in texto and "Prazo vencido" not in texto, caminho
    entrar_como(criar_usuario("adm@a.com"))
    assert cliente_http.get(_url(cenario)).status_code == 403
    cliente_http.cookies.clear()
    assert cliente_http.get(_url(cenario)).headers["location"] == "/entrar"


def test_historico_fica_apos_nova_analise_e_exclusao(cliente_http, con, cenario):
    _contato(cliente_http, cenario, nota=NOTA)
    _dono(cliente_http, cenario, cenario["ids"]["bia"], "2030-01-01")
    outra = copy.deepcopy(cenario["relatorio"])
    outra["previsao"]["clientes"].reverse()  # o cliente muda de posição
    nova = analises.salvar(con, cenario["empresa"], "arquivo", outra)
    ultima = len(outra["previsao"]["clientes"]) - 1
    antiga = cliente_http.get(_url(cenario)).text
    assert f'href="/cliente?analise={nova}&amp;linha={ultima}"' in antiga.replace("&linha", "&amp;linha")
    assert analises.apagar(con, cenario["empresa"], cenario["analise"])
    texto = cliente_http.get(_url(cenario, linha=ultima, analise=nova)).text
    assert NOTA in texto and 'value="2030-01-01"' in texto
    assert analises.apagar(con, cenario["empresa"], nova)
    assert _quantos(con) == 1 and _quantos(con, "responsaveis") == 1


def test_esta_semana_prazo_vencido_e_so_os_meus(cliente_http, con, cenario):
    ids, clientes = cenario["ids"], cenario["relatorio"]["previsao"]["clientes"]
    ontem = (date.fromisoformat(contatos.hoje()) - timedelta(days=1)).isoformat()
    _dono(cliente_http, cenario, ids["ana"], ontem, linha=50)    # fora dos 10 maiores
    _dono(cliente_http, cenario, ids["ana"], contatos.hoje(), linha=60)  # vence hoje: não venceu
    _dono(cliente_http, cenario, ids["bia"], ontem, linha=1)

    def nomes(texto):
        return re.findall(r'<h3 class="codigo-cliente"><a href="[^"]*linha=(\d+)"', texto)

    todos = cliente_http.get("/esta-semana").text
    assert "Prazo vencido (2)" in todos and "cartao-vencido" in todos
    assert nomes(todos)[:2] == ["1", "50"]
    assert nomes(todos)[2:] == ["0", *map(str, range(2, 11))]  # sem repetir o vencido
    meus = cliente_http.get("/esta-semana?meus=1").text
    assert nomes(meus) == ["50", "60"] and "Prazo vencido (1)" in meus
    assert clientes[1]["cliente_id"] not in meus
    assert 'href="/esta-semana?meus=1" aria-current="page"' in meus

    # Registrar dali volta para o mesmo filtro e marca como contatado.
    r = _contato(cliente_http, cenario, linha=60, voltar="esta-semana-meus")
    assert r.headers["location"] == "/esta-semana?meus=1"
    meus = cliente_http.get("/esta-semana?meus=1").text
    assert "Já contatados (1)" in meus and "Para contatar (0)" in meus
    r = _contato(cliente_http, cenario, linha=2, voltar="https://mal.example")
    assert r.headers["location"] == _url(cenario, linha=2) + "#linha-do-tempo"
    # Resolvido sai dos vencidos.
    r = cliente_http.post(f"/clientes/situacao?analise={cenario['analise']}", data={
        "csrf": cenario["csrf"], "linha": 50, "situacao": "resolvido", "voltar": "cliente"})
    assert r.headers["location"] == _url(cenario, linha=50) + "#situacao"
    assert "Prazo vencido" not in cliente_http.get("/esta-semana?meus=1").text
    assert "Prazo vencido em" not in cliente_http.get(_url(cenario, linha=50)).text


def test_telas_sem_estilo_nem_script_inline():
    for nome in ("cliente/index.html", "_contato.html", "semana/index.html"):
        texto = (PASTA / "templates" / nome).read_text(encoding="utf-8")
        assert not re.search(r"\s(style|on[a-z]+)\s*=", texto, re.I), nome
        assert "|safe" not in texto.replace(" ", "") and "<script" not in texto, nome
