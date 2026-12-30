"""Um cliente digitado em um formulário: risco e o que mudaria a previsão.

Usa o mesmo verificador dos arquivos e o mesmo cálculo da análise. Nada é guardado.
"""
import pandas as pd

from estanque.alertas import alertas_do_arquivo
from estanque.modelo import analisar_com
from estanque.regras import ERRO, Verificacao, colunas_de, verificar_tabela

# Os campos do formulário: os de um cliente atual, menos o código.
CAMPOS = [c for c in colunas_de(False) if c.nome != "cliente_id"]


def verificar_cliente(valores: dict[str, str]) -> Verificacao:
    """As mesmas regras da importação, para uma linha só. Inclui os alertas."""
    cabecalho = ["cliente_id", *(c.nome for c in CAMPOS)]
    linha = ["simulado", *(str(valores.get(c.nome, "")) for c in CAMPOS)]
    verificacao = verificar_tabela(cabecalho, [(2, linha)], False)
    verificacao.problemas += alertas_do_arquivo(verificacao, cabecalho)
    return verificacao


def _mudancas(c: pd.Series) -> list[tuple[str, dict]]:
    """Só o que se aplica a este cliente."""
    saida = []
    if c["onboarding_concluido"] == 0:
        saida.append(("Implantação concluída", {"onboarding_concluido": 1}))
    if c["faturas_atrasadas_90d"] > 0:
        saida.append(("Sem faturas atrasadas", {"faturas_atrasadas_90d": 0}))
    if c["chamados_abertos"] > 0:
        saida.append(("Sem chamados em aberto", {"chamados_abertos": 0}))
    if c["logins_30d"] < c["logins_30d_anteriores"]:
        saida.append(("Acessos de volta ao nível dos 30 dias anteriores",
                      {"logins_30d": c["logins_30d_anteriores"]}))
    if c["usuarios_ativos_30d"] < c["usuarios_contratados"]:
        saida.append(("Todas as licenças em uso", {"usuarios_ativos_30d": c["usuarios_contratados"]}))
    if c["nps"] < 9:  # sem nota, a comparação é falsa
        saida.append(("Nota de satisfação 9", {"nps": 9}))
    return saida


def simular(modelo: dict, verificacao: Verificacao) -> dict:
    """O risco do cliente verificado e o de cada mudança aplicada a ele."""
    if any(p.gravidade == ERRO for p in verificacao.problemas):
        raise ValueError("O cliente tem valores a corrigir.")
    cliente = verificacao.dados.iloc[0]
    mudancas = _mudancas(cliente)
    if len(mudancas) > 1:
        juntas = {campo: valor for _, m in mudancas for campo, valor in m.items()}
        mudancas.append(("Todas as mudanças acima juntas", juntas))

    linhas = []
    for posicao, (_, mudanca) in enumerate([("", {}), *mudancas]):
        linha = cliente.to_dict()
        linha.update(mudanca, cliente_id=str(posicao))
        linhas.append(linha)
    analise = analisar_com(modelo, pd.DataFrame(linhas)).set_index("cliente_id")

    atual = analise.loc["0"]
    cenarios = []
    for posicao, (titulo, _) in enumerate(mudancas, 1):
        risco = float(analise.loc[str(posicao), "risco"])
        cenarios.append({"titulo": titulo, "risco": risco, "diferenca": risco - float(atual["risco"])})
    return {
        "cliente": {nome: (None if pd.isna(valor) else valor) for nome, valor in cliente.to_dict().items()},
        "risco": float(atual["risco"]),
        "mrr_em_risco": float(atual["mrr_em_risco"]),
        "furo_principal": atual["furo_principal"],
        "acao_sugerida": atual["acao_sugerida"],
        "fatos": atual["fatos"],
        "cenarios": cenarios,
    }
