"""Confere a previsão: cruza o que aconteceu com os riscos guardados no relatório.

O resumo calculado aqui não leva códigos de clientes, só contagens e somas.
"""
from io import BytesIO
from math import exp, lgamma

import pandas as pd
from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

from estanque.dados import ErroNosDados
from estanque.planilhas import _formatar, ler_arquivo

# Abaixo disto em qualquer dos grupos (cancelou / ficou), não se conclui nada.
MINIMO_PARA_CONCLUIR = 10
# Abaixo disto, mesmo concluindo, é indício e não prova.
POUCOS = 30
FAIXAS = [("Menos de 10%", 0.0), ("10% a 25%", 0.10), ("25% a 50%", 0.25), ("50% ou mais", 0.50)]
_INICIO_DE_FORMULA = ("=", "+", "-", "@", "\t", "\r")
_VALORES = {"0": 0, "1": 1, "0.0": 0, "1.0": 1, "0,0": 0, "1,0": 1}


def _chave(codigo) -> str:
    """O código como volta de uma planilha: sem caracteres que o Excel não guarda."""
    texto = str(codigo).replace("\r\n", "\n").replace("\r", "\n")
    return ILLEGAL_CHARACTERS_RE.sub("", texto).strip()


def ler_resultados(nome: str, conteudo: bytes) -> dict[str, int | None]:
    """{cliente_id: 1, 0 ou None (em branco)}. Mesmos limites da importação."""
    tabela = ler_arquivo(nome, conteudo)
    faltando = [c for c in ("cliente_id", "cancelou") if c not in tabela.columns]
    if faltando:
        raise ErroNosDados("Faltam as colunas: " + ", ".join(faltando))
    if tabela["cliente_id"].isna().any():
        raise ErroNosDados("Há linhas sem cliente_id.")
    resultados = {}
    for codigo, valor in zip(tabela["cliente_id"], tabela["cancelou"]):
        codigo = _chave(codigo)
        if codigo in resultados:
            raise ErroNosDados("Há cliente_id repetido. Use uma linha por cliente.")
        texto = "" if pd.isna(valor) else str(valor).strip()
        if texto and texto not in _VALORES:
            raise ErroNosDados("A coluna 'cancelou' deve ter só 0, 1 ou ficar em branco.")
        resultados[codigo] = _VALORES.get(texto)
    return resultados


def _chance_por_sorte(acertos: int, total: int, cancelamentos: int) -> float:
    """Chance de sortear `cancelamentos` clientes entre `total` e acertar `acertos` ou mais."""
    def combinacoes(n, k):
        return lgamma(n + 1) - lgamma(k + 1) - lgamma(n - k + 1)

    ficaram = total - cancelamentos
    base = combinacoes(total, cancelamentos)
    primeiro = max(acertos, cancelamentos - ficaram)
    return min(1.0, sum(
        exp(combinacoes(cancelamentos, i) + combinacoes(ficaram, cancelamentos - i) - base)
        for i in range(primeiro, cancelamentos + 1)
    ))


def resumir(clientes: list[dict], resultados: dict[str, int | None]) -> dict:
    """`clientes` é relatorio["previsao"]["clientes"]."""
    comparados, achados = [], set()
    for cliente in clientes:
        chave = _chave(cliente["cliente_id"])
        if chave not in resultados and chave.startswith(_INICIO_DE_FORMULA):
            # O CSV do sistema põe um apóstrofo nesses códigos, para não virarem fórmula.
            chave = "'" + chave
        if chave in resultados:
            achados.add(chave)
            if resultados[chave] is not None:
                comparados.append((cliente, resultados[chave]))
    if not comparados:
        raise ErroNosDados(
            "Nenhum cliente desta análise veio com 0 ou 1 na coluna 'cancelou'. "
            "Confira se escolheu a análise certa e use o modelo desta página."
        )

    comparados.sort(key=lambda par: par[0]["risco"], reverse=True)
    cancelamentos = sum(saiu for _, saiu in comparados)
    topo = comparados[:cancelamentos]
    faixas = []
    for posicao, (rotulo, minimo) in enumerate(FAIXAS):
        maximo = FAIXAS[posicao + 1][1] if posicao + 1 < len(FAIXAS) else float("inf")
        nela = [(c, saiu) for c, saiu in comparados if minimo <= c["risco"] < maximo]
        faixas.append({
            "faixa": rotulo,
            "clientes": len(nela),
            "cancelaram": sum(saiu for _, saiu in nela),
            "previsto": sum(c["risco"] for c, _ in nela) / len(nela) if nela else None,
        })
    return {
        "total": len(clientes),
        "comparados": len(comparados),
        "sem_resultado": len(clientes) - len(comparados),
        "fora_da_analise": len(resultados) - len(achados),
        "cancelamentos": cancelamentos,
        "acertos_topo": sum(saiu for _, saiu in topo),
        "mrr_perdido": float(sum(c["mrr"] for c, saiu in comparados if saiu)),
        "mrr_perdido_apontado": float(sum(c["mrr"] for c, saiu in topo if saiu)),
        "mrr_em_risco_previsto": float(sum(c["mrr_em_risco"] for c, _ in comparados)),
        "faixas": faixas,
    }


def avaliar(resumo: dict) -> dict:
    """O que dá para dizer do resumo, em linguagem simples."""
    total, saiu, acertos = resumo["comparados"], resumo["cancelamentos"], resumo["acertos_topo"]
    ficaram = total - saiu
    conclui = min(saiu, ficaram) >= MINIMO_PARA_CONCLUIR
    avaliacao = {
        "conclui": conclui,
        "acaso": saiu * saiu / total,
        "acerto": acertos / saiu if saiu else None,
        "taxa": saiu / total,
        "poucos": conclui and saiu < POUCOS,
    }
    if not conclui:
        avaliacao["texto"] = (
            f"Não dá para concluir. Entre os comparados, cancelaram: {saiu}; ficaram: {ficaram}. "
            f"São necessários pelo menos {MINIMO_PARA_CONCLUIR} de cada para dizer se a previsão funcionou."
        )
    elif acertos <= avaliacao["acaso"]:
        avaliacao["texto"] = "Desta vez, a previsão não foi melhor que o acaso."
    elif _chance_por_sorte(acertos, total, saiu) < 0.05:
        avaliacao["texto"] = "A previsão foi melhor que o acaso."
    else:
        avaliacao["texto"] = "A previsão ficou acima do acaso, mas a diferença ainda pode ser sorte."
    return avaliacao


def gerar_modelo_resultados(clientes: list[dict]) -> bytes:
    """Planilha com os códigos da análise e a coluna `cancelou` em branco."""
    livro = Workbook()
    aba = livro.active
    aba.title = "Resultados"
    aba.append(["cliente_id", "cancelou"])
    # Em ordem de código: a ordem do risco poderia influenciar quem preenche.
    for linha, codigo in enumerate(sorted(_chave(c["cliente_id"]) for c in clientes), 2):
        celula = aba.cell(linha, 1)
        celula.value = codigo
        # Sempre texto: um código começado por "=" não vira fórmula e "007" não vira 7.
        celula.data_type = "s"
        celula.number_format = "@"
    _formatar(aba, [30, 14])
    arquivo = BytesIO()
    livro.save(arquivo)
    return arquivo.getvalue()
