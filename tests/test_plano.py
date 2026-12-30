import csv
import io

import pytest

from estanque.relatorio import relatorio_demonstracao
from web import analises


@pytest.fixture
def plano(con, criar_usuario, entrar_como):
    usuario = criar_usuario("a@teste.com", "Acme")
    outro = criar_usuario("b@teste.com", "Beta")
    empresa, beta = [r[0] for r in con.execute("SELECT id FROM empresas ORDER BY id").fetchall()]
    dados = relatorio_demonstracao()
    alvo = dados["previsao"]["clientes"][0]
    alvo.update(cliente_id="Alvo", furo_principal="Suporte", chamados_abertos=3)
    del alvo["fatos"]  # como nas análises antigas
    primeira = analises.salvar(con, empresa, "api", dados)
    segunda = analises.salvar(con, empresa, "arquivo", dados)
    alheia = analises.salvar(con, beta, "api", dados)
    return primeira, segunda, alheia, entrar_como(usuario), outro, beta


def test_isolamento_e_csrf(cliente_http, con, plano, entrar_como):
    primeira, segunda, alheia, csrf, outro, beta = plano
    url = "/clientes/situacao?analise="
    form = dict(linha=0, situacao="contatado", empresa_id=beta)
    for tentativa in (form, dict(form, csrf="errado")):
        assert cliente_http.post(url + str(primeira), data=tentativa).status_code == 403
    form.update(csrf=csrf)
    assert cliente_http.post(url + str(alheia), data=form).status_code == 404
    assert cliente_http.get(f"/relatorio?analise={alheia}").status_code == 404
    assert cliente_http.post(url + str(primeira), data=dict(form, linha=500)).status_code == 404
    assert cliente_http.post(url + str(primeira), data=dict(form, situacao="x")).status_code == 400
    assert con.execute("SELECT count(*) FROM acompanhamento").fetchone()[0] == 0
    assert cliente_http.post(url + str(primeira), data=form).status_code == 303
    assert "1 contatado ·" in cliente_http.get(f"/relatorio?analise={segunda}").text
    entrar_como(outro)
    assert "0 contatados" in cliente_http.get("/relatorio").text
    assert 'value="contatado" selected' not in cliente_http.get("/clientes").text


def test_plano_csv_e_diretoria(cliente_http, con, plano):
    primeira, segunda, _, csrf, _, _ = plano
    assert f'href="/relatorio?analise={segunda}"' in cliente_http.get("/painel").text
    for situacao in ("contatado", "resolvido", "nenhuma"):
        resposta = cliente_http.post(f"/clientes/situacao?analise={primeira}",
                                     data=dict(csrf=csrf, linha=0, situacao=situacao))
        assert resposta.status_code == 303
        html = cliente_http.get("/clientes").text
        assert "Chamados em aberto deste cliente: 3." in html
        assert f'value="{situacao}" selected' in html
        arquivo = cliente_http.get("/clientes.csv").content.decode("utf-8-sig")
        linhas = list(csv.reader(io.StringIO(arquivo), delimiter=";"))
        assert linhas[0][-2:] == ["Ação sugerida", "Situação"]
        assert linhas[1][0] == "Alvo" and linhas[1][-1] == situacao
        relatorio = cliente_http.get("/relatorio").text
        assert "Imprimir / salvar em PDF" in relatorio
        assert relatorio.split("Dez clientes")[1].count("<tr>") == 11
        assert f"<td>{situacao.capitalize()}</td>" in relatorio
    assert con.execute("SELECT count(*) FROM acompanhamento").fetchone()[0] == 0
    assert con.execute("SELECT count(*) FROM auditoria WHERE acao = 'acompanhamento'").fetchone()[0] == 3
