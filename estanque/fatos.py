"""Os fatos de cada cliente que aparecem como motivo do risco, e a frase de cada um.

Um fato é uma lista curta, [tipo, números...], para o relatório continuar cabendo na
resposta. Só entra o que está nos dados do cliente; nada aqui afirma a causa.
"""
import math

MAX_FATOS = 3


def _candidatos(c: dict) -> list[tuple[str, list, bool]]:
    """(variável do modelo, fato, se chama atenção mesmo fora do furo principal)."""
    agora, antes = round(c["logins_30d"]), round(c["logins_30d_anteriores"])
    ativos, contratados = round(c["usuarios_ativos_30d"]), round(c["usuarios_contratados"])
    abertos, chamados = round(c["chamados_abertos"]), round(c["chamados_90d"])
    faturas, funcionalidades = round(c["faturas_atrasadas_90d"]), round(c["funcionalidades_usadas"])
    nota = c["nps"]
    saida = []
    if agora < antes:
        queda = (antes - agora) * 100 // antes
        if queda >= 5:
            saida.append(("variacao_logins", ["acessos", antes, agora], queda >= 30))
    if ativos < contratados:
        saida.append(("uso_das_licencas", ["licencas", ativos, contratados], ativos * 2 <= contratados))
    if agora == 0 and antes == 0:
        saida.append(("logins_por_usuario", ["sem_acesso"], True))
    elif contratados > 0:
        saida.append(("logins_por_usuario", ["por_licenca", agora, contratados], False))
    saida.append(("funcionalidades_usadas", ["funcionalidades", funcionalidades], False))
    if c["onboarding_concluido"] == 0:
        saida.append(("onboarding_pendente", ["implantacao"], True))
    if abertos > 0:
        saida.append(("chamados_abertos", ["chamados_abertos", abertos], True))
    if chamados > 0:
        saida.append(("chamados_90d", ["chamados_90d", chamados], False))
    if faturas > 0:
        saida.append(("faturas_atrasadas_90d", ["faturas", faturas], True))
    if nota is None or math.isnan(nota):  # o modelo ainda pode pôr o cliente em Satisfação
        saida.append(("nps", ["sem_nota"], False))
    elif nota < 9:
        saida.append(("nps", ["nota", int(nota) if nota == int(nota) else round(nota, 1)], nota <= 6))
    return saida


def escolher(cliente: dict, pesos: dict, furo: str, furo_de: dict) -> list[list]:
    """Até três fatos. `pesos` diz quanto cada variável empurra o risco deste cliente.

    Primeiro o fato de maior peso no furo principal, depois os que chamam atenção
    sozinhos e, se sobrar lugar, outros do furo principal.
    """
    todos = sorted(_candidatos(cliente), key=lambda item: -pesos[item[0]])
    do_furo = [item for item in todos if furo_de[item[0]] == furo and pesos[item[0]] > 0]
    # "N acessos para M licenças" só quando não há nada mais direto sobre o uso.
    if len(do_furo) > 1:
        do_furo = [item for item in do_furo if item[1][0] != "por_licenca"]
    fila = do_furo[:1] + [item for item in todos if item[2]] + do_furo[1:]
    escolhidos = []
    for _, fato, _ in fila:
        if fato not in escolhidos:
            escolhidos.append(fato)
    return escolhidos[:MAX_FATOS]


def _n(valor) -> str:
    return f"{valor:,.0f}".replace(",", ".")


def _contar(valor, um: str, varios: str) -> str:
    return f"{_n(valor)} {um if valor == 1 else varios}"


def _queda(antes, agora) -> str:
    return (f"Os acessos caíram {(antes - agora) * 100 // antes}% "
            f"(de {_n(antes)} para {_n(agora)} em 30 dias)")


_FRASES = {
    "acessos": _queda,
    "licencas": lambda ativos, total: f"{_n(ativos)} de {_contar(total, 'licença', 'licenças')} em uso",
    "sem_acesso": lambda: "Nenhum acesso nos últimos 60 dias",
    "por_licenca": lambda acessos, total: (
        f"{_contar(acessos, 'acesso', 'acessos')} em 30 dias para {_contar(total, 'licença', 'licenças')}"),
    "funcionalidades": lambda n: ("Nenhuma funcionalidade usada" if n == 0
                                  else _contar(n, "funcionalidade usada", "funcionalidades usadas")),
    "implantacao": lambda: "Implantação não concluída",
    "chamados_abertos": lambda n: _contar(n, "chamado em aberto", "chamados em aberto"),
    "chamados_90d": lambda n: _contar(n, "chamado em 90 dias", "chamados em 90 dias"),
    "faturas": lambda n: _contar(n, "fatura atrasada em 90 dias", "faturas atrasadas em 90 dias"),
    "sem_nota": lambda: "Sem nota de satisfação",
    "nota": lambda nota: f"Nota de satisfação {str(nota).replace('.', ',')}, de 0 a 10",
}


def frases(fatos) -> list[str]:
    """As frases, na ordem guardada. Sem fatos (análises antigas), lista vazia."""
    return [_FRASES[tipo](*numeros) for tipo, *numeros in fatos or [] if tipo in _FRASES]
