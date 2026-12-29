"""Demonstração em Streamlit, com as mesmas telas do sistema web."""
import streamlit as st

from estanque.dados import ErroNosDados, gerar_ficticios, ler_csv
from estanque.relatorio import gerar_relatorio, relatorio_demonstracao
from web.embutido import pagina_unica
from web.formatos import csv_clientes

PAGINAS = {"Painel": "painel/painel.html", "Clientes em risco": "painel/clientes.html"}


def modelo(historico: bool) -> bytes:
    return gerar_ficticios(5, historico).to_csv(index=False, sep=";", decimal=",").encode("utf-8-sig")


demonstracao = st.cache_data(relatorio_demonstracao)

st.set_page_config(page_title="Estanque", layout="wide")

# Sem login, dados reais só podem entrar quando o app atende apenas este computador.
LOCAL = st.get_option("server.address") == "localhost"

with st.sidebar:
    st.title("Estanque")
    st.caption("IA que prevê perdas de clientes com base em dados. "
               "Risco de cancelamento em 60 dias, para SaaS por assinatura.")
    opcoes = ["Demonstração (fictícios)"] + (["Meus arquivos"] if LOCAL else [])
    origem = st.radio("Dados", opcoes)
    arq_historico = arq_atuais = None
    if origem == "Meus arquivos":
        arq_historico = st.file_uploader("1. Histórico, com a coluna cancelou", type="csv")
        arq_atuais = st.file_uploader("2. Clientes atuais", type="csv")
        st.caption("Os arquivos são processados neste computador e não são salvos pelo app.")
    tela = st.radio("Tela", list(PAGINAS))

if origem == "Meus arquivos":
    if not (arq_historico and arq_atuais):
        st.info("Envie os dois arquivos na barra lateral para começar.")
        st.stop()
    try:
        relatorio = gerar_relatorio(ler_csv(arq_historico.getvalue()), ler_csv(arq_atuais.getvalue()))
    except ErroNosDados as erro:
        st.error(str(erro))
        st.stop()
    descricao = "Análise dos seus arquivos"
else:
    st.warning("Dados fictícios: servem para mostrar o sistema, não como resultado.")
    relatorio = demonstracao()
    descricao = "Empresa fictícia, com 2.000 clientes no histórico"

with st.sidebar:
    if relatorio["previsao"]:
        st.download_button("Baixar clientes em risco", csv_clientes(relatorio["previsao"]["clientes"]),
                           "clientes-em-risco.csv")
    st.download_button("Modelo de planilha: histórico", modelo(True), "modelo_historico.csv")
    st.download_button("Modelo de planilha: atuais", modelo(False), "modelo_atuais.csv")

st.iframe(pagina_unica(PAGINAS[tela], relatorio, descricao), alt=f"{tela} do Estanque")
