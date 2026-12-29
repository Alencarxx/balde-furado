import json
from datetime import datetime
from io import BytesIO
from zipfile import ZipFile

import pytest
from openpyxl import load_workbook
from pydantic import ValidationError

from estanque import planilhas
from estanque.dados import NUMERICAS, ErroNosDados, gerar_ficticios, validar
from estanque.planilhas import gerar_modelo_xlsx, ler_arquivo
from estanque.relatorio import MAX_LINHAS
from web import analises
from web.rotas.api import PedidoAnalise
from web.seguranca import criar_chave_api

API = "/api/v1/analises"


@pytest.fixture
def empresa(criar_usuario, entrar_como, con):
    csrf = entrar_como(criar_usuario("a@a.com", "A"))
    chave = criar_chave_api(con, 1, "Integração")
    return csrf, {"Authorization": f"Bearer {chave}"}


def _registros(tabela):
    return json.loads(tabela.to_json(orient="records"))


def _pedido():
    return {"historico": _registros(gerar_ficticios(2, True)),
            "atuais": _registros(gerar_ficticios(1, False))}


def _csv(tabela):
    return tabela.to_csv(index=False, sep=";", decimal=",").encode("utf-8-sig")


def _xlsx(tabela):
    arquivo = BytesIO()
    tabela.to_excel(arquivo, index=False, engine="openpyxl")
    return arquivo.getvalue()


@pytest.mark.parametrize("historico,nome", [(True, "historico.xlsx"), (False, "atuais.xlsx")])
def test_modelos_publicos_ida_e_volta(cliente_http, historico, nome):
    r = cliente_http.get(f"/modelos/{nome}")
    assert r.status_code == 200 and nome in r.headers["content-disposition"]
    livro = load_workbook(BytesIO(r.content))
    assert livro.sheetnames == ["Dados", "Dicionário"]
    assert livro["Dados"].freeze_panes == "A2"
    assert livro["Dados"]["A1"].font.bold
    colunas = ["cliente_id", *NUMERICAS]
    if historico:
        colunas.extend(["cancelou", "data_foto", "tipo_cancelamento"])
    campos = list(livro["Dicionário"].values)[1:]
    assert [linha[0] for linha in campos] == colunas
    for coluna, descricao, exemplo, obrigatoria in campos:
        assert descricao and exemplo is not None
        assert (obrigatoria == "Não") == (coluna in {"data_foto", "tipo_cancelamento"})
    dados = validar(ler_arquivo(nome, r.content), historico)
    assert list(dados.columns) == colunas and len(dados) == 20


def test_data_nativa_do_excel_e_limites(monkeypatch):
    livro = load_workbook(BytesIO(gerar_modelo_xlsx(True)))
    aba = livro.active
    coluna = [c.value for c in aba[1]].index("data_foto") + 1
    aba.cell(2, coluna).value = datetime(2024, 2, 29, 16, 30)
    arquivo = BytesIO()
    livro.save(arquivo)
    dados = ler_arquivo("dados.XLSX", arquivo.getvalue())
    assert dados.loc[0, "data_foto"] == "29/02/2024"
    validar(dados, True)
    aba.cell(2, 101).value = "fora do limite"
    largo = BytesIO()
    livro.save(largo)
    with pytest.raises(ErroNosDados, match="100 colunas"):
        ler_arquivo("dados.xlsx", largo.getvalue())
    monkeypatch.setattr(planilhas, "MAX_LINHAS", 19)
    with pytest.raises(ErroNosDados, match="19 linhas"):
        ler_arquivo("dados.xlsx", arquivo.getvalue())


def test_limite_zip_antes_de_abrir(monkeypatch):
    arquivo = BytesIO()
    with ZipFile(arquivo, "w") as zip_excel:
        zip_excel.writestr("a", b"12345")
        zip_excel.writestr("b", b"67890")
    monkeypatch.setattr(planilhas, "MAX_DESCOMPACTADO", 9)
    monkeypatch.setattr(planilhas, "load_workbook", lambda *a, **kw: pytest.fail("Abriu o Excel"))
    with pytest.raises(ErroNosDados, match="200 MB"):
        ler_arquivo("grande.xlsx", arquivo.getvalue())


def test_mesmo_relatorio_por_csv_xlsx_e_api(cliente_http, empresa, con, conteudo_banco):
    csrf, chave = empresa
    historico, atuais = gerar_ficticios(500, True), gerar_ficticios(10, False)
    historico.loc[0, "cliente_id"] = "codigo-apenas-no-historico"
    r = cliente_http.post(API, headers=chave, json={
        "historico": _registros(historico), "atuais": _registros(atuais),
    })
    assert r.status_code == 201
    esperado = r.json()["relatorio"]
    assert len(esperado["previsao"]["clientes"]) == 10
    for extensao, converter in [("csv", _csv), ("xlsx", _xlsx)]:
        arquivos = {
            "historico": ("confidencial." + extensao, converter(historico)),
            "atuais": ("atuais." + extensao, converter(atuais)),
        }
        r = cliente_http.post("/importar", data={"csrf": csrf}, files=arquivos)
        assert r.status_code == 303
        registro = analises.obter(con, 1)
        assert r.headers["location"] == f"/painel?analise={registro['id']}"
        assert registro["origem"] == "arquivo" and registro["relatorio"] == esperado
    dump = conteudo_banco()
    assert "codigo-apenas-no-historico" not in dump and "confidencial" not in dump
    auditoria = con.execute("SELECT detalhe FROM auditoria").fetchall()
    assert len(auditoria) == 3
    assert all(atuais.loc[0, "cliente_id"] not in linha["detalhe"] for linha in auditoria)


@pytest.mark.parametrize("nome,conteudo,mensagem", [
    ("dados.xlsx", b"quebrado", "Não consegui abrir"),
    ("dados.xls", b"antigo", "Envie um arquivo CSV"),
    ("dados.csv", b"", "O arquivo está vazio"),
    ("dados.csv", b"cliente_id;mrr\nC1;200", "Faltam as colunas"),
])
def test_arquivo_invalido(cliente_http, empresa, con, nome, conteudo, mensagem):
    arquivos = {"historico": ("h.csv", _csv(gerar_ficticios(1, True))), "atuais": (nome, conteudo)}
    r = cliente_http.post("/importar", data={"csrf": empresa[0]}, files=arquivos)
    assert r.status_code == 422 and "Clientes atuais — " + mensagem in r.text
    assert not analises.listar(con, 1)


def test_importacao_exige_cliente_e_csrf(cliente_http, criar_usuario, entrar_como):
    assert cliente_http.get("/importar").headers["location"] == "/entrar"
    entrar_como(criar_usuario("adm@a.com"))
    assert cliente_http.get("/importar").status_code == 403
    csrf = entrar_como(criar_usuario("c@a.com", "A"))
    r = cliente_http.get("/importar")
    assert r.status_code == 200 and csrf in r.text and "multipart/form-data" in r.text
    arquivos = {"historico": ("h.xlsx", gerar_modelo_xlsx(True)),
                "atuais": ("a.xlsx", gerar_modelo_xlsx(False))}
    assert cliente_http.post("/importar", files=arquivos).status_code == 403
    r = cliente_http.post("/importar", data={"csrf": csrf}, files=arquivos)
    assert r.status_code == 303 and r.headers["location"].startswith("/painel?analise=")


def test_erro_no_historico_nao_interpreta_html(cliente_http, empresa):
    historico = gerar_ficticios(1, True).assign(mrr="<b>inválido</b>")
    arquivos = {"historico": ("h.csv", _csv(historico)), "atuais": ("a.xlsx", gerar_modelo_xlsx(False))}
    r = cliente_http.post("/importar", data={"csrf": empresa[0]}, files=arquivos)
    assert r.status_code == 422 and "Histórico — " in r.text
    assert "&lt;b&gt;inválido&lt;/b&gt;" in r.text and "<b>inválido</b>" not in r.text


def test_api_exige_chave_ativa(cliente_http, con, empresa):
    assert cliente_http.get(API).status_code == 401
    assert cliente_http.post(API, json=_pedido()).status_code == 401
    con.execute("UPDATE chaves_api SET revogada_em = CURRENT_TIMESTAMP")
    assert cliente_http.get(API, headers=empresa[1]).status_code == 401


def test_consulta_e_exclusao_isoladas_por_empresa(cliente_http, empresa, criar_usuario, entrar_como, con):
    _, chave_a = empresa
    pedido = _pedido()
    for linha in pedido["historico"]:
        del linha["data_foto"], linha["tipo_cancelamento"]
    pedido["atuais"][0]["nps"] = None
    r = cliente_http.post(API, headers=chave_a, json=pedido)
    assert r.status_code == 201 and r.json()["relatorio"]["previsao"] is None
    numero = r.json()["id"]
    url = f"{API}/{numero}"
    apagar = f"/importar/{numero}/apagar"
    lista = cliente_http.get(API, headers=chave_a).json()
    assert len(lista) == 1 and lista[0]["id"] == numero and lista[0]["origem"] == "api"
    assert apagar in cliente_http.get("/importar").text
    assert cliente_http.post(apagar).status_code == 403
    csrf_b = entrar_como(criar_usuario("b@b.com", "B"))
    chave_b = {"Authorization": f"Bearer {criar_chave_api(con, 2, 'Integração')}"}
    assert cliente_http.get(API, headers=chave_b).json() == []
    assert cliente_http.get(url, headers=chave_b).status_code == 404
    assert cliente_http.delete(url, headers=chave_b).status_code == 404
    assert apagar not in cliente_http.get("/importar").text
    assert cliente_http.post(apagar, data={"csrf": csrf_b}).status_code == 404
    assert cliente_http.get(url, headers=chave_a).json()["relatorio"] == r.json()["relatorio"]
    exclusao = cliente_http.delete(url, headers=chave_a)
    assert exclusao.status_code == 204 and not exclusao.content
    assert cliente_http.get(url, headers=chave_a).status_code == 404


def test_apagar_pela_pagina(cliente_http, empresa, con):
    numero = analises.salvar(con, 1, "arquivo", {"exemplo": True})
    r = cliente_http.post(f"/importar/{numero}/apagar", data={"csrf": empresa[0]})
    assert r.status_code == 303 and r.headers["location"] == "/importar"
    assert not analises.listar(con, 1)


@pytest.mark.parametrize("valor", [float("nan"), float("inf"), -float("inf"), "NaN", "Infinity"])
def test_api_recusa_nao_finitos(cliente_http, empresa, valor):
    pedido = _pedido()
    pedido["atuais"][0]["nps"] = valor
    r = cliente_http.post(API, content=json.dumps(pedido),
                          headers={**empresa[1], "Content-Type": "application/json"})
    assert r.status_code == 422 and "nps" in r.json()["detail"]


def test_api_validacao_e_limites(cliente_http, empresa):
    pedido = _pedido()
    for dados in [{**pedido, "extra": 1}, {**pedido, "atuais": [{**pedido["atuais"][0], "extra": 1}]}]:
        r = cliente_http.post(API, json=dados, headers=empresa[1])
        assert r.status_code == 422 and "extra" in r.json()["detail"]
    pedido["historico"][0]["cancelou"] = 5
    r = cliente_http.post(API, json=pedido, headers=empresa[1])
    assert r.status_code == 422 and "cancelou" in r.json()["detail"]
    esquema = cliente_http.get("/api/openapi.json").json()["components"]["schemas"]
    for campo in ("historico", "atuais"):
        assert esquema["PedidoAnalise"]["properties"][campo]["maxItems"] == MAX_LINHAS


@pytest.mark.parametrize("campo", ["historico", "atuais"])
def test_api_rejeita_lista_acima_do_limite(campo):
    pedido = PedidoAnalise.model_validate(_pedido())
    dados = {"historico": pedido.historico, "atuais": pedido.atuais}
    dados[campo] = [dados[campo][0]] * (MAX_LINHAS + 1)
    with pytest.raises(ValidationError) as erro:
        PedidoAnalise.model_validate(dados)
    assert erro.value.errors()[0]["type"] == "too_long"


def test_recusa_codigo_longo_no_arquivo():
    from estanque.dados import ErroNosDados, gerar_ficticios
    from estanque.planilhas import ler_arquivo
    conteudo = gerar_ficticios(1, False).assign(cliente_id="x" * 65).to_csv(index=False).encode()
    with pytest.raises(ErroNosDados, match="até 64"):
        ler_arquivo("a.csv", conteudo)
