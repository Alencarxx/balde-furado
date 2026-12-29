"""Leitura, validação e geração de dados fictícios.

Cada linha é a "foto" de um cliente em uma data. No histórico, `cancelou`
diz se ele cancelou nos 60 dias DEPOIS da foto.
"""
import io

import numpy as np
import pandas as pd

NUMERICAS = [
    "meses_de_casa", "mrr", "usuarios_contratados", "usuarios_ativos_30d",
    "logins_30d", "logins_30d_anteriores", "funcionalidades_usadas",
    "onboarding_concluido", "chamados_90d", "chamados_abertos",
    "faturas_atrasadas_90d", "nps",
]
PODE_FALTAR = {"nps"}  # nem todo cliente responde à pesquisa


class ErroNosDados(ValueError):
    """Problema no arquivo que o usuário consegue corrigir."""


def _numero(serie: pd.Series) -> pd.Series:
    """Converte texto em número, aceitando 1.234,56 e 1234.56."""
    if pd.api.types.is_numeric_dtype(serie):
        return serie.astype(float)
    texto = serie.astype("string").str.strip().replace("", pd.NA)
    br = texto.str.contains(",", regex=False).fillna(False).astype(bool)
    texto = texto.mask(
        br, texto.str.replace(".", "", regex=False).str.replace(",", ".", regex=False)
    )
    convertido = pd.to_numeric(texto, errors="coerce")
    ruins = texto.notna() & convertido.isna()
    if ruins.any():
        raise ErroNosDados(
            f"Coluna '{serie.name}': valor não numérico '{serie[ruins].iloc[0]}'."
        )
    return convertido.astype("Float64").to_numpy(dtype=float, na_value=np.nan)


def ler_csv(conteudo: bytes) -> pd.DataFrame:
    try:
        texto = conteudo.decode("utf-8-sig")
    except UnicodeDecodeError:
        texto = conteudo.decode("cp1252", errors="replace")
    if not texto.strip():
        raise ErroNosDados("O arquivo está vazio.")
    separador = ";" if ";" in texto.splitlines()[0] else ","
    try:
        return pd.read_csv(io.StringIO(texto), sep=separador, dtype=str)
    except pd.errors.ParserError as erro:
        raise ErroNosDados(f"Não consegui ler o CSV: {erro}") from erro


def validar(df: pd.DataFrame, historico: bool) -> pd.DataFrame:
    df = df.copy()
    df.columns = [str(c).strip().lower() for c in df.columns]
    obrigatorias = ["cliente_id", *NUMERICAS] + (["cancelou"] if historico else [])
    faltando = [c for c in obrigatorias if c not in df.columns]
    if faltando:
        raise ErroNosDados("Faltam as colunas: " + ", ".join(faltando))
    if df.empty:
        raise ErroNosDados("O arquivo não tem clientes.")
    if df["cliente_id"].isna().any():
        raise ErroNosDados("Há linhas sem cliente_id.")
    if df["cliente_id"].duplicated().any():
        raise ErroNosDados("Há cliente_id repetido. Use uma linha por cliente.")

    for coluna in NUMERICAS + (["cancelou"] if historico else []):
        df[coluna] = _numero(df[coluna])
        if coluna not in PODE_FALTAR and df[coluna].isna().any():
            raise ErroNosDados(f"Coluna '{coluna}' tem valores vazios.")
        if (df[coluna] < 0).any():
            raise ErroNosDados(f"Coluna '{coluna}' tem valores negativos.")
    if not df["nps"].dropna().between(0, 10).all():
        raise ErroNosDados("A coluna 'nps' deve ter a nota do cliente, de 0 a 10.")
    for coluna in ["onboarding_concluido"] + (["cancelou"] if historico else []):
        if not df[coluna].isin([0, 1]).all():
            raise ErroNosDados(f"A coluna '{coluna}' deve ter só 0 ou 1.")
    return df


def gerar_ficticios(n: int, historico: bool, semente: int = 42) -> pd.DataFrame:
    """Clientes inventados. Servem para testar o sistema, não para tirar conclusões."""
    r = np.random.default_rng(semente)
    engajamento = r.normal(size=n)
    contratados = 1 + r.poisson(np.exp(r.normal(1.9, 0.7, n)))
    ativos = r.binomial(contratados, 1 / (1 + np.exp(-(0.6 + engajamento))))
    antes = r.poisson(ativos * 11 + 1)
    tendencia = np.clip(r.normal(1 + 0.12 * engajamento, 0.28), 0.05, 2)
    agora = r.poisson(antes * tendencia)
    meses = 1 + r.geometric(0.05, n)
    onboarding = r.binomial(1, 1 / (1 + np.exp(-(1.2 + 0.7 * engajamento))))
    chamados = r.poisson(1.6, n)
    abertos = r.binomial(chamados, 0.25)
    atrasos = r.binomial(3, 0.09, n)
    nota = np.clip(np.round(7.6 + 1.1 * engajamento - 0.7 * abertos + r.normal(0, 1.5, n)), 0, 10)
    df = pd.DataFrame({
        "cliente_id": [f"{'H' if historico else 'C'}{i:04d}" for i in range(1, n + 1)],
        "meses_de_casa": meses,
        "mrr": np.round(contratados * r.uniform(45, 95, n), 2),
        "usuarios_contratados": contratados,
        "usuarios_ativos_30d": ativos,
        "logins_30d": agora,
        "logins_30d_anteriores": antes,
        "funcionalidades_usadas": np.clip(r.poisson(np.exp(1.4 + 0.25 * engajamento)), 0, 12),
        "onboarding_concluido": onboarding,
        "chamados_90d": chamados,
        "chamados_abertos": abertos,
        "faturas_atrasadas_90d": atrasos,
        "nps": np.where(r.random(n) < 0.35, np.nan, nota),
    })
    if historico:
        logito = (
            -3.0 - 0.7 * engajamento - 1.6 * (tendencia - 1) + 0.9 * (1 - onboarding)
            + 0.55 * abertos + 0.95 * atrasos - 0.012 * meses + r.normal(0, 0.5, n)
        )
        df["cancelou"] = r.binomial(1, 1 / (1 + np.exp(-logito)))
    return df
