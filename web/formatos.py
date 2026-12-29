"""Formatos usados pelas páginas e pela demonstração do Streamlit. Não importe FastAPI aqui."""
import csv
import io

INICIO_DE_FORMULA = ("=", "+", "-", "@", "\t", "\r")

# A Vercel limita cada resposta a 4,5 MB. Com estes tetos, a lista de clientes
# fica abaixo de 2 MB mesmo com códigos longos cheios de caracteres escapados.
TETO_NA_TELA = 1_000
MAX_CODIGO_NA_TELA = 120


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


def codigo_curto(valor) -> str:
    """Código de cliente para a tela. O CSV leva o código inteiro."""
    texto = str(valor)
    return texto if len(texto) <= MAX_CODIGO_NA_TELA else texto[:MAX_CODIGO_NA_TELA - 1] + "…"


def contexto_do_relatorio(relatorio: dict) -> dict:
    """O que painel.html e clientes.html usam, além do próprio relatório."""
    previsao = relatorio["previsao"]
    clientes = previsao["clientes"] if previsao else []
    return {
        "graficos": dados_dos_graficos(relatorio),
        "furos": sorted({c["furo_principal"] for c in clientes}),
        # O relatório já vem ordenado da maior para a menor receita em risco.
        "na_tela": clientes[:TETO_NA_TELA],
        "inteiro": inteiro, "porcento1": porcento1, "codigo_curto": codigo_curto,
    }


def _texto_seguro(valor) -> str:
    """Impede que o Excel trate o texto como fórmula."""
    texto = str(valor)
    return "'" + texto if texto.startswith(INICIO_DE_FORMULA) else texto


def _decimal(valor: float, casas: int = 2) -> str:
    return f"{valor:.{casas}f}".replace(".", ",")


def csv_em_partes(clientes: list[dict], por_parte: int = 500):
    """CSV que o Excel brasileiro abre direto, entregue aos pedaços.

    Na Vercel, resposta em streaming não entra no limite de 4,5 MB.
    """
    saida = io.StringIO()
    escritor = csv.writer(saida, delimiter=";")
    escritor.writerow(["Cliente", "Risco (%)", "Receita mensal", "Receita em risco",
                       "Furo principal", "Ação sugerida"])
    codificacao = "utf-8-sig"  # o BOM vai só no primeiro pedaço
    for posicao, c in enumerate(clientes, 1):
        escritor.writerow([
            _texto_seguro(c["cliente_id"]), _decimal(c["risco"] * 100, 1), _decimal(c["mrr"]),
            _decimal(c["mrr_em_risco"]), _texto_seguro(c["furo_principal"]),
            _texto_seguro(c["acao_sugerida"]),
        ])
        if posicao % por_parte == 0:
            yield saida.getvalue().encode(codificacao)
            codificacao = "utf-8"
            saida.seek(0)
            saida.truncate()
    if saida.tell():
        yield saida.getvalue().encode(codificacao)


def csv_clientes(clientes: list[dict]) -> bytes:
    """O mesmo CSV inteiro, para o botão de baixar do Streamlit."""
    return b"".join(csv_em_partes(clientes))
