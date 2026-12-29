import streamlit as st

from balde.dados import ErroNosDados, gerar_ficticios, ler_csv, validar
from balde.modelo import analisar, resumo_por_furo, treinar


def reais(valor: float) -> str:
    return "R$ " + f"{valor:,.0f}".replace(",", ".")


def csv(df) -> bytes:
    return df.to_csv(index=False, sep=";", decimal=",").encode("utf-8-sig")


st.set_page_config(page_title="Balde Furado", layout="wide")
st.title("Onde o seu balde está furando?")
st.caption("Risco de cancelamento nos próximos 60 dias, para SaaS por assinatura.")

with st.sidebar:
    origem = st.radio("Dados", ["Demonstração (fictícios)", "Meus arquivos"])
    arq_historico = arq_atuais = None
    if origem == "Meus arquivos":
        arq_historico = st.file_uploader("1. Histórico, com a coluna cancelou", type="csv")
        arq_atuais = st.file_uploader("2. Clientes atuais", type="csv")
        st.caption("Os arquivos são processados neste computador e não são salvos pelo app.")
    st.download_button("Modelo: histórico", csv(gerar_ficticios(5, True)), "modelo_historico.csv")
    st.download_button("Modelo: atuais", csv(gerar_ficticios(5, False)), "modelo_atuais.csv")

try:
    if origem == "Meus arquivos":
        if not (arq_historico and arq_atuais):
            st.info("Envie os dois arquivos na barra lateral para começar.")
            st.stop()
        historico = validar(ler_csv(arq_historico.getvalue()), historico=True)
        atuais = validar(ler_csv(arq_atuais.getvalue()), historico=False)
    else:
        st.warning("Dados fictícios: servem para ver o sistema funcionando, não como resultado.")
        historico = validar(gerar_ficticios(2000, True), historico=True)
        atuais = validar(gerar_ficticios(300, False, semente=7), historico=False)
    resultado = treinar(historico)
    analise = analisar(resultado, atuais)
except ErroNosDados as erro:
    st.error(str(erro))
    st.stop()

if resultado.auc < 0.65:
    st.warning("O modelo separa mal quem sai de quem fica. Não use a lista para decidir ainda.")

a, b, c = st.columns(3)
a.metric("Clientes atuais", len(analise))
b.metric("Receita mensal (MRR)", reais(analise["mrr"].sum()))
c.metric("MRR em risco", reais(analise["mrr_em_risco"].sum()),
         help="Soma de risco × mensalidade de cada cliente.")

aba_furos, aba_clientes, aba_modelo = st.tabs(["Furos", "Clientes em risco", "Confiança no modelo"])

with aba_furos:
    st.dataframe(
        resumo_por_furo(analise), hide_index=True, width="stretch",
        column_config={
            "furo_principal": "Furo principal", "clientes": "Clientes",
            "mrr_em_risco": st.column_config.NumberColumn("MRR em risco", format="R$ %.0f"),
        },
    )
    st.caption("O furo é o sinal mais associado ao risco, não a prova da causa. "
               "Confirme conversando com os clientes.")

with aba_clientes:
    tabela = analise.assign(risco=analise["risco"] * 100)
    st.dataframe(
        tabela, hide_index=True, width="stretch",
        column_config={
            "cliente_id": "Cliente",
            "risco": st.column_config.NumberColumn("Risco", format="%.0f%%"),
            "mrr": st.column_config.NumberColumn("MRR", format="R$ %.0f"),
            "furo_principal": "Furo principal",
            "mrr_em_risco": st.column_config.NumberColumn("MRR em risco", format="R$ %.0f"),
            "acao_sugerida": "Ação sugerida",
        },
    )
    st.download_button("Baixar lista", csv(analise), "clientes_em_risco.csv")

with aba_modelo:
    st.write(f"Treinado com **{resultado.clientes}** clientes, dos quais "
             f"**{resultado.cancelamentos}** cancelaram ({resultado.taxa_base:.0%}).")
    st.write(f"Entre os 10% apontados como mais arriscados, **{resultado.acerto_top10:.0%}** "
             "cancelaram de fato.")
    st.write(f"AUC: **{resultado.auc:.2f}** (0,50 é sorteio; 1,00 é perfeito).")
    st.caption("Medido em clientes que o modelo não viu durante o treino (validação cruzada).")
