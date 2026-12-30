"""Fonte única das regras dos dados.

O verificador de arquivos, a importação, a API e a demonstração passam por
`verificar_tabela`: o que um aprova, os outros aceitam. Para mudar uma regra,
mude aqui.
"""
import math
import numbers
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

JANELA_DIAS = 60
MAX_CODIGO = 64
MAX_VALOR = 1e12  # acima disto, somar as receitas já perde o sentido
ERRO, ATENCAO = "erro", "atencao"


@dataclass(frozen=True)
class Coluna:
    nome: str
    tipo: str  # codigo, numero, nota, simnao, data ou tipo
    significado: str
    exemplo: object
    sinonimos: tuple[str, ...] = ()
    obrigatoria: bool = True
    so_historico: bool = False
    pode_vazio: bool = False


def _sinonimos(texto: str) -> tuple[str, ...]:
    return tuple(texto.split())


COLUNAS = {c.nome: c for c in [
    Coluna("cliente_id", "codigo", "Código único do cliente, sem dados pessoais", "C0001", _sinonimos(
        "id_cliente id_do_cliente codigo_cliente codigo_do_cliente cod_cliente customer_id client_id "
        "account_id id_conta id_da_conta codigo id conta cliente")),
    Coluna("meses_de_casa", "numero", "Meses desde a contratação até a foto", 12, _sinonimos(
        "meses_casa tempo_de_casa tempo_de_casa_meses meses_de_contrato meses_como_cliente "
        "tempo_como_cliente tenure tenure_months meses")),
    Coluna("mrr", "numero", "Receita recorrente mensal em reais na data da foto", 399.90, _sinonimos(
        "receita_mensal receita_recorrente_mensal valor_mensal mensalidade valor_da_mensalidade "
        "monthly_revenue receita")),
    Coluna("usuarios_contratados", "numero", "Licenças contratadas", 10, _sinonimos(
        "licencas_contratadas usuarios_licenciados numero_de_licencas qtd_usuarios_contratados "
        "licencas assentos seats usuarios_no_plano")),
    Coluna("usuarios_ativos_30d", "numero", "Usuários distintos ativos nos últimos 30 dias", 7, _sinonimos(
        "usuarios_ativos_30_dias usuarios_ativos_ultimos_30_dias usuarios_ativos_no_mes usuarios_ativos "
        "ativos_30d active_users")),
    Coluna("logins_30d", "numero", "Total de acessos nos últimos 30 dias", 80, _sinonimos(
        "logins_30_dias logins_ultimos_30_dias acessos_30d acessos_30_dias acessos_ultimos_30_dias "
        "logins acessos")),
    Coluna("logins_30d_anteriores", "numero", "Total de acessos nos 30 dias anteriores a esses", 95,
           _sinonimos("logins_30_dias_anteriores acessos_30_dias_anteriores logins_periodo_anterior "
                      "logins_mes_anterior acessos_mes_anterior logins_anteriores acessos_anteriores")),
    Coluna("funcionalidades_usadas", "numero", "Funcionalidades distintas usadas até a foto", 4, _sinonimos(
        "qtd_funcionalidades recursos_usados features_usadas modulos_usados funcionalidades features")),
    Coluna("onboarding_concluido", "simnao", "Implantação concluída até a foto (1 = sim, 0 = não)", 1,
           _sinonimos("onboarding_completo implantacao_concluida onboarding_ok onboarding implantacao "
                      "implantado")),
    Coluna("chamados_90d", "numero", "Chamados criados nos últimos 90 dias", 3, _sinonimos(
        "chamados_90_dias chamados_ultimos_90_dias tickets_90d atendimentos_90d chamados tickets")),
    Coluna("chamados_abertos", "numero", "Chamados ainda em aberto na data da foto", 1, _sinonimos(
        "chamados_em_aberto tickets_abertos tickets_em_aberto chamados_pendentes")),
    Coluna("faturas_atrasadas_90d", "numero", "Faturas que atrasaram nos últimos 90 dias", 0, _sinonimos(
        "faturas_atrasadas_90_dias faturas_atrasadas faturas_em_atraso pagamentos_atrasados "
        "boletos_atrasados atrasos")),
    Coluna("nps", "nota", "Nota individual de 0 a 10. Sem resposta, deixe em branco.", 8, _sinonimos(
        "nota_nps nps_score nota_de_satisfacao satisfacao avaliacao nota"), pode_vazio=True),
    Coluna("cancelou", "simnao", "Cancelou nos 60 dias após a foto (1 = sim, 0 = não)", 1, _sinonimos(
        "cancelado cancelou_em_60_dias churn churned saiu cancelamento"), so_historico=True),
    Coluna("data_foto", "data", "Data da foto, há pelo menos 60 dias. Se usar, preencha todas.",
           "01/01/2025", _sinonimos("data_da_foto data_de_referencia data_referencia data_base "
                                    "snapshot_date referencia data"),
           obrigatoria=False, so_historico=True),
    Coluna("tipo_cancelamento", "tipo", "voluntario, involuntario ou vazio", "voluntario", _sinonimos(
        "tipo_de_cancelamento tipo_churn churn_type"),
        obrigatoria=False, so_historico=True, pode_vazio=True),
]}
NUMERICAS = [c.nome for c in COLUNAS.values() if c.tipo in ("numero", "nota")
             or c.nome == "onboarding_concluido"]
PODE_FALTAR = {c.nome for c in COLUNAS.values() if c.pode_vazio}


def colunas_de(historico: bool) -> list[Coluna]:
    return [c for c in COLUNAS.values() if historico or not c.so_historico]


# código: (gravidade, o que está errado, como corrigir, frase completa)
REGRAS = {
    "formato_extensao": (ERRO, "Formato não aceito",
                         "Salve como Excel (.xlsx) ou CSV e envie de novo.",
                         "Envie um arquivo CSV (.csv) ou Excel (.xlsx)."),
    "formato_trocado": (ERRO, "O conteúdo não combina com o nome do arquivo",
                        "No Excel, use “Salvar como” e escolha .xlsx ou CSV. Não renomeie o arquivo à mão.",
                        "Não consegui abrir o arquivo {ext}: {motivo}."),
    "arquivo_vazio": (ERRO, "Arquivo vazio", "Exporte a planilha de novo e confira se ela tem linhas.",
                      "O arquivo está vazio."),
    "arquivo_ilegivel": (ERRO, "Não foi possível abrir o arquivo",
                         "Abra no Excel, salve uma cópia nova e envie a cópia.",
                         "Não consegui abrir o arquivo {ext}. Confira se está íntegro."),
    "csv_aspas": (ERRO, "Aspas mal fechadas", "Corrija as aspas perto desta linha ou salve como .xlsx.",
                  "Não consegui ler o CSV: há aspas mal fechadas perto da linha {numero}."),
    "zip_grande": (ERRO, "Planilha grande demais por dentro", "Copie só os dados para uma planilha nova.",
                   "A planilha descompactada ultrapassa 200 MB."),
    "limite_linhas": (ERRO, "Linhas demais", "Divida o arquivo ou envie uma amostra menor.",
                      "O limite é de {numero} linhas de dados por planilha."),
    "limite_colunas": (ERRO, "Colunas demais", "Deixe só as colunas do modelo.",
                       "O limite é de {numero} colunas por planilha."),
    "colado_sem_colunas": (ERRO, "O texto colado não tem colunas",
                           "Selecione as células na planilha, com a linha do cabeçalho, copie e cole aqui. "
                           "Texto separado por ponto e vírgula deve ir como arquivo CSV.",
                           "O texto colado não tem colunas separadas por tabulação."),
    "colado_aspas": (ERRO, "Aspas mal fechadas", "Corrija as aspas perto desta linha e copie de novo.",
                     "Há aspas mal fechadas perto da linha {numero} do texto colado."),
    "colado_ilegivel": (ERRO, "Não foi possível ler o texto colado",
                        "Copie as células direto da planilha e cole de novo.",
                        "Não consegui ler o texto colado."),
    "sem_abas": (ERRO, "Nenhuma aba de dados", "Coloque os clientes em uma aba da planilha.",
                 "A planilha não tem abas de dados."),
    "aba_vazia": (ERRO, "A primeira aba está vazia", "Coloque os clientes na primeira aba.",
                  "A primeira aba da planilha está vazia."),
    "aba_errada": (ERRO, "Os dados estão em outra aba",
                   "No Excel, arraste a aba “{aba}” para a primeira posição e salve.",
                   "Os dados parecem estar na aba '{aba}', mas o Estanque lê só a primeira aba."),
    "sem_clientes": (ERRO, "Nenhum cliente abaixo do cabeçalho", "Acrescente uma linha por cliente.",
                     "O arquivo não tem clientes."),
    "cabecalho_deslocado": (ATENCAO, "O cabeçalho não está na primeira linha",
                            "As linhas acima dele foram ignoradas. Se forem só um título, pode deixar.",
                            "O cabeçalho está na linha {numero}; as linhas acima foram ignoradas."),
    "dados_acima": (ERRO, "Há linhas preenchidas acima do cabeçalho",
                    "Deixe o cabeçalho na primeira linha e os clientes abaixo dele.",
                    "Há dados acima do cabeçalho, que está na linha {numero}."),
    "sem_cabecalho": (ERRO, "Valor em coluna sem cabeçalho",
                      "Apague o valor ou dê um nome à coluna na linha do cabeçalho.",
                      "Há dados em colunas sem cabeçalho na primeira aba."),
    "coluna_faltando": (ERRO, "Falta a coluna", "Acrescente a coluna, como no modelo.",
                        "Faltam as colunas: {nomes}"),
    "coluna_repetida": (ERRO, "Coluna repetida no cabeçalho", "Deixe uma só, ou escolha qual usar.",
                        "Há nomes de colunas repetidos no cabeçalho."),
    "coluna_usada_duas_vezes": (ERRO, "A mesma coluna foi escolhida duas vezes",
                                "Escolha uma coluna diferente para cada item.",
                                "A coluna '{coluna}' foi escolhida duas vezes."),
    "correspondencia_ignorada": (ATENCAO, "A escolha de colunas não vale para este arquivo",
                                 "O arquivo mudou. Confira as colunas de novo.",
                                 "A escolha de colunas não combina com este arquivo e foi ignorada."),
    "coluna_nao_usada": (ATENCAO, "Coluna com outro nome, ainda não usada",
                         "Se ela for '{nome}', escolha-a na correspondência de colunas.",
                         "A coluna '{coluna}' parece ser '{nome}', mas não está sendo usada."),
    "coluna_sobrando": (ATENCAO, "Coluna que o Estanque não usa",
                        "Pode deixar, mas o melhor é enviar só as colunas do modelo.",
                        "A coluna '{coluna}' não é usada."),
    "dado_pessoal": (ATENCAO, "A coluna parece ter dado pessoal ({motivo})",
                     "O Estanque não usa essa coluna e não a guarda. Apague-a antes de enviar.",
                     "A coluna '{coluna}' parece ter dado pessoal ({motivo})."),
    "codigo_pessoal": (ATENCAO, "O código do cliente parece dado pessoal ({motivo})",
                       "Troque por um código interno: o código fica salvo no resultado da análise.",
                       "A coluna '{coluna}' parece ter dado pessoal ({motivo})."),
    "codigo_vazio": (ERRO, "Linha sem código de cliente", "Dê um código único a este cliente.",
                     "Há linhas sem cliente_id."),
    "codigo_repetido": (ERRO, "Código de cliente repetido",
                        "Use uma linha por cliente. Junte as linhas ou corrija o código.",
                        "Há cliente_id repetido. Use uma linha por cliente."),
    "codigo_longo": (ERRO, "Código com mais de 64 caracteres", "Use um código curto, como C0001.",
                     "Use códigos em cliente_id com até 64 caracteres."),
    "vazio": (ERRO, "Célula vazia",
              "Preencha. Em contagens sem ocorrência, escreva 0. Se era uma fórmula, cole como valor.",
              "Coluna '{coluna}' tem valores vazios."),
    "nao_numero": (ERRO, "Texto onde deveria ser número",
                   "Escreva só o número, como 10 ou 399,90, sem letras nem símbolos.",
                   "Coluna '{coluna}': valor não numérico '{valor}'."),
    "erro_excel": (ERRO, "A célula mostra um erro de fórmula do Excel",
                   "Corrija a fórmula ou escreva o número.",
                   "Coluna '{coluna}': valor não numérico '{valor}'."),
    "data_em_numero": (ERRO, "Data onde deveria ser número",
                       "Mude o formato da célula para Número e escreva o valor.",
                       "Coluna '{coluna}': valor não numérico '{valor}'."),
    "negativo": (ERRO, "Número negativo", "Use zero ou um número positivo.",
                 "Coluna '{coluna}' tem valores negativos."),
    "grande_demais": (ERRO, "Número grande demais", "Confira a escala do número.",
                      "Coluna '{coluna}': o número '{valor}' é grande demais."),
    "nota_fora": (ERRO, "Nota fora de 0 a 10", "Use a nota do cliente, de 0 a 10, ou deixe em branco.",
                  "A coluna 'nps' deve ter a nota do cliente, de 0 a 10."),
    "simnao_fora": (ERRO, "Deveria ser 0 ou 1", "Escreva 1 para sim e 0 para não.",
                    "A coluna '{coluna}' deve ter só 0 ou 1."),
    "resultado_invalido": (ERRO, "Deveria ser 0, 1 ou ficar em branco",
                           "Escreva 1 para quem cancelou, 0 para quem ficou.",
                           "A coluna 'cancelou' deve ter só 0, 1 ou ficar em branco."),
    "data_invalida": (ERRO, "Data que não dá para ler",
                      "Escreva como 31/12/2025. Preencha todas as linhas ou remova a coluna.",
                      "A coluna 'data_foto' deve ter datas como 31/12/2025, sem vazios."),
    "data_recente": (ERRO, "Foto com menos de 60 dias",
                     "Use fotos até {limite}. Depois disso ainda não dá para saber quem cancelou.",
                     "Há fotos com menos de 60 dias no histórico: ainda não dá para saber se esses "
                     "clientes vão cancelar."),
    "tipo_invalido": (ERRO, "Tipo de cancelamento desconhecido",
                      "Escreva voluntario, involuntario ou deixe em branco.",
                      "'tipo_cancelamento' deve ser voluntario, involuntario ou vazio."),
    # Conversões: o valor é aceito, mas a pessoa precisa saber como foi lido.
    "moeda": (ATENCAO, "Valor com “R$” foi lido como número",
              "Confira um exemplo. Para evitar dúvida, deixe só o número.",
              "Valores com R$ foram lidos como número."),
    "simnao_texto": (ATENCAO, "Texto lido como 0 ou 1 (sim = 1, não = 0)",
                     "Confira um exemplo. O modelo usa 1 para sim e 0 para não.",
                     "Valores como sim/não foram lidos como 1/0."),
    "ponto_ambiguo": (ATENCAO, "Ponto lido como separador de decimais (1.200 virou 1,2)",
                      "Se o número é mil e duzentos, escreva 1200 ou 1.200,00.",
                      "Há números com ponto que foram lidos como decimais."),
    # Alertas de qualidade (ver estanque/alertas.py).
    "ativos_acima": (ATENCAO, "Mais usuários ativos que licenças contratadas",
                     "Confira se os dois números contam a mesma coisa, na mesma data.",
                     "Há clientes com mais usuários ativos que contratados."),
    "abertos_acima": (ATENCAO, "Mais chamados em aberto que criados em 90 dias",
                      "Pode ser chamado antigo ainda aberto. Se não for, as colunas podem estar trocadas.",
                      "Há clientes com mais chamados abertos que os criados em 90 dias."),
    "mrr_zero": (ATENCAO, "Receita mensal zero",
                 "Confirme se é plano gratuito. Esse cliente não soma receita em risco.",
                 "Há clientes com receita mensal zero."),
    "mrr_zero_cancelado": (ATENCAO, "Cancelou e está com receita zero",
                           "Use a receita de antes da saída. Zerar revela o resultado ao modelo.",
                           "Há clientes que cancelaram com receita mensal zero."),
    "fora_do_padrao": (ATENCAO, "Valor mais de 50 vezes o do meio da coluna",
                       "Confira se não sobrou um dígito ou se a unidade está certa.",
                       "Há valores muito acima do padrão."),
    "nps_quase_vazio": (ATENCAO, "Quase ninguém tem nota de satisfação",
                        "A análise funciona, mas a satisfação pouco ajuda a explicar o risco.",
                        "A coluna 'nps' está em branco em {numero}% das linhas."),
    "coluna_constante": (ATENCAO, "Todas as linhas têm o mesmo valor",
                         "A coluna não ajuda a diferenciar clientes. Confira se a exportação a preencheu.",
                         "A coluna '{coluna}' tem sempre o mesmo valor."),
    "tipo_sem_cancelamento": (ATENCAO, "Tipo de cancelamento em quem ficou",
                              "Deixe o tipo em branco, ou corrija a coluna cancelou.",
                              "Há tipo de cancelamento em clientes que ficaram."),
    "codigos_diferentes": (ATENCAO, "Códigos com formatos diferentes nos dois arquivos",
                           "Use o mesmo código de cliente nos dois. Histórico: {historico}. Atuais: {atuais}.",
                           "Os códigos do histórico e dos clientes atuais têm formatos diferentes."),
    "cancelado_ativo": (ATENCAO, "Aparece como cancelado no histórico e também como ativo",
                        "Se o cliente voltou, tudo bem. Se não, retire-o dos clientes atuais.",
                        "Há clientes cancelados no histórico que estão na lista de atuais."),
}
# Estes mudam o que foi lido: a análise pede confirmação antes de seguir.
CONVERSOES = {"moeda", "simnao_texto", "ponto_ambiguo", "cabecalho_deslocado"}


@dataclass
class Problema:
    codigo: str
    gravidade: str
    erro: str
    correcao: str
    frase: str
    linha: int | None = None  # como o Excel numera
    coluna: str | None = None  # como está no arquivo
    valor: str | None = None
    posicao: int | None = None  # coluna da planilha, a partir de 0
    arquivo: str = ""


class ErroNosDados(ValueError):
    """Problema no arquivo que o usuário consegue corrigir."""

    def __init__(self, mensagem: str, problemas=()):
        super().__init__(mensagem)
        self.problemas = list(problemas)


def problema(codigo: str, *, linha=None, coluna=None, valor=None, posicao=None, **extra) -> Problema:
    gravidade, erro, correcao, frase = REGRAS[codigo]
    dados = {"coluna": coluna, "valor": None if valor is None else encurtar(valor), **extra}
    return Problema(codigo, gravidade, erro.format(**dados), correcao.format(**dados),
                    frase.format(**dados), linha, coluna, dados["valor"], posicao)


def encurtar(valor, limite: int = 60) -> str:
    texto = str(valor)
    return texto if len(texto) <= limite else texto[:limite - 1] + "…"


def falhar(problemas: list[Problema]) -> None:
    """Lança o primeiro problema que impede a análise, se houver, levando a lista toda."""
    erros = [p for p in problemas if p.gravidade == ERRO]
    if erros:
        raise ErroNosDados(erros[0].frase, erros)


# Valores de uma célula

_VAZIOS = {"", "na", "n/a", "nan", "-nan", "null", "none", "<na>", "#na"}
_ERROS_EXCEL = {"#n/a", "#div/0!", "#value!", "#valor!", "#ref!", "#nome?", "#name?", "#num!", "#núm!",
                "#nulo!", "#null!"}
_SIM = {"sim", "s", "verdadeiro", "true", "yes"}
_NAO = {"não", "nao", "n", "falso", "false", "no"}
_SIMPLES = re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?")
_BRASILEIRO = re.compile(r"[+-]?(\d{1,3}(\.\d{3})+|\d*),\d*")
_MILHAR = re.compile(r"[+-]?[1-9]\d{0,2}(\.\d{3})+")
_AMBIGUO = re.compile(r"[+-]?[1-9]\d{0,2}\.\d{3}")
_MOEDA = re.compile(r"([+-]?)\s*r\$\s*", re.I)
# A maioria das células: até duas casas, sem sinal nem milhar. Não há o que interpretar.
_LIMPO = re.compile(r"[0-9]{1,12}([.,][0-9]{1,2})?")


def texto_de(valor) -> str | None:
    """O conteúdo de uma célula como texto, ou None se estiver vazia."""
    if type(valor) is str:  # o caso comum, sem passar pelas outras perguntas
        texto = valor.strip()
        return None if texto.lower() in _VAZIOS else texto
    if valor is None or valor is pd.NA or valor is pd.NaT:
        return None
    if isinstance(valor, (datetime, date)):
        return valor.strftime("%d/%m/%Y")
    if isinstance(valor, (float, np.floating)):
        if math.isnan(valor):
            return None
        if float(valor).is_integer() and abs(valor) < 1e15:
            return str(int(valor))  # o código 123 não vira "123.0"
    texto = str(valor).strip()
    return None if texto.lower() in _VAZIOS else texto


def ler_numero(valor, moeda: bool = False) -> tuple[float | None, str | None]:
    """(número, código da regra). Aceita 1.234,56 e 1234.56; com `moeda`, também R$ 1.200,00."""
    if isinstance(valor, (bool, np.bool_)):
        return None, "nao_numero"
    if isinstance(valor, numbers.Real):
        numero = float(valor)
        return (numero, None) if math.isfinite(numero) else (None, "grande_demais")
    texto = str(valor).strip()
    if texto.lower() in _ERROS_EXCEL:
        return None, "erro_excel"
    if re.fullmatch(r"\d{1,2}/\d{1,2}/\d{2,4}", texto):
        return None, "data_em_numero"
    aviso = None
    if moeda and (achado := _MOEDA.match(texto)):
        texto = (achado[1] + texto[achado.end():]).replace("\xa0", "").replace(" ", "")
        aviso = "moeda"
        if _MILHAR.fullmatch(texto):
            texto = texto.replace(".", "")
    if "," in texto:
        if not (_BRASILEIRO.fullmatch(texto) and any(c.isdigit() for c in texto)):
            return None, "nao_numero"
        texto = texto.replace(".", "").replace(",", ".")
    elif not _SIMPLES.fullmatch(texto):
        return None, "nao_numero"
    elif aviso is None and _AMBIGUO.fullmatch(texto):
        aviso = "ponto_ambiguo"
    numero = float(texto)
    return (numero, aviso) if math.isfinite(numero) else (None, "grande_demais")


def ler_simnao(valor) -> tuple[float | None, str | None]:
    if isinstance(valor, (bool, np.bool_)):
        return float(valor), "simnao_texto"
    texto = str(valor).strip().lower()
    if texto in _SIM or texto in _NAO:
        return float(texto in _SIM), "simnao_texto"
    numero, _ = ler_numero(valor)
    return (numero, None) if numero in (0, 1) else (None, "simnao_fora")


def ler_data(valor) -> date | None:
    """Aceita 31/12/2025, 2025-12-31 e datas do Excel."""
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    for formato in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(valor).strip(), formato).date()
        except ValueError:
            pass
    return None


def sem_acentos(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c))


# Correspondência de colunas

def normalizar(nome) -> str:
    """"MRR (R$)" -> "mrr"; "Usuários Ativos 30d" -> "usuarios_ativos_30d"."""
    texto = sem_acentos(str(nome).strip().lower())
    texto = re.sub(r"\((r\$|reais|0 ?a ?10|0-10|sim/nao|0/1|1/0)\)", " ", texto)
    return re.sub(r"[^a-z0-9]+", "_", texto).strip("_")


NOMES_CONHECIDOS = {n for c in COLUNAS.values() for n in (c.nome, *c.sinonimos)}


@dataclass
class Correspondencia:
    coluna: str  # nome esperado pelo Estanque
    obrigatoria: bool
    posicao: int | None = None  # coluna da planilha em uso
    como: str | None = None  # "mesmo nome" ou "escolhida por você"
    sugestao: int | None = None
    motivo_sugestao: str | None = None


def corresponder(cabecalho: list[str], linhas, historico: bool,
                 mapa: dict[str, int | None] | None = None) -> list[Correspondencia]:
    """Só o mesmo nome (sem contar maiúsculas e espaços nas pontas) é usado sozinho.

    Todo o resto é sugestão: só vale depois que a pessoa escolhe (`mapa`).
    """
    mapa = mapa or {}
    usadas = {p for p in mapa.values() if p is not None}
    exatos = [str(n).strip().lower() for n in cabecalho]
    saida = []
    for coluna in colunas_de(historico):
        item = Correspondencia(coluna.nome, coluna.obrigatoria)
        if coluna.nome in mapa:
            item.posicao = mapa[coluna.nome]
            item.como = "escolhida por você"
        else:
            for posicao, nome in enumerate(exatos):
                if nome == coluna.nome and posicao not in usadas:
                    item.posicao, item.como = posicao, "mesmo nome"
                    usadas.add(posicao)
                    break
        saida.append(item)

    normais = [normalizar(n) for n in cabecalho]
    reservadas = set(usadas)
    for passo in ("nome", "sinonimo"):
        for item in saida:
            if item.posicao is not None or item.sugestao is not None or item.coluna in mapa:
                continue
            coluna = COLUNAS[item.coluna]
            alvos = ([coluna.nome.replace("_", "")] if passo == "nome" else coluna.sinonimos)
            for alvo in alvos:
                for posicao, nome in enumerate(normais):
                    comparado = nome.replace("_", "") if passo == "nome" else nome
                    if comparado != alvo or posicao in reservadas:
                        continue
                    # Não ofereça uma coluna de nomes ou e-mails como código.
                    if coluna.tipo == "codigo" and passo == "sinonimo" and dado_pessoal(
                            "", [linha[posicao] for _, linha in linhas[:200]]):
                        continue
                    item.sugestao = posicao
                    item.motivo_sugestao = ("mesmo nome escrito de outro jeito" if passo == "nome"
                                            else "nome parecido")
                    reservadas.add(posicao)
                    break
                if item.sugestao is not None:
                    break
    return saida


# Dados pessoais

_PALAVRAS_PESSOAIS = {
    "nome": "nome", "name": "nome", "razao": "nome", "responsavel": "nome", "contato": "contato",
    "email": "e-mail", "mail": "e-mail", "cpf": "CPF", "cnpj": "CNPJ", "telefone": "telefone",
    "celular": "telefone", "phone": "telefone", "fone": "telefone", "whatsapp": "telefone",
    "endereco": "endereço", "cep": "endereço",
}
_NAO_E_PESSOA = {"plano", "produto", "funcionalidade", "modulo", "pacote", "segmento"}
_EMAIL = re.compile(r"[^@\s;]+@[^@\s;]+\.[A-Za-z]{2,}")
_CPF = re.compile(r"\d{3}\.\d{3}\.\d{3}-\d{2}")
_CNPJ = re.compile(r"\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}")
_TELEFONE = re.compile(r"(\+55 ?)?(\(\d{2}\) ?|\d{2} )9?\d{4}[- ]?\d{4}")
_NOME = re.compile(r"[A-ZÀ-Ý][a-zà-ÿ']+( (de|da|do|dos|das|e|[A-ZÀ-Ý][a-zà-ÿ']+))+")


def _digitos_conferem(texto: str, pesos: list[list[int]]) -> bool:
    if len(set(texto)) == 1:
        return False
    for serie in pesos:
        resto = sum(int(d) * p for d, p in zip(texto, serie)) % 11
        if int(texto[len(serie)]) != (0 if resto < 2 else 11 - resto):
            return False
    return True


def _e_cpf(texto: str) -> bool:
    return bool(_CPF.fullmatch(texto)) or (
        len(texto) == 11 and texto.isdigit()
        and _digitos_conferem(texto, [list(range(10, 1, -1)), list(range(11, 1, -1))]))


def _e_cnpj(texto: str) -> bool:
    base = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    return bool(_CNPJ.fullmatch(texto)) or (
        len(texto) == 14 and texto.isdigit() and _digitos_conferem(texto, [base, [6, *base]]))


def dado_pessoal(cabecalho: str, valores) -> str | None:
    """Que tipo de dado pessoal a coluna parece ter, pelo nome ou pelo conteúdo."""
    palavras = normalizar(cabecalho).split("_")
    if normalizar(cabecalho) in ("e_mail", "razao_social"):
        return "e-mail" if "mail" in palavras else "nome"
    if not _NAO_E_PESSOA & set(palavras):
        for palavra in palavras:
            if palavra in _PALAVRAS_PESSOAIS:
                return _PALAVRAS_PESSOAIS[palavra]
    textos = [t for t in (texto_de(v) for v in list(valores)[:200]) if t is not None]
    if not textos:
        return None
    for nome, confere, minimo in (
        ("e-mail", _EMAIL.fullmatch, 0.2), ("CPF", _e_cpf, 0.5), ("CNPJ", _e_cnpj, 0.5),
        ("telefone", _TELEFONE.fullmatch, 0.5),
    ):
        if sum(bool(confere(t)) for t in textos) >= minimo * len(textos):
            return nome
    if (len(textos) >= 5 and len(set(textos)) >= 0.8 * len(textos)
            and sum(bool(_NOME.fullmatch(t)) for t in textos) >= 0.8 * len(textos)):
        return "nome de pessoa ou empresa"
    return None


# A verificação de uma tabela

@dataclass
class Verificacao:
    dados: pd.DataFrame  # só o que foi reconhecido; o índice é a linha do Excel
    problemas: list[Problema] = field(default_factory=list)
    colunas: list[Correspondencia] = field(default_factory=list)

    @property
    def aprovada(self) -> bool:
        return not any(p.gravidade == ERRO for p in self.problemas)


def verificar_tabela(cabecalho: list[str], linhas: list[tuple[int, list]], historico: bool,
                     mapa: dict[str, int | None] | None = None,
                     linha_cabecalho: int = 1) -> Verificacao:
    """Confere tudo e devolve todos os problemas, sem parar no primeiro.

    `linhas` é [(linha do Excel, valores na ordem do cabeçalho)].
    """
    cabecalho = [str(c).strip() for c in cabecalho]
    colunas = corresponder(cabecalho, linhas, historico, mapa)
    problemas: list[Problema] = []
    _verificar_cabecalho(cabecalho, linhas, colunas, linha_cabecalho, problemas)
    if not linhas:
        problemas.append(problema("sem_clientes"))

    valores: dict[str, list] = {}
    for item in colunas:
        if item.posicao is None:
            continue
        coluna = COLUNAS[item.coluna]
        nome = cabecalho[item.posicao] or item.coluna
        conferir = _CONFERIR[coluna.tipo]
        valores[item.coluna] = conferir(coluna, nome, item.posicao, linhas, problemas)

    ordem = sorted(valores, key=lambda n: next(c.posicao for c in colunas if c.coluna == n))
    indice = [numero for numero, _ in linhas]
    dados = pd.DataFrame({nome: _serie(COLUNAS[nome], valores[nome], indice) for nome in ordem},
                         index=indice)
    return Verificacao(dados, problemas, colunas)


def _serie(coluna: Coluna, valores: list, indice: list) -> pd.Series:
    if coluna.tipo in ("codigo", "tipo"):
        return pd.Series(valores, index=indice, dtype="string")
    if coluna.tipo == "data":
        return pd.to_datetime(pd.Series(valores, index=indice, dtype=object))
    return pd.Series([np.nan if v is None else v for v in valores], index=indice, dtype=float)


def _verificar_cabecalho(cabecalho, linhas, colunas, linha_cabecalho, problemas) -> None:
    usadas = Counter(c.posicao for c in colunas if c.posicao is not None)
    for posicao, vezes in usadas.items():
        if vezes > 1:
            problemas.append(problema("coluna_usada_duas_vezes", linha=linha_cabecalho,
                                      coluna=cabecalho[posicao], posicao=posicao))

    for item in colunas:
        nome_exato = item.como == "mesmo nome"
        if nome_exato:
            repetidas = [p for p, n in enumerate(cabecalho)
                         if n.lower() == item.coluna and p != item.posicao and p not in usadas]
            for posicao in repetidas:
                problemas.append(problema("coluna_repetida", linha=linha_cabecalho,
                                          coluna=cabecalho[posicao], posicao=posicao))
        if item.posicao is not None:
            continue
        if item.obrigatoria:
            falta = problema("coluna_faltando", coluna=item.coluna, nomes=item.coluna)
            if item.sugestao is not None:
                falta.correcao = (f"Se a sua coluna “{encurtar(cabecalho[item.sugestao])}” é essa, "
                                  "confirme na correspondência de colunas.")
            problemas.append(falta)
        elif item.sugestao is not None:
            problemas.append(problema("coluna_nao_usada", linha=linha_cabecalho, nome=item.coluna,
                                      coluna=cabecalho[item.sugestao], posicao=item.sugestao))
    faltando = [p for p in problemas if p.codigo == "coluna_faltando"]
    for falta in faltando:  # a frase cita todas de uma vez
        falta.frase = "Faltam as colunas: " + ", ".join(p.coluna for p in faltando)

    sugeridas = {c.sugestao for c in colunas if c.posicao is None and c.sugestao is not None}
    repetidas = {p.posicao for p in problemas if p.codigo == "coluna_repetida"}
    amostra = linhas[:200]
    for posicao, nome in enumerate(cabecalho):
        if posicao in repetidas:
            continue
        if posicao in usadas:
            item = next(c for c in colunas if c.posicao == posicao)
            if item.coluna != "cliente_id":
                continue
            motivo = dado_pessoal(nome if normalizar(nome) != "cliente_id" else "",
                                  [linha[posicao] for _, linha in amostra])
            if motivo:
                problemas.append(problema("codigo_pessoal", linha=linha_cabecalho, motivo=motivo,
                                          coluna=nome, posicao=posicao))
            continue
        valores = [linha[posicao] for _, linha in amostra]
        if not nome and all(texto_de(v) is None for v in valores):
            continue  # coluna em branco no meio ou antes da tabela
        rotulo = nome or f"(coluna {posicao + 1}, sem nome)"
        motivo = dado_pessoal(nome, valores)
        if motivo:
            problemas.append(problema("dado_pessoal", linha=linha_cabecalho, motivo=motivo,
                                      coluna=rotulo, posicao=posicao))
        elif posicao not in sugeridas:
            problemas.append(problema("coluna_sobrando", linha=linha_cabecalho, coluna=rotulo,
                                      posicao=posicao))


def _conferir_codigo(coluna, nome, posicao, linhas, problemas) -> list:
    saida, primeiras, avisadas = [], {}, set()
    for numero, linha in linhas:
        texto = texto_de(linha[posicao])
        saida.append(texto)
        local = {"coluna": nome, "posicao": posicao}
        if texto is None:
            problemas.append(problema("codigo_vazio", linha=numero, **local))
            continue
        if len(texto) > MAX_CODIGO:
            problemas.append(problema("codigo_longo", linha=numero, valor=texto, **local))
        if texto not in primeiras:
            primeiras[texto] = numero
            continue
        if texto not in avisadas:  # marque também a primeira ocorrência
            avisadas.add(texto)
            problemas.append(problema("codigo_repetido", linha=primeiras[texto], valor=texto, **local))
        problemas.append(problema("codigo_repetido", linha=numero, valor=texto, **local))
    return saida


def _conferir_numero(coluna, nome, posicao, linhas, problemas) -> list:
    saida = []
    maximo = 1 if coluna.tipo == "simnao" else 10 if coluna.tipo == "nota" else MAX_VALOR
    for numero, linha in linhas:
        bruto = linha[posicao]
        tipo = type(bruto)
        # Caminho rápido para o que já está certo (10 mil linhas têm mais de 100 mil células).
        if tipo is str and _LIMPO.fullmatch(bruto):
            valor = float(bruto.replace(",", "."))
        elif tipo is float or tipo is int:
            valor = float(bruto)
        else:
            valor = None
        if valor is not None and 0 <= valor <= maximo and (coluna.tipo != "simnao" or valor in (0, 1)):
            saida.append(valor)
            continue
        local = {"linha": numero, "coluna": nome, "posicao": posicao}
        if texto_de(bruto) is None:
            saida.append(None)
            if not coluna.pode_vazio:
                problemas.append(problema("vazio", **local))
            continue
        if coluna.tipo == "simnao":
            valor, regra = ler_simnao(bruto)
        else:
            valor, regra = ler_numero(bruto, moeda=coluna.nome == "mrr")
        if regra:
            problemas.append(problema(regra, valor=texto_de(bruto), **local))
        if valor is not None and coluna.tipo != "simnao":
            regra = None
            if valor < 0:
                regra = "negativo"
            elif valor > MAX_VALOR:
                regra = "grande_demais"
            elif coluna.tipo == "nota" and valor > 10:
                regra = "nota_fora"
            if regra:
                problemas.append(problema(regra, valor=texto_de(bruto), **local))
                valor = None
        saida.append(valor)
    return saida


def _conferir_data(coluna, nome, posicao, linhas, problemas) -> list:
    saida = []
    limite = datetime.now() - timedelta(days=JANELA_DIAS)
    for numero, linha in linhas:
        bruto = linha[posicao]
        local = {"linha": numero, "coluna": nome, "posicao": posicao}
        texto = texto_de(bruto)
        data = None if texto is None else ler_data(bruto)
        if data is None or not 1900 <= data.year <= 2200:
            problemas.append(problema("data_invalida", valor=texto, **local))
            data = None
        elif datetime(data.year, data.month, data.day) > limite:
            problemas.append(problema("data_recente", valor=texto,
                                      limite=limite.strftime("%d/%m/%Y"), **local))
            data = None
        saida.append(None if data is None else datetime(data.year, data.month, data.day))
    return saida


def _conferir_tipo(coluna, nome, posicao, linhas, problemas) -> list:
    saida = []
    for numero, linha in linhas:
        texto = texto_de(linha[posicao])
        if texto is not None:
            limpo = sem_acentos(texto.lower())
            if limpo not in ("voluntario", "involuntario"):
                problemas.append(problema("tipo_invalido", linha=numero, coluna=nome, valor=texto,
                                          posicao=posicao))
                limpo = None
            texto = limpo
        saida.append(texto)
    return saida


_CONFERIR = {
    "codigo": _conferir_codigo, "numero": _conferir_numero, "nota": _conferir_numero,
    "simnao": _conferir_numero, "data": _conferir_data, "tipo": _conferir_tipo,
}
