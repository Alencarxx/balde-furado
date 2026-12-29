"""Alertas de qualidade: nada aqui impede a análise.

Cada um aponta algo que passaria sem erro e pode distorcer o resultado. Só entram
os que têm uma explicação concreta; o texto está em estanque/regras.py.
"""
import re
from collections import Counter

from estanque.regras import Problema, Verificacao, problema

MUITAS_VEZES = 50  # "fora do padrão": este tanto acima do valor do meio da coluna
COM_OUTLIER = ("mrr", "usuarios_contratados", "logins_30d", "logins_30d_anteriores")


def _numero(valor) -> str:
    return f"{valor:.2f}".rstrip("0").rstrip(".").replace(".", ",")


class _Tabela:
    def __init__(self, verificacao: Verificacao, cabecalho: list[str]):
        self.dados = verificacao.dados
        self.posicoes = {c.coluna: c.posicao for c in verificacao.colunas if c.posicao is not None}
        self.cabecalho = cabecalho

    def tem(self, *colunas) -> bool:
        return all(c in self.dados for c in colunas)

    def aviso(self, codigo, coluna, linha=None, **extra) -> Problema:
        posicao = self.posicoes[coluna]
        return problema(codigo, linha=linha, posicao=posicao,
                        coluna=self.cabecalho[posicao] or coluna, **extra)


def alertas_do_arquivo(verificacao: Verificacao, cabecalho: list[str]) -> list[Problema]:
    t = _Tabela(verificacao, cabecalho)
    d, saida = t.dados, []

    if t.tem("usuarios_ativos_30d", "usuarios_contratados"):
        for linha, ativos, total in d[["usuarios_ativos_30d", "usuarios_contratados"]].itertuples(name=None):
            if ativos > total:
                saida.append(t.aviso("ativos_acima", "usuarios_ativos_30d", linha,
                                     valor=f"{_numero(ativos)} ativos, {_numero(total)} contratados"))
    if t.tem("chamados_abertos", "chamados_90d"):
        for linha, abertos, criados in d[["chamados_abertos", "chamados_90d"]].itertuples(name=None):
            if abertos > criados:
                saida.append(t.aviso("abertos_acima", "chamados_abertos", linha,
                                     valor=f"{_numero(abertos)} em aberto, {_numero(criados)} em 90 dias"))
    if t.tem("mrr"):
        saiu = d["cancelou"] == 1 if t.tem("cancelou") else d["mrr"] != d["mrr"]
        for linha in d.index[d["mrr"] == 0]:
            saida.append(t.aviso("mrr_zero_cancelado" if saiu[linha] else "mrr_zero", "mrr",
                                 linha, valor="0"))

    for coluna in COM_OUTLIER:
        if not t.tem(coluna) or d[coluna].count() < 20:
            continue
        serie = d[coluna]
        meio = serie[serie > 0].median()
        if meio >= 1:
            for linha, valor in serie[serie > MUITAS_VEZES * meio].items():
                saida.append(t.aviso("fora_do_padrao", coluna, linha,
                                     valor=f"{_numero(valor)} (o do meio é {_numero(meio)})"))

    if t.tem("nps") and len(d) >= 10 and d["nps"].isna().mean() >= 0.9:
        saida.append(t.aviso("nps_quase_vazio", "nps", numero=int(100 * d["nps"].isna().mean())))
    for coluna in d.columns:
        if coluna in ("cliente_id", "cancelou", "data_foto", "tipo_cancelamento"):
            continue
        if d[coluna].count() >= 20 and d[coluna].nunique() == 1 and (coluna == "nps" or d[coluna].notna().all()):
            saida.append(t.aviso("coluna_constante", coluna, valor=_numero(d[coluna].dropna().iloc[0])))

    if t.tem("cancelou", "tipo_cancelamento"):
        ficou = (d["cancelou"] == 0) & d["tipo_cancelamento"].notna()
        for linha, tipo in d.loc[ficou, "tipo_cancelamento"].items():
            saida.append(t.aviso("tipo_sem_cancelamento", "tipo_cancelamento", linha, valor=tipo))
    return saida


def _formato(codigo: str) -> str:
    if "@" in codigo:
        return "e-mail"
    letras, digitos = any(c.isalpha() for c in codigo), any(c.isdigit() for c in codigo)
    if letras and digitos:
        return "letras e números"
    return "só números" if digitos else "só letras"


def _predominante(codigos: list[str]) -> str | None:
    """O formato de pelo menos 80% dos códigos."""
    formato, quantos = Counter(map(_formato, codigos)).most_common(1)[0]
    return formato if quantos >= 0.8 * len(codigos) else None


def _zeros_perdidos(com_zeros: list[str], sem_zeros: list[str]) -> bool:
    """Um arquivo tem "00012" e o outro "12": o Excel costuma apagar os zeros."""
    if not all(re.fullmatch(r"\d+", c) for c in com_zeros + sem_zeros):
        return False
    padronizados = sum(c.startswith("0") for c in com_zeros) >= 0.5 * len(com_zeros)
    largura = Counter(map(len, com_zeros)).most_common(1)[0][0]
    return (padronizados and not any(c.startswith("0") for c in sem_zeros)
            and sum(len(c) < largura for c in sem_zeros) >= 0.5 * len(sem_zeros))


def alertas_cruzados(historico: Verificacao, atuais: Verificacao,
                     cabecalho_atuais: list[str]) -> list[Problema]:
    """O que só aparece olhando os dois arquivos. Os avisos vão para o de clientes atuais."""
    if "cliente_id" not in historico.dados or "cliente_id" not in atuais.dados:
        return []
    antigos = list(historico.dados["cliente_id"].dropna())
    novos = list(atuais.dados["cliente_id"].dropna())
    if not antigos or not novos:
        return []
    t, saida = _Tabela(atuais, cabecalho_atuais), []

    a, n = _predominante(antigos), _predominante(novos)
    if (a and n and a != n) or _zeros_perdidos(antigos, novos) or _zeros_perdidos(novos, antigos):
        saida.append(t.aviso("codigos_diferentes", "cliente_id", historico=antigos[0], atuais=novos[0]))

    if "cancelou" in historico.dados:
        sairam = set(historico.dados.loc[historico.dados["cancelou"] == 1, "cliente_id"].dropna())
        for linha, codigo in atuais.dados["cliente_id"].dropna().items():
            if codigo in sairam:
                saida.append(t.aviso("cancelado_ativo", "cliente_id", linha, valor=codigo))
    return saida
