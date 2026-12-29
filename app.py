"""Demonstração em Streamlit, com as mesmas telas do sistema web."""
import re
from pathlib import Path

import streamlit as st

from estanque.checagem import TITULOS, checar
from estanque.dados import ErroNosDados, gerar_ficticios
from estanque.relatorio import gerar_relatorio, relatorio_demonstracao
from web.embutido import pagina_unica
from web.formatos import csv_clientes

PAGINAS = {"Painel": "painel/painel.html", "Clientes em risco": "painel/clientes.html"}


MARCA = Path(__file__).parent / "web" / "static"


def texto(valor: str) -> str:
    """Nomes de colunas vêm do arquivo: não podem virar formatação nem link."""
    return re.sub(r"([\\`*_\[\]()#+!|<>~$:.-])", r"\\\1", " ".join(valor.split()))


def conferir(envios: dict):
    """As mesmas regras do sistema web. Mostra os problemas e devolve as duas tabelas, ou para."""
    checagem = checar(envios)
    for erro, titulo, mostrar in ((True, "Impede a análise", st.error), (False, "Atenção", st.warning)):
        linhas = [f"- {TITULOS[p.arquivo]}"
                  + (f", linha {p.linha}" if p.linha else "")
                  + (f", coluna {texto(p.coluna)}" if p.coluna else "")
                  # Aqui não há escolha de colunas: a saída é renomear na planilha.
                  + f": {p.erro}. "
                  + texto(p.correcao.replace("confirme na correspondência de colunas",
                                             "renomeie-a na planilha"))
                  for p in checagem.problemas if (p.gravidade == "erro") == erro]
        if linhas:
            resto = f"\n- e mais {len(linhas) - 15}" if len(linhas) > 15 else ""
            mostrar(f"**{titulo} ({len(linhas)})**\n\n" + "\n".join(linhas[:15]) + resto)
    if checagem.erros:
        st.stop()
    return [checagem.arquivos[c].verificacao.dados.reset_index(drop=True) for c in TITULOS]


def modelo(historico: bool) -> bytes:
    return gerar_ficticios(5, historico).to_csv(index=False, sep=";", decimal=",").encode("utf-8-sig")


demonstracao = st.cache_data(relatorio_demonstracao)

st.set_page_config(page_title="Estanque", layout="wide", page_icon=str(MARCA / "icone.svg"))
st.logo(str(MARCA / "marca.svg"), size="large", icon_image=str(MARCA / "icone.svg"))

# Sem login, dados reais só podem entrar quando o app atende apenas este computador.
LOCAL = st.get_option("server.address") == "localhost"

with st.sidebar:
    st.caption("IA que prevê perdas de clientes com base em dados. "
               "Risco de cancelamento em 60 dias, para SaaS por assinatura.")
    opcoes = ["Demonstração (fictícios)"] + (["Meus arquivos"] if LOCAL else [])
    origem = st.radio("Dados", opcoes)
    arq_historico = arq_atuais = None
    if origem == "Meus arquivos":
        arq_historico = st.file_uploader("1. Histórico, com a coluna cancelou", type=["csv", "xlsx"])
        arq_atuais = st.file_uploader("2. Clientes atuais", type=["csv", "xlsx"])
        st.caption("Os arquivos são processados neste computador e não são salvos pelo app.")
    tela = st.radio("Tela", list(PAGINAS))

if origem == "Meus arquivos":
    if not (arq_historico and arq_atuais):
        st.info("Envie os dois arquivos na barra lateral para começar.")
        st.stop()
    tabelas = conferir({"historico": (arq_historico.name, arq_historico.getvalue()),
                        "atuais": (arq_atuais.name, arq_atuais.getvalue())})
    try:
        relatorio = gerar_relatorio(*tabelas)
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
