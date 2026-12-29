"""Formatos usados pelas páginas e pela demonstração do Streamlit. Não importe FastAPI aqui."""
import csv
import io

INICIO_DE_FORMULA = ("=", "+", "-", "@", "\t", "\r")


def reais(valor: float) -> str:
    return "R$ " + f"{valor:,.0f}".replace(",", ".")


def porcento(valor: float) -> str:
    return f"{valor * 100:.0f}%"


def inteiro(valor: float) -> str:
    return f"{valor:,.0f}".replace(",", ".")


def porcento1(valor: float) -> str:
    return f"{valor * 100:.1f}".replace(".", ",") + "%"


def dados_dos_graficos(relatorio: dict) -> dict:
    previsao = relatorio["previsao"]
    furos = sorted(previsao["furos"], key=lambda f: f["mrr_em_risco"], reverse=True) if previsao else []
    return {
        "furos": [
            {"rotulo": f["furo_principal"], "valor": f["mrr_em_risco"],
             "detalhe": f"{inteiro(f['clientes'])} clientes"}
            for f in furos
        ],
        "tempo": [
            {"rotulo": t["faixa"], "valor": t["taxa"],
             "detalhe": f"{inteiro(t['cancelaram'])} de {inteiro(t['clientes'])} clientes cancelaram"}
            for t in relatorio["historico"]["por_tempo_de_casa"]
        ],
    }


def _texto_seguro(valor) -> str:
    """Impede que o Excel trate o texto como fórmula."""
    texto = str(valor)
    return "'" + texto if texto.startswith(INICIO_DE_FORMULA) else texto


def _decimal(valor: float, casas: int = 2) -> str:
    return f"{valor:.{casas}f}".replace(".", ",")


def csv_clientes(clientes: list[dict]) -> bytes:
    """CSV que o Excel brasileiro abre direto."""
    saida = io.StringIO()
    escritor = csv.writer(saida, delimiter=";")
    escritor.writerow(["Cliente", "Risco (%)", "Receita mensal", "Receita em risco",
                       "Furo principal", "Ação sugerida"])
    for c in clientes:
        escritor.writerow([
            _texto_seguro(c["cliente_id"]), _decimal(c["risco"] * 100, 1), _decimal(c["mrr"]),
            _decimal(c["mrr_em_risco"]), _texto_seguro(c["furo_principal"]),
            _texto_seguro(c["acao_sugerida"]),
        ])
    return saida.getvalue().encode("utf-8-sig")
