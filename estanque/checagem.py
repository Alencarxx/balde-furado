"""Confere os arquivos inteiros: é o que a tela "Verificar arquivos" e a análise usam."""
from dataclasses import dataclass, field

from estanque.alertas import alertas_cruzados, alertas_do_arquivo
from estanque.modelo import MINIMO_POR_CLASSE, separar_no_tempo
from estanque.planilhas import Planilha, abrir_colado, abrir_planilha
from estanque.regras import (CONVERSOES, ERRO, Problema, Verificacao, colunas_de, problema,
                             verificar_tabela)

TITULOS = {"historico": "Histórico", "atuais": "Clientes atuais"}
MAX_GRUPOS = 40  # o que cabe na tela; a planilha marcada leva tudo
EXEMPLOS = 5


@dataclass
class Arquivo:
    chave: str  # "historico" ou "atuais"
    planilha: Planilha
    verificacao: Verificacao | None = None
    problemas: list[Problema] = field(default_factory=list)
    colado: bool = False  # veio de células coladas: a linha 1 é a primeira colada

    @property
    def titulo(self) -> str:
        return TITULOS[self.chave]

    @property
    def erros(self) -> list[Problema]:
        return [p for p in self.problemas if p.gravidade == ERRO]


@dataclass
class Checagem:
    arquivos: dict[str, Arquivo]

    @property
    def problemas(self) -> list[Problema]:
        return [p for a in self.arquivos.values() for p in a.problemas]

    @property
    def erros(self) -> list[Problema]:
        return [p for p in self.problemas if p.gravidade == ERRO]

    @property
    def aprovada(self) -> bool:
        """Os dois arquivos vieram e nada impede a análise."""
        return set(self.arquivos) == set(TITULOS) and not self.erros

    @property
    def conversoes(self) -> list[Problema]:
        """Valores que foram lidos de um jeito diferente do que estava escrito."""
        return [p for p in self.problemas if p.codigo in CONVERSOES]


def _mapa_valido(escolhas: dict, cabecalho: list[str], historico: bool) -> dict | None:
    """{coluna: (posição ou None, nome da coluna)} -> {coluna: posição}, ou None se não confere."""
    mapa = {}
    for coluna in (c.nome for c in colunas_de(historico)):
        if coluna not in escolhas:
            continue
        posicao, nome = escolhas[coluna]
        if posicao is not None and not (0 <= posicao < len(cabecalho) and cabecalho[posicao] == nome):
            return None
        mapa[coluna] = posicao
    return mapa


def checar_arquivo(chave: str, nome: str, conteudo: bytes | str, escolhas: dict | None = None) -> Arquivo:
    """`conteudo` em bytes é um arquivo; em str, células copiadas e coladas."""
    planilha = abrir_colado(conteudo) if isinstance(conteudo, str) else abrir_planilha(nome, conteudo)
    arquivo = Arquivo(chave, planilha, problemas=list(planilha.problemas),
                      colado=isinstance(conteudo, str))
    if planilha.legivel:
        historico = chave == "historico"
        mapa = _mapa_valido(escolhas or {}, planilha.cabecalho, historico)
        if mapa is None:
            arquivo.problemas.append(problema("correspondencia_ignorada"))
        arquivo.verificacao = verificar_tabela(
            planilha.cabecalho, planilha.linhas, historico, mapa, planilha.linha_cabecalho)
        arquivo.problemas += arquivo.verificacao.problemas
        arquivo.problemas += alertas_do_arquivo(arquivo.verificacao, planilha.cabecalho)
    for item in arquivo.problemas:
        item.arquivo = chave
    return arquivo


def checar(envios: dict[str, tuple[str, bytes | str] | None], escolhas: dict | None = None) -> Checagem:
    """`envios` é {"historico": (nome, conteúdo) ou None, "atuais": ...}."""
    escolhas = escolhas or {}
    arquivos = {chave: checar_arquivo(chave, *envios[chave], escolhas.get(chave))
                for chave in TITULOS if envios.get(chave)}
    h, a = arquivos.get("historico"), arquivos.get("atuais")
    if h and a and h.verificacao and a.verificacao:
        cruzados = alertas_cruzados(h.verificacao, a.verificacao, a.planilha.cabecalho)
        for item in cruzados:
            item.arquivo = "atuais"
        a.problemas += cruzados
    return Checagem(arquivos)


def agrupar(problemas: list[Problema], maximo: int = MAX_GRUPOS,
            exemplos: int = EXEMPLOS) -> tuple[list[dict], int]:
    """Junta os erros repetidos. Devolve os grupos e quantos ficaram de fora."""
    grupos = {}
    for p in sorted(problemas, key=lambda p: p.gravidade != ERRO):  # o que impede vem primeiro
        grupo = grupos.setdefault((p.gravidade, p.codigo, p.coluna), {
            "gravidade": p.gravidade, "codigo": p.codigo, "erro": p.erro, "correcao": p.correcao,
            "coluna": p.coluna, "total": 0, "exemplos": [],
        })
        grupo["total"] += 1
        if len(grupo["exemplos"]) < exemplos and (p.linha is not None or p.valor is not None):
            grupo["exemplos"].append({"linha": p.linha, "valor": p.valor})
    lista = list(grupos.values())
    return lista[:maximo], max(0, len(lista) - maximo)


def _n(numero: int) -> str:
    return f"{numero:,}".replace(",", ".")


def _prontidao_do_historico(arquivo: Arquivo) -> dict:
    dados = arquivo.verificacao.dados
    total = len(dados)
    if "cancelou" not in dados:
        return {"clientes": total, "cancelaram": None, "ficaram": None, "sem_resposta": None,
                "faltam_cancelaram": None, "faltam_ficaram": None}
    cancelaram, ficaram = int((dados["cancelou"] == 1).sum()), int((dados["cancelou"] == 0).sum())
    return {
        "clientes": total, "cancelaram": cancelaram, "ficaram": ficaram,
        "sem_resposta": total - cancelaram - ficaram,
        "faltam_cancelaram": max(0, MINIMO_POR_CLASSE - cancelaram),
        "faltam_ficaram": max(0, MINIMO_POR_CLASSE - ficaram),
    }


def _com_nota(arquivo) -> str:
    dados = arquivo.verificacao.dados
    notas = int(dados["nps"].count()) if "nps" in dados else 0
    onde = "no histórico" if arquivo.chave == "historico" else "nos clientes atuais"
    return f"{_n(notas)} de {_n(len(dados))} {onde}"


def prontidao(checagem: Checagem) -> dict:
    """Contagens e o que dá para entregar com o que há. Sem nota inventada."""
    h, a = (checagem.arquivos.get(c) for c in ("historico", "atuais"))
    h = h if h and h.verificacao else None
    a = a if a and a.verificacao else None
    historico = _prontidao_do_historico(h) if h else None
    saida = {"historico": historico,
             "atuais": {"clientes": len(a.verificacao.dados)} if a else None, "entregas": []}

    def entrega(titulo, situacao, explicacao):
        saida["entregas"].append({"titulo": titulo, "situacao": situacao, "explicacao": explicacao})

    if not h:
        falta = "Envie o arquivo do histórico." if "historico" not in checagem.arquivos \
            else "O histórico não pôde ser lido. Corrija o problema do arquivo."
        entrega("Diagnóstico do histórico", "nao", falta)
        entrega("Previsão por cliente, receita em risco e ação sugerida", "nao", falta)
        return saida

    if "atuais" not in checagem.arquivos:
        pendente = ("depois", "Envie também os clientes atuais: a análise usa os dois arquivos.")
    elif checagem.erros:
        pendente = ("depois", "Depois de corrigir o que impede a análise.")
    else:
        pendente = None

    entrega("Diagnóstico do histórico",
            *(pendente or ("sim", "Taxa de cancelamento, receita perdida e cancelamento por tempo de casa.")))

    previsao = "Previsão por cliente, receita em risco e ação sugerida"
    if historico["cancelaram"] is None:
        entrega(previsao, "nao", "Falta a coluna cancelou no histórico.")
        return saida
    faltas = []
    if historico["faltam_cancelaram"]:
        faltas.append(f"faltam {historico['faltam_cancelaram']} clientes que cancelaram "
                      f"(há {historico['cancelaram']} de {MINIMO_POR_CLASSE})")
    if historico["faltam_ficaram"]:
        faltas.append(f"faltam {historico['faltam_ficaram']} clientes que ficaram "
                      f"(há {historico['ficaram']} de {MINIMO_POR_CLASSE})")
    if faltas:
        entrega(previsao, "nao", "Para prever, " + " e ".join(faltas)
                + ". Sem isso, a análise traz só o diagnóstico: não aponta quem está em risco.")
        return saida
    entrega(previsao, *(pendente or ("sim", f"Há {_n(historico['cancelaram'])} cancelamentos e "
                                            f"{_n(historico['ficaram'])} clientes que ficaram.")))

    dados = h.verificacao.dados
    teste = "Teste da previsão em meses posteriores"
    sorteio = "A previsão será testada por sorteio, um teste menos exigente."
    if "data_foto" not in dados or dados["data_foto"].isna().any():
        entrega(teste, "nao", "Sem a data_foto preenchida em todas as linhas. " + sorteio)
    elif separar_no_tempo(dados, dados["cancelou"].fillna(0).astype(int)) is None:
        entrega(teste, "nao", "As datas não deixam cancelamentos suficientes antes e depois. " + sorteio)
    else:
        entrega(teste, *(pendente or ("sim", "As datas permitem treinar no passado e testar depois.")))

    com_tipo = 0
    if "tipo_cancelamento" in dados:
        com_tipo = int(dados.loc[dados["cancelou"] == 1, "tipo_cancelamento"].count())
    entrega("Cancelamentos por falta de pagamento separados das desistências",
            *((pendente or ("sim", f"{_n(com_tipo)} de {_n(historico['cancelaram'])} "
                                   "cancelamentos têm o tipo."))
              if com_tipo else ("nao", "Sem tipo_cancelamento, os dois aparecem juntos.")))

    notas = " e ".join(_com_nota(x) for x in (h, a) if x)
    com_alguma = any("nps" in x.verificacao.dados and x.verificacao.dados["nps"].count()
                     for x in (h, a) if x)
    entrega("Satisfação (nps) como sinal de risco",
            *((pendente or ("sim", f"Têm nota: {notas}.")) if com_alguma
              else ("nao", "Ninguém tem nota: a satisfação não entra como sinal.")))
    return saida
