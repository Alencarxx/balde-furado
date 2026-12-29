import streamlit as st

from estanque.dados import ErroNosDados, gerar_ficticios, ler_csv, validar
from estanque.modelo import analisar, diagnostico, resumo_por_furo, treinar


def reais(valor: float) -> str:
    return "R$ " + f"{valor:,.0f}".replace(",", ".")


def csv(df) -> bytes:
    return df.to_csv(index=False, sep=";", decimal=",").encode("utf-8-sig")


st.set_page_config(page_title="Estanque", layout="wide")
st.title("Estanque")
st.caption("IA que prevê perdas de clientes com base em dados. "
           "Risco de cancelamento em 60 dias, para SaaS por assinatura.")

# Sem login, dados reais só podem entrar quando o app atende apenas este computador.
LOCAL = st.get_option("server.address") == "localhost"

with st.sidebar:
    opcoes = ["Demonstração (fictícios)"] + (["Meus arquivos"] if LOCAL else [])
    origem = st.radio("Dados", opcoes)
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
except ErroNosDados as erro:
    st.error(str(erro))
    st.stop()


def mostrar_diagnostico():
    cancelados = historico[historico["cancelou"] == 1]
    d, e, f = st.columns(3)
    d.metric("Cancelaram", f"{historico['cancelou'].mean():.0%} dos clientes")
    e.metric("Receita mensal perdida", reais(cancelados["mrr"].sum()))
    if "tipo_cancelamento" in historico and cancelados["tipo_cancelamento"].notna().any():
        informados = cancelados["tipo_cancelamento"].dropna()
        f.metric("Falha de pagamento", f"{(informados == 'involuntario').mean():.0%} das saídas",
                 help="Saídas involuntárias, entre os cancelamentos com o tipo informado.")
    tabela = diagnostico(historico)
    st.dataframe(
        tabela.assign(taxa=tabela["taxa"] * 100), hide_index=True, width="stretch",
        column_config={
            "faixa": "Tempo de casa", "clientes": "Clientes", "cancelaram": "Cancelaram",
            "taxa": st.column_config.NumberColumn("Taxa", format="%.0f%%"),
            "mrr_perdido": st.column_config.NumberColumn("MRR perdido", format="R$ %.0f"),
        },
    )


try:
    resultado = treinar(historico)
except ErroNosDados as erro:
    st.warning(f"{erro} Por isso mostramos só o diagnóstico, sem previsão.")
    mostrar_diagnostico()
    st.stop()
analise = analisar(resultado, atuais)

if resultado.auc < 0.65:
    st.warning("O modelo separa mal quem sai de quem fica. Não use a lista para decidir ainda.")
elif resultado.regra_apontados and resultado.modelo_acerto_igual <= resultado.regra_acerto:
    st.warning("O modelo não superou a regra simples. Prefira a regra por enquanto.")

a, b, c = st.columns(3)
a.metric("Clientes atuais", len(analise))
b.metric("Receita mensal (MRR)", reais(analise["mrr"].sum()))
c.metric("MRR em risco", reais(analise["mrr_em_risco"].sum()),
         help="Soma de risco × mensalidade de cada cliente.")

aba_furos, aba_clientes, aba_historico, aba_modelo = st.tabs(
    ["Furos", "Clientes em risco", "Quem já saiu", "Confiança no modelo"]
)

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

with aba_historico:
    mostrar_diagnostico()

with aba_modelo:
    if resultado.metodo == "tempo":
        st.write(f"Treinado com o passado e testado em **{resultado.avaliados}** clientes "
                 "de meses posteriores.")
    else:
        st.write(f"Testado por validação cruzada em **{resultado.avaliados}** clientes. Para o "
                 "teste em meses posteriores, inclua data_foto e mais histórico.")
    st.write(f"Entre os 10% de maior risco, **{resultado.acerto_top10:.0%}** cancelaram. "
             f"A média foi {resultado.taxa_base:.0%}.")
    if resultado.regra_apontados:
        st.write(f"Regra simples (logins caíram pela metade ou há fatura atrasada): apontou "
                 f"{resultado.regra_apontados} clientes e acertou **{resultado.regra_acerto:.0%}**. "
                 f"O modelo, apontando a mesma quantidade, acertou "
                 f"**{resultado.modelo_acerto_igual:.0%}**.")
    st.write(f"AUC: **{resultado.auc:.2f}** (0,50 é sorteio; 1,00 é perfeito).")
