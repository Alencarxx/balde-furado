"""Do par de tabelas ao relatório em JSON usado pelo painel e pela API."""
import json
import os

import pandas as pd

from estanque.dados import ErroNosDados, gerar_ficticios, validar
from estanque.modelo import analisar_com, diagnostico, parametros, resumo_por_furo, treinar

# A Vercel limita cada pedido e cada resposta a 4,5 MB.
NA_VERCEL = bool(os.environ.get("VERCEL"))
MAX_LINHAS = 10_000 if NA_VERCEL else 50_000
MAX_CORPO_MB = 4 if NA_VERCEL else 20
PRAZO_MODELO_DIAS = 90  # depois disso, peça o histórico de novo
# A API devolve o relatório inteiro. Acima deste tamanho de clientes, os de menor
# receita em risco ficam sem os fatos (a tela mostra o texto geral do motivo).
MAX_BYTES_CLIENTES = 4_400_000 if NA_VERCEL else None


def _registros(df: pd.DataFrame) -> list[dict]:
    """Tipos nativos do Python, com None no lugar de NaN."""
    return df.astype(object).where(df.notna(), None).to_dict("records")


def _bytes(dado) -> int:
    """Quanto o dado ocupa na resposta da API."""
    return len(json.dumps(dado, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "replace"))


def _caber(clientes: list[dict], limite: int | None) -> list[dict]:
    """Garante o limite mesmo com códigos longos: tira fatos do fim da lista."""
    if limite:
        total = sum(_bytes(c) + 1 for c in clientes)
        for cliente in reversed(clientes):
            if total <= limite:
                break
            total -= _bytes({"fatos": cliente.pop("fatos")}) - 1
    return clientes


def _previsao(modelo: dict, atuais: pd.DataFrame, qualidade: dict) -> dict:
    analise = analisar_com(modelo, atuais)
    return {
        "mrr_em_risco": float(analise["mrr_em_risco"].sum()),
        "furos": _registros(resumo_por_furo(analise)),
        "clientes": _caber(_registros(analise), MAX_BYTES_CLIENTES),
        "qualidade": qualidade,
    }


def atualizar_relatorio(base: dict, atuais: pd.DataFrame, analise_origem: int, treinado_em: str) -> dict:
    """Relatório novo só com os clientes atuais, pontuados pelo modelo guardado em `base`.

    O diagnóstico do histórico, a qualidade e o aviso continuam sendo os da análise
    em que o modelo foi treinado (`analise_origem`). Lança ErroNosDados.
    """
    if len(atuais) > MAX_LINHAS:
        raise ErroNosDados(f"O limite é de {MAX_LINHAS} clientes por tabela.")
    atuais = validar(atuais, False)
    return {
        "historico": base["historico"],
        "atuais": {"clientes": len(atuais), "mrr": float(atuais["mrr"].sum())},
        "previsao": _previsao(base["modelo"], atuais, base["previsao"]["qualidade"]),
        "aviso": base["aviso"],
        "modelo": base["modelo"],
        "atualizacao": {"analise_origem": analise_origem, "treinado_em": treinado_em},
    }


def gerar_relatorio(historico: pd.DataFrame, atuais: pd.DataFrame) -> dict:
    """Recebe as tabelas como lidas do arquivo. Lança ErroNosDados."""
    if max(len(historico), len(atuais)) > MAX_LINHAS:
        raise ErroNosDados(f"O limite é de {MAX_LINHAS} clientes por tabela.")
    tabelas, mensagens, problemas = [], [], []
    for nome, tabela, passado in (("historico", historico, True), ("atuais", atuais, False)):
        try:
            tabelas.append(validar(tabela, passado))
        except ErroNosDados as erro:
            for item in erro.problemas:
                item.arquivo = nome
            mensagens.append(str(erro))
            problemas += erro.problemas
    if mensagens:  # os problemas das duas tabelas de uma vez
        raise ErroNosDados(mensagens[0], problemas)
    historico, atuais = tabelas
    cancelados = historico[historico["cancelou"] == 1]
    involuntario = None
    if "tipo_cancelamento" in cancelados and cancelados["tipo_cancelamento"].notna().any():
        involuntario = float((cancelados["tipo_cancelamento"].dropna() == "involuntario").mean())
    por_tempo = diagnostico(historico).astype({"faixa": str})
    relatorio = {
        "historico": {
            "clientes": len(historico),
            "cancelamentos": len(cancelados),
            "taxa": float(historico["cancelou"].mean()),
            "mrr_perdido": float(cancelados["mrr"].sum()),
            "proporcao_involuntaria": involuntario,
            "por_tempo_de_casa": _registros(por_tempo),
        },
        "atuais": {"clientes": len(atuais), "mrr": float(atuais["mrr"].sum())},
        "previsao": None,
        "aviso": None,
    }
    try:
        resultado = treinar(historico)
    except ErroNosDados as erro:
        relatorio["aviso"] = f"{erro} Por isso o relatório traz só o diagnóstico, sem previsão."
        return relatorio
    modelo = parametros(resultado.pipeline)
    qualidade = {k: v for k, v in vars(resultado).items() if k != "pipeline"}
    relatorio["previsao"] = _previsao(modelo, atuais, qualidade)
    relatorio["modelo"] = modelo  # permite atualizar e simular sem reenviar o histórico
    if resultado.auc < 0.65:
        relatorio["aviso"] = "O modelo separa mal quem sai de quem fica. Não decida só por ele."
    elif resultado.regra_apontados and resultado.modelo_acerto_igual <= resultado.regra_acerto:
        relatorio["aviso"] = "O modelo não superou a regra simples. Prefira a regra por enquanto."
    return relatorio


def relatorio_demonstracao() -> dict:
    """Dados fictícios. A tela precisa dizer isso."""
    return gerar_relatorio(gerar_ficticios(2000, True), gerar_ficticios(300, False, semente=7))
