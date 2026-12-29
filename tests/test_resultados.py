import copy
import io
import json
import re
from datetime import datetime, timedelta, timezone

import pytest
from openpyxl import Workbook, load_workbook

from estanque import planilhas
from estanque.dados import ErroNosDados, gerar_ficticios
from estanque.relatorio import gerar_relatorio, relatorio_demonstracao
from estanque.verificacao import (avaliar, gerar_modelo_resultados, ler_resultados, resumir)
from web import analises
from web.paginas import PASTA


@pytest.fixture(scope="module")
def demonstracao():
    return relatorio_demonstracao()


@pytest.fixture
def relatorio(demonstracao):
    return copy.deepcopy(demonstracao)


@pytest.fixture
def acme(criar_usuario, entrar_como, con):
    """Entra como cliente da Acme; devolve (id da empresa, csrf, id do usuário)."""
    usuario_id = criar_usuario("c@a.com", "Acme")
    csrf = entrar_como(usuario_id)
    empresa = con.execute("SELECT empresa_id FROM usuarios WHERE id = ?", (usuario_id,)).fetchone()[0]
    return empresa, csrf, usuario_id


@pytest.fixture
def beta(criar_usuario, con):
    criar_usuario("b@b.com", "Beta")
    return con.execute("SELECT id FROM empresas WHERE nome = 'Beta'").fetchone()[0]


def _clientes(quantos):
    """Risco e receita decrescentes: C000 é o de maior risco."""
    return [{"cliente_id": f"C{i:03d}", "risco": (quantos - i) / (quantos + 1), "mrr": 100.0 + i,
             "mrr_em_risco": (quantos - i) / (quantos + 1) * (100.0 + i)} for i in range(quantos)]


def _csv(linhas, cabecalho="cliente_id;cancelou"):
    return (cabecalho + "\n" + "".join(f"{c};{v}\n" for c, v in linhas)).encode()


def _xlsx(linhas):
    livro = Workbook()
    livro.active.append(["cliente_id", "cancelou"])
    for linha in linhas:
        livro.active.append(list(linha))
    arquivo = io.BytesIO()
    livro.save(arquivo)
    return arquivo.getvalue()


def _resultados_do(relatorio, saem=40):
    """Cancelam os `saem` de maior risco; os demais ficam."""
    clientes = sorted(relatorio["previsao"]["clientes"], key=lambda c: -c["risco"])
    return [(c["cliente_id"], int(i < saem)) for i, c in enumerate(clientes)]


def _enviar(http, analise_id, csrf, conteudo, nome="resultados.csv"):
    dados = {} if csrf is None else {"csrf": csrf}
    return http.post(f"/resultados/{analise_id}", data=dados, files={"arquivo": (nome, conteudo)})


def _guardadas(con):
    return [dict(linha) for linha in con.execute("SELECT * FROM verificacoes ORDER BY analise_id")]


# Cálculo

def test_resumo_conta_o_topo_as_faixas_e_a_receita():
    clientes = _clientes(40)
    # Saem 12: os 8 de maior risco e 4 do fim. Dois ficam sem resultado.
    resultados = {c["cliente_id"]: int(i < 8 or i >= 36) for i, c in enumerate(clientes)}
    resultados["C020"] = None
    del resultados["C021"]
    resultados["ZZZ"] = 1
    r = resumir(clientes, resultados)

    assert (r["total"], r["comparados"], r["sem_resultado"], r["fora_da_analise"]) == (40, 38, 2, 1)
    assert r["cancelamentos"] == 12 and r["acertos_topo"] == 8  # os 12 do topo têm só os 8
    assert r["mrr_perdido"] == sum(c["mrr"] for i, c in enumerate(clientes) if i < 8 or i >= 36)
    assert r["mrr_perdido_apontado"] == sum(c["mrr"] for c in clientes[:8])
    assert r["mrr_em_risco_previsto"] == pytest.approx(
        sum(c["mrr_em_risco"] for i, c in enumerate(clientes) if i not in (20, 21)))
    assert sum(f["clientes"] for f in r["faixas"]) == 38
    assert sum(f["cancelaram"] for f in r["faixas"]) == 12
    assert [f["faixa"] for f in r["faixas"]] == ["Menos de 10%", "10% a 25%", "25% a 50%", "50% ou mais"]
    assert avaliar(r)["acaso"] == pytest.approx(12 * 12 / 38)
    assert "C0" not in json.dumps(r)


def test_resumo_sem_nenhum_cliente_em_comum():
    with pytest.raises(ErroNosDados, match="Nenhum cliente desta análise"):
        resumir(_clientes(5), {"X1": 1, "C001": None})


@pytest.mark.parametrize("saiu,ficou,acertos,texto,poucos", [
    (3, 97, 3, "Não dá para concluir", False),
    (9, 91, 9, "Não dá para concluir", False),
    (50, 9, 50, "Não dá para concluir", False),
    (0, 50, 0, "Não dá para concluir", False),
    (50, 0, 50, "Não dá para concluir", False),
    (10, 90, 1, "não foi melhor que o acaso", True),
    (10, 90, 2, "ainda pode ser sorte", True),
    (40, 260, 30, "A previsão foi melhor que o acaso", False),
])
def test_conclusao(saiu, ficou, acertos, texto, poucos):
    a = avaliar({"comparados": saiu + ficou, "cancelamentos": saiu, "acertos_topo": acertos})
    assert texto in a["texto"] and a["poucos"] is poucos
    assert a["conclui"] is (min(saiu, ficou) >= 10)


def test_conclusao_com_o_maior_arquivo():
    a = avaliar({"comparados": 50_000, "cancelamentos": 25_000, "acertos_topo": 13_000})
    assert a["texto"] == "A previsão foi melhor que o acaso."


@pytest.mark.parametrize("nome,conteudo", [
    ("r.csv", _csv([("C1", "1"), ("C2", "0"), ("C3", ""), (" C4 ", "1,0")])),
    ("r.xlsx", _xlsx([("C1", 1), ("C2", 0), ("C3", None), ("C4", 1.0)])),
])
def test_leitura_csv_e_excel(nome, conteudo):
    assert ler_resultados(nome, conteudo) == {"C1": 1, "C2": 0, "C3": None, "C4": 1}


@pytest.mark.parametrize("nome,conteudo,mensagem", [
    ("r.txt", b"x", "CSV"),
    ("r.csv", b"", "vazio"),
    ("r.csv", b"cliente_id;cancelou\n", "não tem clientes"),
    ("r.xlsx", b"isto nao e um zip", "Não consegui abrir"),
    ("r.csv", _csv([("C1", "1")], "cliente;cancelou"), "cliente_id"),
    ("r.csv", _csv([("C1", "1")], "cliente_id;saiu"), "cancelou"),
    ("r.csv", _csv([("C1", "talvez")]), "só 0, 1"),
    ("r.csv", _csv([("C1", "2")]), "só 0, 1"),
    ("r.csv", _csv([("", "1")]), "sem cliente_id"),
    ("r.csv", _csv([("C1", "1"), ("C1", "0")]), "repetido"),
    ("r.csv", _csv([("x" * 65, "1")]), "até 64"),
])
def test_arquivos_recusados(nome, conteudo, mensagem):
    with pytest.raises(ErroNosDados, match=mensagem):
        ler_resultados(nome, conteudo)


def test_aceita_sim_e_nao_avisando():
    avisos = []
    conteudo = _csv([("C1", "sim"), ("C2", "Não"), ("C3", "1")])
    assert ler_resultados("r.csv", conteudo, avisos) == {"C1": 1, "C2": 0, "C3": 1}
    assert [(a.codigo, a.linha, a.valor) for a in avisos] == [("simnao_texto", 2, "sim"),
                                                              ("simnao_texto", 3, "Não")]


def test_limite_de_linhas(monkeypatch):
    monkeypatch.setattr(planilhas, "MAX_LINHAS", 3)
    for nome, conteudo in [("r.csv", _csv([(f"C{i}", 0) for i in range(4)])),
                           ("r.xlsx", _xlsx([(f"C{i}", 0) for i in range(4)]))]:
        with pytest.raises(ErroNosDados, match="limite é de 3"):
            ler_resultados(nome, conteudo)


def test_modelo_guarda_codigos_como_texto():
    codigos = ['=HYPERLINK("http://x";"y")', "+55", "-2", "@soma", "007", "a\x00b", "123456789012345678"]
    clientes = [{"cliente_id": c, "risco": 0.5, "mrr": 1.0, "mrr_em_risco": 0.5} for c in codigos]
    conteudo = gerar_modelo_resultados(clientes)
    aba = load_workbook(io.BytesIO(conteudo)).active
    celulas = [linha[0] for linha in aba.iter_rows(min_row=2)]
    assert all(c.data_type == "s" for c in celulas)
    assert {c.value for c in celulas} == {c.replace("\x00", "") for c in codigos}
    assert [c.value for c in aba[1]] == ["cliente_id", "cancelou"]

    # O modelo volta inteiro: todos casam com a análise, ainda sem resultado.
    lidos = ler_resultados("m.xlsx", conteudo)
    assert set(lidos.values()) == {None} and len(lidos) == len(codigos)
    resumo = resumir(clientes, {codigo: 1 for codigo in lidos})
    assert resumo["comparados"] == len(codigos) and resumo["fora_da_analise"] == 0


def test_aceita_codigo_protegido_do_csv_do_sistema():
    clientes = [{"cliente_id": "=1+1", "risco": 0.5, "mrr": 1.0, "mrr_em_risco": 0.5}]
    r = resumir(clientes, {"'=1+1": 1})
    assert r["comparados"] == 1 and r["fora_da_analise"] == 0


# Telas

def test_sem_sessao_e_admin(cliente_http, criar_usuario, entrar_como):
    for caminho in ("/resultados", "/resultados/1", "/resultados/1/modelo.xlsx"):
        r = cliente_http.get(caminho)
        assert r.status_code == 303 and r.headers["location"] == "/entrar", caminho
    r = _enviar(cliente_http, 1, "x", b"x")
    assert r.status_code == 303 and r.headers["location"] == "/entrar"
    csrf = entrar_como(criar_usuario("adm@a.com"))
    for caminho in ("/resultados", "/resultados/1", "/resultados/1/modelo.xlsx"):
        assert cliente_http.get(caminho).status_code == 403, caminho
    assert _enviar(cliente_http, 1, csrf, b"x").status_code == 403


def test_sem_analise_e_menu(cliente_http, acme):
    r = cliente_http.get("/resultados")
    assert r.status_code == 200 and "Ainda não há análises" in r.text
    assert 'href="/resultados" aria-current="page"' in r.text
    assert "resultados.js" not in r.text
    assert 'href="/resultados"' in cliente_http.get("/painel").text


def test_uma_analise_explica_o_que_falta(cliente_http, con, acme, relatorio):
    id_ = analises.salvar(con, acme[0], "arquivo", relatorio)
    r = cliente_http.get("/resultados")
    assert "Falta uma segunda análise para comparar" in r.text
    assert "60 dias depois" in r.text and f'href="/resultados/{id_}"' in r.text
    assert 'data-grafico="evolucao"' not in r.text and "resultados.js" not in r.text


def test_evolucao_em_grafico_e_tabela(cliente_http, con, acme, relatorio):
    primeira = analises.salvar(con, acme[0], "arquivo", relatorio)
    relatorio["atuais"].update(mrr=987654.0, clientes=1234)
    relatorio["previsao"]["mrr_em_risco"] = 4321.0
    segunda = analises.salvar(con, acme[0], "api", relatorio)
    sem = gerar_relatorio(gerar_ficticios(100, True), gerar_ficticios(10, False))
    terceira = analises.salvar(con, acme[0], "api", sem)

    r = cliente_http.get("/resultados")
    assert r.status_code == 200
    dados = json.loads(re.search(r'id="dados-evolucao">(.*?)</script>', r.text, re.S).group(1))
    assert [p["valor"] for p in dados["receita"]][1:2] == [987654.0]
    assert [p["valor"] for p in dados["clientes"]] == [300, 1234, 10]
    assert [p["valor"] for p in dados["risco"]][1] == 4321.0 and len(dados["risco"]) == 2
    assert dados["acerto"] == []
    # Três análises no mesmo dia: o eixo leva a hora.
    assert re.fullmatch(r"\d\d/\d\d/\d\d \d\d:\d\d", dados["receita"][0]["rotulo"])
    assert r.text.count('data-grafico="evolucao"') == 3 and r.text.count("Ver tabela") == 3
    assert "R$ 987.654" in r.text and "1.234" in r.text and "sem previsão" in r.text
    assert f'href="/resultados/{primeira}"' in r.text and f'href="/resultados/{segunda}"' in r.text
    assert f'href="/resultados/{terceira}"' not in r.text
    assert "default-src 'self'" in r.headers["content-security-policy"]


def test_limita_as_analises_comparadas(cliente_http, con, acme, relatorio, monkeypatch):
    monkeypatch.setattr("web.rotas.resultados.MAX_COMPARADAS", 2)
    ids = [analises.salvar(con, acme[0], "api", relatorio) for _ in range(3)]
    r = cliente_http.get("/resultados")
    assert "Mostrando as 2 análises mais recentes." in r.text
    assert f"/painel?analise={ids[0]}\"" not in r.text and f"/painel?analise={ids[2]}\"" in r.text


def test_tela_avisa_dos_60_dias(cliente_http, con, acme, relatorio):
    id_ = analises.salvar(con, acme[0], "api", relatorio)
    r = cliente_http.get(f"/resultados/{id_}")
    assert r.status_code == 200
    assert "conferir 60 dias depois da análise" in r.text and "Ainda faltam" in r.text
    assert f'href="/resultados/{id_}/modelo.xlsx"' in r.text and 'name="csrf"' in r.text

    antiga = (datetime.now(timezone.utc) - timedelta(days=90)).strftime("%Y-%m-%d %H:%M:%S")
    con.execute("UPDATE analises SET criada_em = ?", (antiga,))
    r = cliente_http.get(f"/resultados/{id_}")
    assert "conferir 60 dias depois da análise" in r.text and "Ainda faltam" not in r.text
    r = _enviar(cliente_http, id_, acme[1], _csv(_resultados_do(relatorio)))
    assert r.status_code == 303
    texto = cliente_http.get(f"/resultados/{id_}").text
    assert "antes dos 60" not in texto and json.loads(_guardadas(con)[0]["resultado"])["dias"] == 90


def test_modelo_baixado(cliente_http, con, acme, relatorio):
    id_ = analises.salvar(con, acme[0], "api", relatorio)
    r = cliente_http.get(f"/resultados/{id_}/modelo.xlsx")
    assert r.status_code == 200
    assert f"resultados-analise-{id_}.xlsx" in r.headers["content-disposition"]
    linhas = list(load_workbook(io.BytesIO(r.content)).active.iter_rows(min_row=2, values_only=True))
    assert [linha[0] for linha in linhas] == sorted(c["cliente_id"] for c in relatorio["previsao"]["clientes"])


@pytest.mark.parametrize("formato", ["csv", "xlsx"])
def test_conferir_guarda_so_o_resumo(cliente_http, con, acme, relatorio, formato):
    empresa, csrf, usuario_id = acme
    id_ = analises.salvar(con, empresa, "api", relatorio)
    linhas = _resultados_do(relatorio, saem=40)[:-5] + [("DE-FORA", 1)]
    conteudo = _csv(linhas) if formato == "csv" else _xlsx(linhas)
    r = _enviar(cliente_http, id_, csrf, conteudo, f"r.{formato}")
    assert r.status_code == 303 and r.headers["location"] == f"/resultados/{id_}"

    [guardada] = _guardadas(con)
    assert (guardada["analise_id"], guardada["empresa_id"]) == (id_, empresa)
    resumo = json.loads(guardada["resultado"])
    assert (resumo["comparados"], resumo["sem_resultado"], resumo["fora_da_analise"]) == (295, 5, 1)
    assert resumo["cancelamentos"] == resumo["acertos_topo"] == 40 and resumo["dias"] == 0
    assert "DE-FORA" not in guardada["resultado"] and "C0" not in guardada["resultado"]

    texto = cliente_http.get(f"/resultados/{id_}").text
    assert "A previsão foi melhor que o acaso." in texto
    assert "40 deles cancelaram" in texto and "cerca de 5,4" in texto
    assert "Receita perdida que estava apontada" in texto and "Cancelamento por faixa de risco" in texto
    assert "antes dos 60" in texto and "trate como indício" not in texto
    assert "deixadas de fora: 1." in texto

    registro = con.execute("SELECT * FROM auditoria WHERE acao = 'resultado conferido'").fetchone()
    assert (registro["usuario_id"], registro["empresa_id"], registro["detalhe"]) == (
        usuario_id, empresa, f"Análise {id_}")


def test_poucos_cancelamentos(cliente_http, con, acme, relatorio):
    id_ = analises.salvar(con, acme[0], "api", relatorio)
    assert _enviar(cliente_http, id_, acme[1], _csv(_resultados_do(relatorio, saem=3))).status_code == 303
    texto = cliente_http.get(f"/resultados/{id_}").text
    assert "Não dá para concluir" in texto and "melhor que o acaso" not in texto
    lista = cliente_http.get("/resultados").text
    assert "Poucos casos para concluir" in lista and "100,0%" not in lista


def test_reenvio_substitui_e_acerto_aparece_na_evolucao(cliente_http, con, acme, relatorio):
    primeira = analises.salvar(con, acme[0], "api", relatorio)
    analises.salvar(con, acme[0], "api", relatorio)
    _enviar(cliente_http, primeira, acme[1], _csv(_resultados_do(relatorio, saem=3)))
    con.execute("UPDATE verificacoes SET criada_em = '2000-01-01 00:00:00'")
    assert _enviar(cliente_http, primeira, acme[1], _csv(_resultados_do(relatorio, saem=20))).status_code == 303

    [guardada] = _guardadas(con)
    assert json.loads(guardada["resultado"])["cancelamentos"] == 20
    assert not guardada["criada_em"].startswith("2000")

    r = cliente_http.get("/resultados")
    dados = json.loads(re.search(r'id="dados-evolucao">(.*?)</script>', r.text, re.S).group(1))
    [ponto] = dados["acerto"]
    assert ponto["valor"] == 1.0 and ponto["referencia"] == pytest.approx(20 / 300)
    assert "Acerto das previsões conferidas" in r.text and "Conferida antes de 60 dias" in r.text


def test_arquivo_ruim_mostra_erro_e_mantem_o_anterior(cliente_http, con, acme, relatorio):
    id_ = analises.salvar(con, acme[0], "api", relatorio)
    _enviar(cliente_http, id_, acme[1], _csv(_resultados_do(relatorio)))
    antes = _guardadas(con)
    for conteudo, mensagem in [
        (_csv([("X", 1)]), "Nenhum cliente desta análise"),
        (_csv([("C0001", "talvez")]), "só 0, 1"),
        (_csv([('<script>x</script>', 1)], "cliente_id;<b>"), "Faltam as colunas"),
    ]:
        r = _enviar(cliente_http, id_, acme[1], conteudo)
        assert r.status_code == 422 and mensagem in r.text and "<script>x" not in r.text
    r = cliente_http.post(f"/resultados/{id_}", data={"csrf": acme[1]})
    assert r.status_code == 422 and "Selecione o arquivo" in r.text
    assert _guardadas(con) == antes
    assert con.execute("SELECT COUNT(*) FROM auditoria WHERE acao = 'resultado conferido'").fetchone()[0] == 1


def test_analise_sem_previsao(cliente_http, con, acme):
    sem = gerar_relatorio(gerar_ficticios(100, True), gerar_ficticios(10, False))
    id_ = analises.salvar(con, acme[0], "arquivo", sem)
    r = cliente_http.get(f"/resultados/{id_}")
    assert r.status_code == 200 and "Nada para conferir" in r.text and "<form method=\"post\" action=\"/resultados" not in r.text
    assert cliente_http.get(f"/resultados/{id_}/modelo.xlsx").status_code == 404
    r = _enviar(cliente_http, id_, acme[1], _csv([("C0001", 1)]))
    assert r.status_code == 422 and not _guardadas(con)


def test_apagar_a_analise_apaga_a_conferencia(cliente_http, con, acme, relatorio):
    id_ = analises.salvar(con, acme[0], "api", relatorio)
    _enviar(cliente_http, id_, acme[1], _csv(_resultados_do(relatorio)))
    assert _guardadas(con)
    assert cliente_http.post(f"/importar/{id_}/apagar", data={"csrf": acme[1]}).status_code == 303
    assert not _guardadas(con)


# Isolamento e CSRF

def test_analise_de_outra_empresa_da_404(cliente_http, con, acme, beta, relatorio):
    alheia = analises.salvar(con, beta, "api", relatorio)
    for id_ in (alheia, alheia + 100):
        for caminho in (f"/resultados/{id_}", f"/resultados/{id_}/modelo.xlsx"):
            r = cliente_http.get(caminho)
            assert r.status_code == 404 and "C0191" not in r.text, caminho
        assert _enviar(cliente_http, id_, acme[1], _csv(_resultados_do(relatorio))).status_code == 404
    assert not _guardadas(con)
    assert con.execute("SELECT COUNT(*) FROM auditoria WHERE acao = 'resultado conferido'").fetchone()[0] == 0


def test_evolucao_so_da_propria_empresa(cliente_http, con, acme, beta, relatorio):
    alheio = copy.deepcopy(relatorio)
    alheio["atuais"]["mrr"] = 7777777.0
    alheia = analises.salvar(con, beta, "api", alheio)
    analises.salvar(con, beta, "api", alheio)
    con.execute("INSERT INTO verificacoes (analise_id, empresa_id, resultado) VALUES (?, ?, ?)",
                (alheia, beta, json.dumps(resumir(alheio["previsao"]["clientes"],
                                                  dict(_resultados_do(alheio))))))
    r = cliente_http.get("/resultados")
    assert "Ainda não há análises" in r.text and "7.777.777" not in r.text

    analises.salvar(con, acme[0], "api", relatorio)
    analises.salvar(con, acme[0], "api", relatorio)
    r = cliente_http.get("/resultados")
    assert "7.777.777" not in r.text and "7777777" not in r.text
    assert f"analise={alheia}\"" not in r.text and "Acerto das previsões conferidas" not in r.text


def test_post_exige_csrf(cliente_http, con, acme, beta, relatorio, criar_usuario, entrar_como):
    id_ = analises.salvar(con, acme[0], "api", relatorio)
    conteudo = _csv(_resultados_do(relatorio))
    de_outra_sessao = entrar_como(criar_usuario("outro@b.com", "Beta"))
    csrf = entrar_como(acme[2])
    for errado in (None, "", "errado", de_outra_sessao):
        r = _enviar(cliente_http, id_, errado, conteudo)
        assert r.status_code == 403, errado
    assert not _guardadas(con)
    assert _enviar(cliente_http, id_, csrf, conteudo).status_code == 303


def test_telas_sem_estilo_nem_script_inline():
    arquivos = list((PASTA / "templates" / "resultados").glob("*.html"))
    assert len(arquivos) == 2
    for arquivo in arquivos:
        texto = arquivo.read_text(encoding="utf-8")
        assert not re.search(r"\s(style|on[a-z]+)\s*=", texto, re.I), arquivo.name
        assert "|safe" not in texto.replace(" ", ""), arquivo.name
    assert "innerHTML" not in (PASTA / "static" / "resultados.js").read_text(encoding="utf-8")
