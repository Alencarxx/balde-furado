"""Modelo de risco de cancelamento e explicação por "furo"."""
from dataclasses import dataclass

import numpy as np
import pandas as pd
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import StratifiedKFold, cross_val_predict
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from estanque.fatos import escolher
from estanque.regras import JANELA_DIAS, ErroNosDados

# variável -> furo
FUROS = {
    "uso_das_licencas": "Baixo uso",
    "variacao_logins": "Baixo uso",
    "logins_por_usuario": "Baixo uso",
    "funcionalidades_usadas": "Baixo uso",
    "onboarding_pendente": "Implantação",
    "chamados_90d": "Suporte",
    "chamados_abertos": "Suporte",
    "faturas_atrasadas_90d": "Pagamento",
    "nps": "Satisfação",
    "log_meses_de_casa": "Perfil",
    "log_mrr": "Perfil",
}
ACOES = {
    "Baixo uso": "Falar com o cliente, entender a queda e retomar um caso de uso.",
    "Implantação": "Agendar sessão para concluir a implantação.",
    "Suporte": "Priorizar os chamados abertos e dar retorno.",
    "Pagamento": "Verificar cobrança: cartão vencido, boleto ou dificuldade financeira.",
    "Satisfação": "Ligar para entender a nota e combinar uma solução.",
    "Sem furo claro": "Conversar com o cliente: os dados não apontam um motivo.",
}
MINIMO_POR_CLASSE = 30


def variaveis(df: pd.DataFrame) -> pd.DataFrame:
    contratados = df["usuarios_contratados"].clip(lower=1)
    antes = df["logins_30d_anteriores"]
    return pd.DataFrame({
        "uso_das_licencas": (df["usuarios_ativos_30d"] / contratados).clip(0, 1),
        "variacao_logins": ((df["logins_30d"] - antes) / antes.clip(lower=1)).clip(-1, 2),
        "logins_por_usuario": df["logins_30d"] / contratados,
        "funcionalidades_usadas": df["funcionalidades_usadas"],
        "onboarding_pendente": 1 - df["onboarding_concluido"],
        "chamados_90d": df["chamados_90d"],
        "chamados_abertos": df["chamados_abertos"],
        "faturas_atrasadas_90d": df["faturas_atrasadas_90d"],
        "nps": df["nps"],
        "log_meses_de_casa": np.log1p(df["meses_de_casa"]),
        "log_mrr": np.log1p(df["mrr"]),
    })[list(FUROS)].astype(float)


def _pipeline():
    # Sem class_weight: isso inflaria as probabilidades e o MRR em risco.
    return make_pipeline(
        SimpleImputer(strategy="median", keep_empty_features=True),
        StandardScaler(),
        LogisticRegression(alpha=2.0, max_iter=1000),
    )


@dataclass
class Resultado:
    pipeline: object
    metodo: str
    auc: float
    taxa_base: float
    acerto_top10: float
    clientes: int
    cancelamentos: int
    avaliados: int
    regra_apontados: int
    regra_acerto: float
    modelo_acerto_igual: float  # apontando a mesma quantidade que a regra


def regra_simples(x: pd.DataFrame) -> pd.Series:
    """O que qualquer equipe faria sem modelo."""
    return (x["variacao_logins"] <= -0.5) | (x["faturas_atrasadas_90d"] > 0)


def separar_no_tempo(historico: pd.DataFrame, y: pd.Series):
    """Treina no passado e testa depois, ou None se os dados não permitirem.

    O intervalo entre os dois evita treinar com desfechos que, na data do
    teste, ainda não seriam conhecidos.
    """
    if "data_foto" not in historico:
        return None
    corte = historico["data_foto"].quantile(0.7)
    treino = historico["data_foto"] <= corte - pd.Timedelta(days=JANELA_DIAS)
    teste = historico["data_foto"] > corte
    if min(y[treino].sum(), (1 - y[treino]).sum()) < MINIMO_POR_CLASSE:
        return None
    if min(y[teste].sum(), (1 - y[teste]).sum()) < 10:
        return None
    return treino, teste


def treinar(historico: pd.DataFrame) -> Resultado:
    y = historico["cancelou"].astype(int)
    if min(y.sum(), (1 - y).sum()) < MINIMO_POR_CLASSE:
        raise ErroNosDados(
            f"São necessários pelo menos {MINIMO_POR_CLASSE} clientes que cancelaram e "
            f"{MINIMO_POR_CLASSE} que ficaram. O arquivo tem {y.sum()} e {(1 - y).sum()}."
        )
    x = variaveis(historico)
    separacao = separar_no_tempo(historico, y)
    if separacao:
        treino, teste = separacao
        prob = _pipeline().fit(x[treino], y[treino]).predict_proba(x[teste])[:, 1]
        x_prova, y_prova, metodo = x[teste], y[teste].to_numpy(), "tempo"
    else:
        dobras = StratifiedKFold(5, shuffle=True, random_state=42)
        prob = cross_val_predict(_pipeline(), x, y, cv=dobras, method="predict_proba")[:, 1]
        x_prova, y_prova, metodo = x, y.to_numpy(), "cruzada"

    do_maior_risco = y_prova[np.argsort(-prob)]
    regra = regra_simples(x_prova).to_numpy()
    k = int(regra.sum())
    return Resultado(
        pipeline=_pipeline().fit(x, y),
        metodo=metodo,
        auc=float(roc_auc_score(y_prova, prob)),
        taxa_base=float(y_prova.mean()),
        acerto_top10=float(do_maior_risco[: max(1, len(y_prova) // 10)].mean()),
        clientes=len(y),
        cancelamentos=int(y.sum()),
        avaliados=len(y_prova),
        regra_apontados=k,
        regra_acerto=float(y_prova[regra].mean()) if k else 0.0,
        modelo_acerto_igual=float(do_maior_risco[:k].mean()) if k else 0.0,
    )


def diagnostico(historico: pd.DataFrame) -> pd.DataFrame:
    """Cancelamento por tempo de casa. Não depende do modelo."""
    faixa = pd.cut(
        historico["meses_de_casa"], [-1, 3, 6, 12, 24, np.inf],
        labels=["Até 3 meses", "4 a 6", "7 a 12", "13 a 24", "Mais de 24"],
    )
    return (
        historico.assign(faixa=faixa, perdido=historico["mrr"] * historico["cancelou"])
        .groupby("faixa", observed=True)
        .agg(clientes=("cliente_id", "size"), cancelaram=("cancelou", "sum"),
             taxa=("cancelou", "mean"), mrr_perdido=("perdido", "sum"))
        .reset_index()
    )


def parametros(pipeline) -> dict:
    """Tudo o que é preciso para pontuar sem o modelo em memória: só números e nomes de variáveis.

    São medidas de cada variável no histórico inteiro, sem linhas de clientes. Cabe em JSON.
    """
    imputador, escalador, regressao = (passo for _, passo in pipeline.steps)
    return {
        "variaveis": list(FUROS),
        "preenchimento": imputador.statistics_.astype(float).tolist(),
        "media": escalador.mean_.tolist(),
        "escala": escalador.scale_.tolist(),
        "coeficientes": regressao.coef_[0].tolist(),
        "intercepto": float(regressao.intercept_[0]),
    }


def modelo_utilizavel(modelo) -> bool:
    """False para análises sem parâmetros ou feitas com outra lista de variáveis."""
    return bool(modelo) and modelo.get("variaveis") == list(FUROS)


def _pontuar(modelo: dict, x: pd.DataFrame) -> tuple[np.ndarray, pd.DataFrame]:
    """(risco, peso de cada variável), as mesmas contas do preenchimento, da escala e da regressão."""
    if not modelo_utilizavel(modelo):
        raise ErroNosDados("O modelo guardado não serve nesta versão. Reenvie o histórico.")
    valores = x.to_numpy()
    cheios = np.where(np.isnan(valores), modelo["preenchimento"], valores)
    # Quanto cada variável empurra o risco em relação ao cliente médio.
    peso = (cheios - modelo["media"]) / modelo["escala"] * modelo["coeficientes"]
    decisao = peso.sum(axis=1) + modelo["intercepto"]
    risco = np.exp(-np.logaddexp(0, -decisao))  # sigmoide sem estourar
    return risco, pd.DataFrame(peso, columns=x.columns, index=x.index)


def analisar(resultado: Resultado, atuais: pd.DataFrame) -> pd.DataFrame:
    """Risco, furo principal e fatos de cada cliente atual."""
    return analisar_com(parametros(resultado.pipeline), atuais)


def analisar_com(modelo: dict, atuais: pd.DataFrame) -> pd.DataFrame:
    """Como `analisar`, a partir dos parâmetros guardados."""
    risco, peso = _pontuar(modelo, variaveis(atuais))
    por_furo = peso.T.groupby(FUROS).sum().T.drop(columns="Perfil")
    furo = por_furo.idxmax(axis=1).where(por_furo.max(axis=1) > 0, "Sem furo claro")
    saida = pd.DataFrame({
        "cliente_id": atuais["cliente_id"],
        "risco": risco,
        "mrr": atuais["mrr"],
        "furo_principal": furo,
    })
    saida["mrr_em_risco"] = saida["risco"] * saida["mrr"]
    saida["acao_sugerida"] = saida["furo_principal"].map(ACOES)
    saida["fatos"] = pd.Series(
        [escolher(cliente, pesos, principal, FUROS) for cliente, pesos, principal
         in zip(atuais.to_dict("records"), peso.to_dict("records"), furo)],
        index=atuais.index, dtype=object)
    return saida.sort_values("mrr_em_risco", ascending=False, ignore_index=True)


def resumo_por_furo(analise: pd.DataFrame) -> pd.DataFrame:
    return (
        analise.groupby("furo_principal")
        .agg(clientes=("cliente_id", "size"), mrr_em_risco=("mrr_em_risco", "sum"))
        .sort_values("mrr_em_risco", ascending=False)
        .reset_index()
    )
