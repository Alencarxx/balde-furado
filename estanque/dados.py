"""Leitura, validação e geração de dados fictícios.

Cada linha é a "foto" de um cliente em uma data. No histórico, `cancelou`
diz se ele cancelou nos 60 dias DEPOIS da foto.
"""
import io

import numpy as np
import pandas as pd

# As regras ficam em estanque/regras.py; estes nomes continuam valendo aqui.
from estanque.regras import (JANELA_DIAS, NUMERICAS, PODE_FALTAR, ErroNosDados, falhar,
                             verificar_tabela)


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
    """Aplica as mesmas regras do verificador de arquivos. Lança ErroNosDados."""
    celulas = df.astype(object).where(df.notna(), None)
    linhas = [(numero, list(linha)) for numero, linha in
              enumerate(celulas.itertuples(index=False, name=None), 2)]  # a linha 1 é o cabeçalho
    verificacao = verificar_tabela([str(c) for c in df.columns], linhas, historico)
    falhar(verificacao.problemas)
    return verificacao.dados.reset_index(drop=True)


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
        dias = pd.to_timedelta(r.integers(0, 365, n), unit="D")
        df["data_foto"] = (pd.Timestamp("2025-01-01") + dias).strftime("%d/%m/%Y")
        falhou = r.random(n) < np.where(atrasos > 0, 0.6, 0.05)
        df["tipo_cancelamento"] = np.where(
            df["cancelou"] == 0, "", np.where(falhou, "involuntario", "voluntario")
        )
    return df
