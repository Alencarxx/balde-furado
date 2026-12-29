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

from balde.dados import ErroNosDados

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
    auc: float
    taxa_base: float
    acerto_top10: float
    clientes: int
    cancelamentos: int


def treinar(historico: pd.DataFrame) -> Resultado:
    y = historico["cancelou"].astype(int)
    if min(y.sum(), (1 - y).sum()) < MINIMO_POR_CLASSE:
        raise ErroNosDados(
            f"São necessários pelo menos {MINIMO_POR_CLASSE} clientes que cancelaram e "
            f"{MINIMO_POR_CLASSE} que ficaram. O arquivo tem {y.sum()} e {(1 - y).sum()}."
        )
    x = variaveis(historico)
    # Cada cliente é avaliado por um modelo que não o viu no treino.
    corte = StratifiedKFold(5, shuffle=True, random_state=42)
    prob = cross_val_predict(_pipeline(), x, y, cv=corte, method="predict_proba")[:, 1]
    topo = np.argsort(-prob)[: max(1, len(y) // 10)]
    return Resultado(
        pipeline=_pipeline().fit(x, y),
        auc=float(roc_auc_score(y, prob)),
        taxa_base=float(y.mean()),
        acerto_top10=float(y.to_numpy()[topo].mean()),
        clientes=len(y),
        cancelamentos=int(y.sum()),
    )


def analisar(resultado: Resultado, atuais: pd.DataFrame) -> pd.DataFrame:
    """Risco e furo principal de cada cliente atual."""
    x = variaveis(atuais)
    padronizado = resultado.pipeline[:-1].transform(x)
    # Quanto cada variável empurra o risco em relação ao cliente médio.
    peso = pd.DataFrame(
        padronizado * resultado.pipeline[-1].coef_[0], columns=x.columns, index=x.index
    )
    por_furo = peso.T.groupby(FUROS).sum().T.drop(columns="Perfil")
    furo = por_furo.idxmax(axis=1).where(por_furo.max(axis=1) > 0, "Sem furo claro")
    saida = pd.DataFrame({
        "cliente_id": atuais["cliente_id"],
        "risco": resultado.pipeline.predict_proba(x)[:, 1],
        "mrr": atuais["mrr"],
        "furo_principal": furo,
    })
    saida["mrr_em_risco"] = saida["risco"] * saida["mrr"]
    saida["acao_sugerida"] = saida["furo_principal"].map(ACOES)
    return saida.sort_values("mrr_em_risco", ascending=False, ignore_index=True)


def resumo_por_furo(analise: pd.DataFrame) -> pd.DataFrame:
    return (
        analise.groupby("furo_principal")
        .agg(clientes=("cliente_id", "size"), mrr_em_risco=("mrr_em_risco", "sum"))
        .sort_values("mrr_em_risco", ascending=False)
        .reset_index()
    )
