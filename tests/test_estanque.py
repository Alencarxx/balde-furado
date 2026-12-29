import subprocess
import sys

import numpy as np
import pandas as pd
import pytest
from streamlit import config
from streamlit.testing.v1 import AppTest

from estanque.dados import ErroNosDados, gerar_ficticios, ler_csv, validar
from estanque.modelo import analisar, diagnostico, resumo_por_furo, treinar
from estanque.relatorio import gerar_relatorio
from web.embutido import pagina_unica


@pytest.fixture(scope="module")
def resultado():
    return treinar(validar(gerar_ficticios(2000, True), True))


def test_modelo_supera_o_acaso(resultado):
    assert resultado.auc > 0.65
    assert resultado.acerto_top10 > 1.5 * resultado.taxa_base


def test_analise_tem_todos_os_clientes(resultado):
    atuais = validar(gerar_ficticios(300, False, semente=7), False)
    analise = analisar(resultado, atuais)
    assert set(analise["cliente_id"]) == set(atuais["cliente_id"])
    assert analise["risco"].between(0, 1).all()
    assert analise["acao_sugerida"].notna().all()
    assert np.isclose(resumo_por_furo(analise)["mrr_em_risco"].sum(), analise["mrr_em_risco"].sum())


@pytest.mark.parametrize("campo, valor, furo", [
    ("faturas_atrasadas_90d", 3, "Pagamento"),
    ("onboarding_concluido", 0, "Implantação"),
])
def test_furo_reflete_o_problema(resultado, campo, valor, furo):
    atuais = validar(gerar_ficticios(1, False), False).assign(
        usuarios_contratados=10, usuarios_ativos_30d=9, logins_30d=100, logins_30d_anteriores=100,
        funcionalidades_usadas=6, onboarding_concluido=1, chamados_90d=1, chamados_abertos=0,
        faturas_atrasadas_90d=0, nps=9,
    )
    antes = analisar(resultado, atuais)
    depois = analisar(resultado, atuais.assign(**{campo: valor}))
    assert depois["furo_principal"].iloc[0] == furo
    assert depois["risco"].iloc[0] > antes["risco"].iloc[0]


def test_csv_brasileiro_e_ida_e_volta():
    original = gerar_ficticios(20, True)
    original.loc[0, "mrr"] = 1234.56
    conteudo = original.to_csv(index=False, sep=";", decimal=",").replace("1234,56", "1.234,56")
    lido = validar(ler_csv(conteudo.encode("utf-8-sig")), True)
    assert np.allclose(lido["mrr"], original["mrr"])
    assert lido["nps"].isna().equals(original["nps"].isna())


@pytest.mark.parametrize("estraga, mensagem", [
    (lambda d: d.drop(columns="mrr"), "Faltam"),
    (lambda d: d.assign(mrr="abc"), "não numérico"),
    (lambda d: d.assign(cliente_id="X"), "repetido"),
    (lambda d: d.assign(cancelou=2), "0 ou 1"),
    (lambda d: d.assign(nps=50), "0 a 10"),
])
def test_erros_claros(estraga, mensagem):
    with pytest.raises(ErroNosDados, match=mensagem):
        validar(estraga(gerar_ficticios(10, True)), True)


def test_recusa_historico_pequeno():
    with pytest.raises(ErroNosDados, match="pelo menos"):
        treinar(validar(gerar_ficticios(40, True), True))


def test_testa_em_meses_posteriores_quando_ha_datas(resultado):
    assert resultado.metodo == "tempo"
    assert resultado.avaliados < resultado.clientes
    sem_data = validar(gerar_ficticios(2000, True).drop(columns="data_foto"), True)
    assert treinar(sem_data).metodo == "cruzada"


def test_recusa_foto_recente():
    df = gerar_ficticios(10, True)
    df.loc[0, "data_foto"] = pd.Timestamp.now().strftime("%d/%m/%Y")
    with pytest.raises(ErroNosDados, match="menos de 60 dias"):
        validar(df, True)


def test_diagnostico_fecha_com_o_total():
    historico = validar(gerar_ficticios(200, True), True)
    tabela = diagnostico(historico)
    assert tabela["clientes"].sum() == 200
    assert tabela["cancelaram"].sum() == historico["cancelou"].sum()


@pytest.mark.parametrize("endereco, aceita_arquivos", [
    ("localhost", True), (None, False), ("0.0.0.0", False),
])
def test_so_aceita_arquivos_no_proprio_computador(endereco, aceita_arquivos):
    anterior = config.get_option("server.address")
    config.set_option("server.address", endereco)
    try:
        app = AppTest.from_file("../app.py", default_timeout=60).run()
        assert not app.exception
        assert ("Meus arquivos" in app.sidebar.radio[0].options) == aceita_arquivos
    finally:
        config.set_option("server.address", anterior)


@pytest.mark.parametrize("arquivo", ["painel/painel.html", "painel/clientes.html"])
def test_pagina_unica_nao_depende_do_servidor(arquivo):
    relatorio = gerar_relatorio(gerar_ficticios(2000, True), gerar_ficticios(20, False).assign(
        cliente_id=[f"</script><script>alert({i})" for i in range(20)]))
    html = pagina_unica(arquivo, relatorio, "Teste")
    assert "/static/" not in html and 'href="/' not in html
    assert "<script>alert(" not in html and "&lt;/script&gt;" in html


def test_demonstracao_nao_precisa_do_fastapi():
    codigo = "import sys; sys.modules['fastapi'] = None; import web.embutido, estanque.relatorio"
    subprocess.run([sys.executable, "-c", codigo], check=True)
