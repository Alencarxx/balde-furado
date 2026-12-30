"""Formatos usados pelas páginas e pela demonstração do Streamlit. Não importe FastAPI aqui."""
import csv
import io

from estanque.fatos import frases

INICIO_DE_FORMULA = ("=", "+", "-", "@", "\t", "\r")

# A Vercel limita cada resposta a 4,5 MB. Com estes tetos, a lista de clientes
# fica abaixo do limite mesmo com códigos longos cheios de caracteres escapados.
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


SINAIS = {
    "Baixo uso": "O padrão de uso do produto",
    "Implantação": "O andamento da implantação",
    "Suporte": "O histórico de chamados",
    "Pagamento": "O histórico de atrasos nas faturas",
    "Satisfação": "A avaliação de satisfação",
}


def motivo(c: dict) -> str:
    """Até três fatos do cliente. Análises antigas não os têm e ficam com o texto geral."""
    fatos = frases(c.get("fatos"))
    if fatos:
        return ". ".join(fatos) + "."
    if c.get("motivo"):
        return str(c["motivo"])[:200]
    campos = {
        "Baixo uso": ("logins_30d", "Acessos nos últimos 30 dias"),
        "Suporte": ("chamados_abertos", "Chamados em aberto"),
        "Pagamento": ("faturas_atrasadas_90d", "Faturas atrasadas nos últimos 90 dias"),
        "Satisfação": ("nps", "Nota de satisfação"),
    }
    if c["furo_principal"] in campos:
        campo, rotulo = campos[c["furo_principal"]]
        if c.get(campo) is not None:
            return f"{rotulo} deste cliente: {inteiro(c[campo])}."
    if c["furo_principal"] == "Implantação" and c.get("onboarding_concluido") == 0:
        return "O cliente ainda não concluiu a implantação."
    sinal = SINAIS.get(c["furo_principal"])
    inicio = f"{sinal} é o principal sinal de risco" if sinal else "Não há um sinal predominante"
    return f"{inicio} para a previsão de {porcento1(c['risco'])} de cancelamento."


def contexto_do_relatorio(relatorio: dict) -> dict:
    """O que painel.html e clientes.html usam, além do próprio relatório."""
    previsao = relatorio["previsao"]
    clientes = previsao["clientes"] if previsao else []
    return {
        "motivo": motivo,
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


def csv_em_partes(clientes: list[dict], por_parte: int = 500, *, situacoes=None):
    """CSV que o Excel brasileiro abre direto, entregue aos pedaços.

    Na Vercel, resposta em streaming não entra no limite de 4,5 MB.
    """
    situacoes = situacoes or {}
    saida = io.StringIO()
    escritor = csv.writer(saida, delimiter=";")
    escritor.writerow(["Cliente", "Risco (%)", "Receita mensal", "Receita em risco",
                       "Furo principal", "Motivo", "Ação sugerida", "Situação"])
    codificacao = "utf-8-sig"  # o BOM vai só no primeiro pedaço
    for posicao, c in enumerate(clientes, 1):
        escritor.writerow([
            _texto_seguro(c["cliente_id"]), _decimal(c["risco"] * 100, 1), _decimal(c["mrr"]),
            _decimal(c["mrr_em_risco"]), _texto_seguro(c["furo_principal"]), _texto_seguro(motivo(c)),
            _texto_seguro(c["acao_sugerida"]), situacoes.get(str(c["cliente_id"]), "nenhuma"),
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
