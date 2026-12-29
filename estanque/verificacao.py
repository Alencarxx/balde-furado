"""Confere a previsão: cruza o que aconteceu com os riscos guardados no relatório.

O resumo calculado aqui não leva códigos de clientes, só contagens e somas.
"""
from io import BytesIO
from math import exp, lgamma

import pandas as pd
from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

from estanque.planilhas import _formatar, abrir_planilha
from estanque.regras import (COLUNAS, ERRO, MAX_CODIGO, ErroNosDados, Problema, dado_pessoal,
                             encurtar, ler_simnao, normalizar, problema, texto_de)

# Abaixo disto em qualquer dos grupos (cancelou / ficou), não se conclui nada.
MINIMO_PARA_CONCLUIR = 10
# Abaixo disto, mesmo concluindo, é indício e não prova.
POUCOS = 30
FAIXAS = [("Menos de 10%", 0.0), ("10% a 25%", 0.10), ("25% a 50%", 0.25), ("50% ou mais", 0.50)]
_INICIO_DE_FORMULA = ("=", "+", "-", "@", "\t", "\r")
_COLUNAS = ("cliente_id", "cancelou")
_CONHECIDOS = {n for c in _COLUNAS for n in (c, *COLUNAS[c].sinonimos)}


def _chave(codigo) -> str:
    """O código como volta de uma planilha: sem caracteres que o Excel não guarda."""
    texto = str(codigo).replace("\r\n", "\n").replace("\r", "\n")
    return ILLEGAL_CHARACTERS_RE.sub("", texto).strip()


def ler_resultados(nome: str, conteudo: bytes, avisos: list | None = None) -> dict[str, int | None]:
    """{cliente_id: 1, 0 ou None (em branco)}. Mesmas regras de leitura da importação.

    Se houver problema, o ErroNosDados leva a lista completa. `avisos` recebe o que
    foi aceito mas lido de outro jeito (como "sim" no lugar de 1).
    """
    planilha = abrir_planilha(nome, conteudo, _CONHECIDOS)
    problemas, resultados = list(planilha.problemas), {}
    if planilha.legivel:
        resultados = _conferir_resultados(planilha, problemas)
    erros = [p for p in problemas if p.gravidade == ERRO]
    if erros:
        raise ErroNosDados(erros[0].frase, problemas)
    if avisos is not None:
        avisos.extend(problemas)
    return resultados


def _conferir_resultados(planilha, problemas: list[Problema]) -> dict[str, int | None]:
    cabecalho, linha_cabecalho = planilha.cabecalho, planilha.linha_cabecalho
    nomes = [c.strip().lower() for c in cabecalho]
    posicoes = {}
    for coluna in _COLUNAS:
        achadas = [i for i, n in enumerate(nomes) if n == coluna]
        if achadas:
            posicoes[coluna] = achadas[0]
        for posicao in achadas[1:]:
            problemas.append(problema("coluna_repetida", linha=linha_cabecalho,
                                      coluna=cabecalho[posicao], posicao=posicao))

    faltando = [c for c in _COLUNAS if c not in posicoes]
    for coluna in faltando:
        falta = problema("coluna_faltando", coluna=coluna, nomes=", ".join(faltando))
        parecidas = [n for n in cabecalho if normalizar(n).replace("_", "") == coluna.replace("_", "")
                     or normalizar(n) in COLUNAS[coluna].sinonimos]
        falta.correcao = (f"Renomeie a coluna “{encurtar(parecidas[0])}” para {coluna}." if parecidas
                          else "Use o modelo desta página.")
        problemas.append(falta)

    for posicao, titulo in enumerate(cabecalho):
        if posicao not in posicoes.values():
            motivo = dado_pessoal(titulo, [linha[posicao] for _, linha in planilha.linhas[:200]])
            if motivo:
                problemas.append(problema("dado_pessoal", linha=linha_cabecalho, motivo=motivo,
                                          coluna=titulo or f"coluna {posicao + 1}", posicao=posicao))
    if not planilha.linhas:
        problemas.append(problema("sem_clientes"))

    resultados, primeiras = {}, {}
    for numero, linha in planilha.linhas:
        codigo = None
        if "cliente_id" in posicoes:
            posicao = posicoes["cliente_id"]
            local = {"linha": numero, "coluna": cabecalho[posicao], "posicao": posicao}
            codigo = texto_de(linha[posicao])
            if codigo is None:
                problemas.append(problema("codigo_vazio", **local))
            else:
                if len(codigo) > MAX_CODIGO:
                    problemas.append(problema("codigo_longo", valor=codigo, **local))
                codigo = _chave(codigo)
                if codigo in primeiras:
                    problemas.append(problema("codigo_repetido", valor=codigo, **local))
                primeiras.setdefault(codigo, numero)
        valor = None
        if "cancelou" in posicoes:
            posicao = posicoes["cancelou"]
            bruto = linha[posicao]
            local = {"linha": numero, "coluna": cabecalho[posicao], "posicao": posicao}
            if texto_de(bruto) is not None:
                lido, regra = ler_simnao(bruto)
                if lido is None:
                    problemas.append(problema("resultado_invalido", valor=texto_de(bruto), **local))
                else:
                    valor = int(lido)
                    if regra:
                        problemas.append(problema(regra, valor=texto_de(bruto), **local))
        if codigo is not None:
            resultados[codigo] = valor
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
