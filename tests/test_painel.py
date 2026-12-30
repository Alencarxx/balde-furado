import copy
import csv
import io
import json
import re

import pytest

from estanque.dados import gerar_ficticios
from estanque.relatorio import gerar_relatorio, relatorio_demonstracao
from web import analises
from web.paginas import PASTA

FAIXA = "Dados fictícios: servem para mostrar o sistema, não como resultado."


@pytest.fixture(scope="module")
def demonstracao():
    return relatorio_demonstracao()


@pytest.fixture
def relatorio(demonstracao):
    return copy.deepcopy(demonstracao)


@pytest.fixture
def logado(criar_usuario, entrar_como, con):
    """Entra como cliente e devolve o id da empresa."""
    usuario_id = criar_usuario("c@a.com", "Acme")
    entrar_como(usuario_id)
    return con.execute("SELECT empresa_id FROM usuarios WHERE id = ?", (usuario_id,)).fetchone()[0]


def _dados_dos_graficos(html):
    achado = re.search(r'<script type="application/json" id="dados-graficos">(.*?)</script>', html, re.S)
    return json.loads(achado.group(1))


def test_sem_sessao_vai_para_entrar(cliente_http):
    for caminho in ("/painel", "/clientes", "/clientes.csv"):
        r = cliente_http.get(caminho)
        assert r.status_code == 303 and r.headers["location"] == "/entrar"


def test_painel_vazio(cliente_http, logado):
    r = cliente_http.get("/painel")
    assert r.status_code == 200
    assert "Comece por aqui" in r.text and 'href="/importar#modelos"' in r.text
    assert "dados-graficos" not in r.text
    assert "Ainda não há análises" in cliente_http.get("/clientes").text
    assert cliente_http.get("/clientes.csv").status_code == 404


def test_painel_com_analise(cliente_http, con, logado, relatorio):
    id_ = analises.salvar(con, logado, "api", relatorio)
    r = cliente_http.get("/painel")
    assert r.status_code == 200
    ordem = ["Receita mensal", "Receita em risco", "Clientes atuais", "Taxa histórica de cancelamento",
             "Receita em risco por furo", "Cancelamento por tempo de casa",
             "Dez clientes com maior receita em risco", "Confiança na previsão"]
    posicoes = [r.text.index(titulo) for titulo in ordem]
    assert posicoes == sorted(posicoes)
    assert "O furo é o sinal mais associado ao risco, não a prova da causa." in r.text
    assert "Em meses posteriores" in r.text
    assert f'href="/clientes?analise={id_}"' in r.text
    assert 'href="/painel" aria-current="page"' in r.text
    assert FAIXA not in r.text

    graficos = _dados_dos_graficos(r.text)
    valores = [f["valor"] for f in graficos["furos"]]
    assert valores == sorted(valores, reverse=True)
    assert len(graficos["tempo"]) == 5
    tabela_top = r.text[r.text.index("Dez clientes"):r.text.index("Confiança na previsão")]
    assert tabela_top.count('class="etiqueta"') == 10


def test_validacao_cruzada_e_regra_sem_ninguem(cliente_http, con, logado, relatorio):
    relatorio["previsao"]["qualidade"].update(metodo="cruzada", regra_apontados=0)
    analises.salvar(con, logado, "arquivo", relatorio)
    texto = cliente_http.get("/painel").text
    assert "Por validação cruzada" in texto and "não há comparação" in texto


def test_sem_previsao_mostra_o_aviso(cliente_http, con, logado):
    sem_previsao = gerar_relatorio(gerar_ficticios(100, True), gerar_ficticios(10, False))
    assert sem_previsao["previsao"] is None and sem_previsao["aviso"]
    analises.salvar(con, logado, "arquivo", sem_previsao)

    painel = cliente_http.get("/painel")
    assert painel.status_code == 200 and sem_previsao["aviso"] in painel.text
    assert "Cancelamento por tempo de casa" in painel.text
    assert "Confiança na previsão" not in painel.text
    assert _dados_dos_graficos(painel.text)["furos"] == []

    lista = cliente_http.get("/clientes")
    assert lista.status_code == 200 and "Sem previsão por cliente" in lista.text
    assert "Baixar CSV" not in lista.text
    assert cliente_http.get("/clientes.csv").status_code == 404


def test_aviso_com_previsao(cliente_http, con, logado, relatorio):
    relatorio["aviso"] = "O modelo não superou a regra simples. Prefira a regra por enquanto."
    analises.salvar(con, logado, "api", relatorio)
    for caminho in ("/painel", "/clientes"):
        assert relatorio["aviso"] in cliente_http.get(caminho).text


def test_escolhe_uma_analise_anterior(cliente_http, con, logado, relatorio):
    primeira = analises.salvar(con, logado, "arquivo", relatorio)
    relatorio["aviso"] = "Só na segunda."
    segunda = analises.salvar(con, logado, "api", relatorio)

    recente = cliente_http.get("/painel").text
    assert "Só na segunda." in recente and f'<option value="{segunda}" selected>' in recente
    antiga = cliente_http.get(f"/painel?analise={primeira}").text
    assert "Só na segunda." not in antiga and f'<option value="{primeira}" selected>' in antiga


def test_analise_de_outra_empresa_da_404(cliente_http, con, logado, relatorio, criar_usuario):
    criar_usuario("b@b.com", "Beta")
    outra = con.execute("SELECT id FROM empresas WHERE nome = 'Beta'").fetchone()[0]
    alheia = analises.salvar(con, outra, "api", relatorio)
    for caminho in ("/painel", "/clientes", "/clientes.csv"):
        r = cliente_http.get(f"{caminho}?analise={alheia}")
        assert r.status_code == 404, caminho
        assert "C0191" not in r.text


def test_admin_recebe_403(cliente_http, criar_usuario, entrar_como):
    entrar_como(criar_usuario("adm@a.com"))
    for caminho in ("/painel", "/clientes", "/clientes.csv"):
        assert cliente_http.get(caminho).status_code == 403, caminho


def test_demonstracao_sem_login(cliente_http):
    r = cliente_http.get("/demonstracao")
    assert r.status_code == 200 and FAIXA in r.text
    assert "Receita em risco por furo" in r.text
    assert 'href="/clientes' not in r.text and 'class="menu"' not in r.text


def test_lista_de_clientes(cliente_http, con, logado, relatorio):
    id_ = analises.salvar(con, logado, "api", relatorio)
    r = cliente_http.get("/clientes")
    assert r.status_code == 200
    assert r.text.count("data-cliente=") == 300
    assert f'href="/clientes.csv?analise={id_}"' in r.text
    assert 'href="/clientes" aria-current="page"' in r.text


def test_csv_com_bom_e_sem_formula(cliente_http, con, logado, relatorio):
    perigosos = ['=HYPERLINK("http://x";"y")', "+55", "-2", "@soma"]
    clientes = relatorio["previsao"]["clientes"]
    for cliente, nome in zip(clientes, perigosos):
        cliente["cliente_id"] = nome
    clientes[0].update(risco=0.5, mrr=1234.5, mrr_em_risco=617.25)
    analises.salvar(con, logado, "api", relatorio)

    r = cliente_http.get("/clientes.csv")
    assert r.status_code == 200 and r.content.startswith(b"\xef\xbb\xbf")
    assert r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    linhas = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"), newline=""), delimiter=";"))
    assert linhas[0][:2] == ["Cliente", "Risco (%)"] and len(linhas) == 301
    assert [linha[0] for linha in linhas[1:5]] == ["'" + nome for nome in perigosos]
    assert linhas[1][1:4] == ["50,0", "1234,50", "617,25"]


def test_nome_de_cliente_e_escapado(cliente_http, con, logado, relatorio):
    nome = '<script>alert("x")</script>'
    relatorio["previsao"]["clientes"][0]["cliente_id"] = nome
    analises.salvar(con, logado, "api", relatorio)
    for caminho in ("/painel", "/clientes"):
        texto = cliente_http.get(caminho).text
        assert nome not in texto and "<script>alert" not in texto
        assert "&lt;script&gt;alert" in texto


def test_templates_sem_estilo_nem_script_inline():
    modelos = PASTA / "templates"
    arquivos = [modelos / "base.html", modelos / "erro.html", *(modelos / "painel").glob("*.html")]
    assert len(arquivos) == 5
    for arquivo in arquivos:
        texto = arquivo.read_text(encoding="utf-8")
        assert not re.search(r"\s(style|on[a-z]+)\s*=", texto, re.I), arquivo.name
        assert "|safe" not in texto.replace(" ", ""), arquivo.name
    for script in (PASTA / "static").glob("*.js"):
        assert "innerHTML" not in script.read_text(encoding="utf-8"), script.name
