"""Entrada de CSV e Excel e modelos para importação."""
import codecs
import csv
import io
from contextlib import closing
from dataclasses import dataclass, field
from datetime import date
from itertools import islice
from pathlib import Path
from zipfile import ZipFile

import pandas as pd
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from estanque.dados import gerar_ficticios
from estanque.regras import (COLUNAS, MAX_CODIGO, NOMES_CONHECIDOS, ErroNosDados, Problema,
                             falhar, normalizar, problema, texto_de)
from estanque.relatorio import MAX_LINHAS

MAX_COLUNAS = 100
MAX_DESCOMPACTADO = 200 * 1024 * 1024
LINHAS_DO_CABECALHO = 20  # até onde procurar o cabeçalho
COR_DA_MARCA = "0B6670"


@dataclass
class Planilha:
    """Um arquivo lido, com cada linha no número que o Excel mostra."""
    aba: str = "Dados"
    linha_cabecalho: int = 1
    cabecalho: list[str] = field(default_factory=list)
    linhas: list[tuple[int, list]] = field(default_factory=list)  # abaixo do cabeçalho, sem as vazias
    brutas: list[tuple[int, list]] = field(default_factory=list)  # tudo o que foi lido, sem as vazias
    problemas: list[Problema] = field(default_factory=list)
    legivel: bool = False  # False: não há tabela para conferir


class _Parar(Exception):
    def __init__(self, codigo, **dados):
        self.codigo, self.dados = codigo, dados


def _cheia(linha) -> bool:
    return any(v is not None and v != "" for v in linha)


def _juntar(linhas) -> list[tuple[int, list]]:
    """[(número, valores)] das linhas preenchidas, respeitando os limites."""
    saida = []
    for numero, linha in enumerate(linhas, 1):
        if numero > 4 * MAX_LINHAS + LINHAS_DO_CABECALHO:  # formatação sem fim em linhas vazias
            raise _Parar("limite_linhas", numero=MAX_LINHAS)
        if len(linha) > MAX_COLUNAS:
            raise _Parar("limite_colunas", numero=MAX_COLUNAS)
        if not _cheia(linha):
            continue
        # A margem cobre o cabeçalho e um título acima dele; o limite exato vem depois.
        if len(saida) >= MAX_LINHAS + LINHAS_DO_CABECALHO:
            raise _Parar("limite_linhas", numero=MAX_LINHAS)
        saida.append((numero, list(linha)))
    return saida


def _pontos(linha, conhecidos) -> int:
    nomes = {normalizar(v) for v in linha if isinstance(v, str)}
    sem_traco = {n.replace("_", "") for n in conhecidos}
    return sum(n in conhecidos or n.replace("_", "") in sem_traco for n in nomes)


def _achar_cabecalho(linhas, conhecidos) -> tuple[int, int]:
    """(posição na lista, nomes reconhecidos). Sem nomes conhecidos, é a primeira linha."""
    pontos = [_pontos(linha, conhecidos) for _, linha in linhas[:LINHAS_DO_CABECALHO]]
    melhor = max(pontos, default=0)
    return (pontos.index(melhor), melhor) if melhor >= 2 else (0, melhor)


def _decodificar(conteudo: bytes) -> str:
    if conteudo.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return conteudo.decode("utf-16", errors="replace")
    try:
        return conteudo.decode("utf-8-sig")
    except UnicodeDecodeError:
        return conteudo.decode("cp1252", errors="replace")


def _separador(texto: str, conhecidos) -> str:
    """O que mais revela nomes conhecidos nas primeiras linhas; sem pista, ; ou vírgula."""
    primeiras = list(islice(io.StringIO(texto, newline=""), LINHAS_DO_CABECALHO))
    notas = {}
    for separador in (";", ",", "\t"):
        try:
            linhas = list(csv.reader(primeiras, delimiter=separador))
        except csv.Error:
            continue
        notas[separador] = max((_pontos(linha, conhecidos) for linha in linhas), default=0)
    melhor = max(notas, key=notas.get, default=";")
    if notas.get(melhor):
        return melhor
    primeira = next((linha for linha in primeiras if linha.strip()), "")
    return ";" if ";" in primeira else ","


def _ler_csv(conteudo: bytes, conhecidos) -> list[tuple[int, list]]:
    if conteudo.startswith((b"PK\x03\x04", b"\xd0\xcf\x11\xe0")):
        raise _Parar("formato_trocado", ext=".csv", motivo="o conteúdo é de um arquivo do Excel")
    texto = _decodificar(conteudo)
    if "\x00" in texto:
        raise _Parar("arquivo_ilegivel", ext=".csv")
    if not texto.strip():
        raise _Parar("arquivo_vazio")
    leitor = csv.reader(io.StringIO(texto, newline=""), delimiter=_separador(texto, conhecidos),
                        strict=True)
    try:
        # O Excel conta registros: um campo com quebra de linha continua sendo uma linha só.
        return _juntar(leitor)
    except csv.Error as erro:
        raise _Parar("csv_aspas", numero=leitor.line_num) from erro


def _linhas_da_aba(aba):
    # Alguns exportadores gravam dimensões incorretas. Confira as linhas reais.
    aba.reset_dimensions()
    for linha in aba.iter_rows(values_only=True):
        yield [v.strftime("%d/%m/%Y") if isinstance(v, date) else v for v in linha]


def _ler_xlsx(conteudo: bytes, conhecidos, planilha: Planilha) -> list[tuple[int, list]]:
    if conteudo.startswith(b"\xd0\xcf\x11\xe0"):
        raise _Parar("formato_trocado", ext=".xlsx",
                     motivo="é um Excel antigo (.xls) ou protegido por senha")
    if not conteudo.startswith(b"PK"):
        raise _Parar("arquivo_ilegivel", ext=".xlsx")
    arquivo = io.BytesIO(conteudo)
    with ZipFile(arquivo) as zip_excel:
        if sum(item.file_size for item in zip_excel.infolist()) > MAX_DESCOMPACTADO:
            raise _Parar("zip_grande")

    with closing(load_workbook(arquivo, read_only=True, data_only=True, keep_links=False)) as livro:
        if not livro.worksheets:
            raise _Parar("sem_abas")
        primeira = livro.worksheets[0]
        planilha.aba = primeira.title
        linhas = _juntar(_linhas_da_aba(primeira))
        if _achar_cabecalho(linhas, conhecidos)[1] < 2:
            for outra in livro.worksheets[1:10]:
                amostra = [(n, v) for n, v in enumerate(islice(_linhas_da_aba(outra), 200), 1)
                           if _cheia(v) and len(v) <= MAX_COLUNAS]
                minimo = min(3, len(conhecidos))
                if _achar_cabecalho(amostra, conhecidos)[1] >= minimo:
                    raise _Parar("aba_errada", aba=outra.title)
        if not linhas:
            raise _Parar("aba_vazia")
        return linhas


def abrir_planilha(nome: str, conteudo: bytes, conhecidos=NOMES_CONHECIDOS) -> Planilha:
    """Nunca lança: o que houver de errado fica em `problemas`."""
    planilha = Planilha()
    extensao = Path(nome).suffix.lower()
    try:
        if extensao not in {".csv", ".xlsx"}:
            raise _Parar("formato_extensao")
        if not conteudo:
            raise _Parar("arquivo_vazio")
        try:
            linhas = (_ler_csv(conteudo, conhecidos) if extensao == ".csv"
                      else _ler_xlsx(conteudo, conhecidos, planilha))
        except _Parar:
            raise
        except Exception as erro:
            # Arquivos danificados podem falhar em diferentes leitores de ZIP, XML ou CSV.
            raise _Parar("arquivo_ilegivel", ext=extensao) from erro
        _montar(planilha, linhas, conhecidos)
    except _Parar as parada:
        planilha.problemas.append(problema(parada.codigo, **parada.dados))
    return planilha


def abrir_colado(texto: str, conhecidos=NOMES_CONHECIDOS) -> Planilha:
    """Células copiadas do Excel ou do Google Planilhas (colunas separadas por tabulação).

    A linha 1 é a primeira linha colada. Como `abrir_planilha`, nunca lança.
    """
    planilha = Planilha()
    try:
        if "\x00" in texto:
            raise _Parar("colado_ilegivel")
        if not texto.strip():
            raise _Parar("arquivo_vazio")
        if "\t" not in texto:
            raise _Parar("colado_sem_colunas")
        leitor = csv.reader(io.StringIO(texto, newline=""), delimiter="\t", strict=True)
        try:
            linhas = _juntar(leitor)
        except csv.Error as erro:
            raise _Parar("colado_aspas", numero=leitor.line_num) from erro
        _montar(planilha, linhas, conhecidos)
    except _Parar as parada:
        planilha.problemas.append(problema(parada.codigo, **parada.dados))
    return planilha


def _montar(planilha: Planilha, linhas, conhecidos) -> None:
    """Separa o cabeçalho das linhas de clientes."""
    if not linhas:
        raise _Parar("arquivo_vazio")
    posicao, _ = _achar_cabecalho(linhas, conhecidos)
    numero_cabecalho, cabecalho = linhas[posicao]
    cabecalho = [(texto_de(v) or "") for v in cabecalho]
    while cabecalho and not cabecalho[-1]:
        cabecalho.pop()
    largura = len(cabecalho)

    abaixo = linhas[posicao + 1:]
    if len(abaixo) > MAX_LINHAS:
        raise _Parar("limite_linhas", numero=MAX_LINHAS)
    planilha.linha_cabecalho, planilha.cabecalho = numero_cabecalho, cabecalho
    planilha.brutas, planilha.legivel = linhas, True

    if numero_cabecalho > 1:
        preenchidas = max(3, sum(map(bool, cabecalho)) // 2)
        parece_dado = any(sum(texto_de(v) is not None for v in linha) >= preenchidas
                          for _, linha in linhas[:posicao])
        planilha.problemas.append(problema(
            "dados_acima" if parece_dado else "cabecalho_deslocado", linha=numero_cabecalho,
            numero=numero_cabecalho))

    for numero, linha in abaixo:
        for indice in range(largura, len(linha)):
            if texto_de(linha[indice]) is not None:
                planilha.problemas.append(problema(
                    "sem_cabecalho", linha=numero, posicao=indice, valor=linha[indice],
                    coluna=f"coluna {get_column_letter(indice + 1)}"))
        # O Excel pode omitir células vazias no fim de uma linha.
        planilha.linhas.append((numero, linha[:largura] + [None] * (largura - len(linha))))


def ler_arquivo(nome: str, conteudo: bytes) -> pd.DataFrame:
    """A tabela como está no arquivo, ou ErroNosDados no primeiro problema de leitura."""
    planilha = abrir_planilha(nome, conteudo)
    falhar(planilha.problemas)
    if not planilha.linhas:
        falhar([problema("sem_clientes")])
    tabela = pd.DataFrame([linha for _, linha in planilha.linhas],
                          columns=[c.lower() or f"sem nome {i + 1}"
                                   for i, c in enumerate(planilha.cabecalho)])
    if tabela.columns.has_duplicates:
        falhar([problema("coluna_repetida")])
    if "cliente_id" in tabela:
        tabela["cliente_id"] = pd.Series([texto_de(v) for v in tabela["cliente_id"]], dtype="string")
        if (tabela["cliente_id"].str.len() > MAX_CODIGO).any():
            falhar([problema("codigo_longo")])
    return tabela


def _formatar(aba, larguras):
    aba.freeze_panes = "A2"
    aba.row_dimensions[1].height = 22
    for celula, largura in zip(aba[1], larguras):
        celula.font = Font(bold=True, color="FFFFFF")
        celula.fill = PatternFill("solid", fgColor=COR_DA_MARCA)
        aba.column_dimensions[get_column_letter(celula.column)].width = largura


def gerar_modelo_xlsx(historico: bool) -> bytes:
    exemplo = gerar_ficticios(20, historico)
    livro = Workbook()
    dados = livro.active
    dados.title = "Dados"
    dados.append(list(exemplo.columns))
    for linha in exemplo.itertuples(index=False, name=None):
        dados.append([None if pd.isna(valor) else valor for valor in linha])
    _formatar(dados, [max(16, len(c) + 5) for c in exemplo.columns])

    dicionario = livro.create_sheet("Dicionário")
    dicionario.append(["Coluna", "Significado", "Exemplo", "Coluna obrigatória?"])
    for nome in exemplo.columns:
        coluna = COLUNAS[nome]
        dicionario.append([nome, coluna.significado, coluna.exemplo,
                           "Sim" if coluna.obrigatoria else "Não"])
    _formatar(dicionario, [30, 76, 20, 26])
    arquivo = io.BytesIO()
    livro.save(arquivo)
    return arquivo.getvalue()
