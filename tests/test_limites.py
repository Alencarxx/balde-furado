"""A Vercel limita cada resposta a 4,5 MB (4.500.000 bytes, por segurança)."""
import copy
import csv
import io

import pytest
from fastapi.responses import StreamingResponse

from estanque.relatorio import relatorio_demonstracao
from web import analises
from web.embutido import pagina_unica
from web.formatos import MAX_CODIGO_NA_TELA, TETO_NA_TELA, csv_clientes, csv_em_partes

LIMITE = 4_500_000
MUITOS = 10_000  # MAX_LINHAS na Vercel


@pytest.fixture(scope="module")
def demonstracao():
    return relatorio_demonstracao()


def _com_clientes(demonstracao, quantos, codigo=lambda i: f"C{i:05d}"):
    """Relatório com `quantos` clientes, em ordem decrescente de receita em risco."""
    relatorio = copy.deepcopy(demonstracao)
    base = relatorio["previsao"]["clientes"][0]
    relatorio["previsao"]["clientes"] = [
        {**base, "cliente_id": codigo(i), "mrr_em_risco": float(quantos - i)} for i in range(quantos)
    ]
    return relatorio


@pytest.fixture
def salvar(criar_usuario, entrar_como, con):
    """Entra como cliente; devolve uma função que grava o relatório na empresa."""
    entrar_como(criar_usuario("c@a.com", "Acme"))
    empresa = con.execute("SELECT id FROM empresas WHERE nome = 'Acme'").fetchone()[0]

    def gravar(relatorio):
        return empresa, analises.salvar(con, empresa, "api", relatorio)
    return gravar


def _codigos(resposta):
    texto = resposta.content.decode("utf-8-sig")
    return [linha[0] for linha in csv.reader(io.StringIO(texto, newline=""), delimiter=";")][1:]


@pytest.mark.parametrize("codigo", [
    lambda i: f"C{i:05d}",
    lambda i: f"{i:05d}".ljust(242, "a") + "@empresa.com",  # o maior e-mail possível
    lambda i: f"{i:05d}".ljust(254, '"'),  # cada aspa vira 5 bytes no HTML
], ids=["curto", "email-254", "escapado"])
def test_respostas_cabem_no_limite(cliente_http, con, salvar, demonstracao, codigo):
    empresa, id_ = salvar(_com_clientes(demonstracao, MUITOS, codigo))

    lista = cliente_http.get("/clientes")
    assert lista.status_code == 200 and len(lista.content) < LIMITE / 2
    assert lista.text.count("data-cliente=") == TETO_NA_TELA
    assert "Mostrando 1.000 de 10.000 clientes" in lista.text
    assert "baixe o CSV para ver todos" in lista.text
    assert "valem só para os clientes desta tela" in lista.text
    assert "data-cortada" in lista.text

    assert len(cliente_http.get("/painel").content) < 100_000

    baixado = cliente_http.get("/clientes.csv")
    assert baixado.status_code == 200 and "content-length" not in baixado.headers
    # Aspas dobram no CSV: 254 aspas por código passam do limite e só o streaming resolve.
    if codigo(0) != "00000".ljust(254, '"'):
        assert len(baixado.content) < LIMITE
    codigos = _codigos(baixado)
    assert codigos == [codigo(i) for i in range(MUITOS)]  # todos, com o código inteiro

    # O que está guardado não é cortado.
    guardados = analises.obter(con, empresa, id_)["relatorio"]["previsao"]["clientes"]
    assert len(guardados) == MUITOS and guardados[-1]["cliente_id"] == codigo(MUITOS - 1)


def test_tela_mostra_os_de_maior_receita_em_risco(cliente_http, salvar, demonstracao):
    salvar(_com_clientes(demonstracao, TETO_NA_TELA + 1))
    texto = cliente_http.get("/clientes").text
    assert "<td>C00000</td>" in texto and f"<td>C{TETO_NA_TELA - 1:05d}</td>" in texto
    assert f"C{TETO_NA_TELA:05d}" not in texto
    assert "Mostrando 1.000 de 1.001 clientes" in texto


def test_no_teto_nao_ha_aviso_de_corte(cliente_http, salvar, demonstracao):
    salvar(_com_clientes(demonstracao, TETO_NA_TELA))
    texto = cliente_http.get("/clientes").text
    assert "Mostrando" not in texto and "nesta tela" not in texto and "data-cortada" not in texto


def test_codigo_enorme_e_cortado_so_na_tela(cliente_http, salvar, demonstracao):
    enorme = "x" * 30_000
    salvar(_com_clientes(demonstracao, 3, lambda i: f"{i}{enorme}"))
    for caminho in ("/clientes", "/painel"):
        texto = cliente_http.get(caminho).text
        assert "x" * MAX_CODIGO_NA_TELA not in texto and "0" + "x" * (MAX_CODIGO_NA_TELA - 2) + "…" in texto
    assert _codigos(cliente_http.get("/clientes.csv"))[0] == "0" + enorme


def test_csv_sai_em_streaming(cliente_http, salvar, demonstracao):
    from web.rotas.painel import clientes_csv

    relatorio = _com_clientes(demonstracao, 1_200)
    salvar(relatorio)
    r = cliente_http.get("/clientes.csv")
    assert "content-length" not in r.headers
    assert r.content.count(b"\xef\xbb\xbf") == 1 and r.content.startswith(b"\xef\xbb\xbf")

    clientes = relatorio["previsao"]["clientes"]
    partes = list(csv_em_partes(clientes))
    assert len(partes) == 3 and b"".join(partes) == csv_clientes(clientes) == r.content
    assert len(list(csv_em_partes(clientes[:1_000]))) == 2  # sem pedaço vazio no fim

    class Banco:
        def execute(self, *_):
            return self

        def fetchall(self):
            return []

        def fetchone(self):
            return {"id": 1, "origem": "api", "criada_em": "2026-01-01 00:00:00",
                    "relatorio": __import__("json").dumps(relatorio)}

    assert isinstance(clientes_csv(None, {"empresa_id": 1}, Banco()), StreamingResponse)


def test_demonstracao_do_streamlit(demonstracao):
    grande = pagina_unica("painel/clientes.html", _com_clientes(demonstracao, 1_500), "Teste")
    assert grande.count("data-cliente=") == TETO_NA_TELA
    assert "Mostrando 1.000 de 1.500 clientes" in grande and "na barra lateral" in grande
    assert "baixe o CSV" not in grande

    for arquivo in ("painel/painel.html", "painel/clientes.html"):
        html = pagina_unica(arquivo, demonstracao, "Teste")
        assert "C0191" in html and "Mostrando" not in html
        assert 'src="/static/' not in html and 'href="/static/' not in html
