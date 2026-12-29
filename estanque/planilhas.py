"""Entrada de CSV e Excel e modelos para importação."""
from contextlib import closing
from datetime import date
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pandas as pd
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from estanque.dados import ErroNosDados, gerar_ficticios, ler_csv
from estanque.relatorio import MAX_LINHAS

MAX_COLUNAS = 100
MAX_CODIGO = 64
MAX_DESCOMPACTADO = 200 * 1024 * 1024


def _ler_xlsx(conteudo: bytes) -> pd.DataFrame:
    arquivo = BytesIO(conteudo)
    with ZipFile(arquivo) as zip_excel:
        if sum(item.file_size for item in zip_excel.infolist()) > MAX_DESCOMPACTADO:
            raise ErroNosDados("A planilha descompactada ultrapassa 200 MB.")

    with closing(load_workbook(arquivo, read_only=True, data_only=True, keep_links=False)) as livro:
        if not livro.worksheets:
            raise ErroNosDados("A planilha não tem abas de dados.")
        aba = livro.worksheets[0]
        # Alguns exportadores gravam dimensões incorretas. Confira as linhas reais.
        aba.reset_dimensions()
        linhas = []
        for indice, linha in enumerate(aba.iter_rows(values_only=True)):
            if indice > MAX_LINHAS:  # a primeira linha é o cabeçalho
                raise ErroNosDados(f"O limite é de {MAX_LINHAS} linhas de dados por planilha.")
            if len(linha) > MAX_COLUNAS:
                raise ErroNosDados(f"O limite é de {MAX_COLUNAS} colunas por planilha.")
            if any(valor is not None for valor in linha):
                linhas.append([v.strftime("%d/%m/%Y") if isinstance(v, date) else v for v in linha])
    if not linhas:
        raise ErroNosDados("A primeira aba da planilha está vazia.")
    cabecalho = linhas.pop(0)
    for linha in linhas:
        if len(linha) > len(cabecalho):
            raise ErroNosDados("Há dados em colunas sem cabeçalho na primeira aba.")
        # O Excel pode omitir células vazias no fim de uma linha.
        linha.extend([None] * (len(cabecalho) - len(linha)))
    return pd.DataFrame(linhas, columns=cabecalho)


def ler_arquivo(nome: str, conteudo: bytes) -> pd.DataFrame:
    extensao = Path(nome).suffix.lower()
    if extensao not in {".csv", ".xlsx"}:
        raise ErroNosDados("Envie um arquivo CSV (.csv) ou Excel (.xlsx).")
    if not conteudo:
        raise ErroNosDados("O arquivo está vazio.")
    try:
        tabela = ler_csv(conteudo) if extensao == ".csv" else _ler_xlsx(conteudo)
    except ErroNosDados:
        raise
    except Exception as erro:
        # Arquivos danificados podem falhar em diferentes leitores de ZIP, XML ou CSV.
        raise ErroNosDados(f"Não consegui abrir o arquivo {extensao}. Confira se está íntegro.") from erro
    if tabela.empty:
        raise ErroNosDados("O arquivo não tem clientes.")
    if len(tabela) > MAX_LINHAS:
        raise ErroNosDados(f"O limite é de {MAX_LINHAS} clientes por arquivo.")
    tabela.columns = [str(c).strip().lower() for c in tabela.columns]
    if tabela.columns.has_duplicates:
        raise ErroNosDados("Há nomes de colunas repetidos no cabeçalho.")
    if "cliente_id" in tabela:
        tabela["cliente_id"] = tabela["cliente_id"].astype("string").str.strip().replace("", pd.NA)
        if (tabela["cliente_id"].str.len() > MAX_CODIGO).any():
            raise ErroNosDados(f"Use códigos em cliente_id com até {MAX_CODIGO} caracteres.")
    return tabela


_DICIONARIO = {
    "cliente_id": ("Código único do cliente, sem dados pessoais", "C0001"),
    "meses_de_casa": ("Meses desde a contratação até a foto", 12),
    "mrr": ("Receita recorrente mensal em reais na data da foto", 399.90),
    "usuarios_contratados": ("Licenças contratadas", 10),
    "usuarios_ativos_30d": ("Usuários distintos ativos nos últimos 30 dias", 7),
    "logins_30d": ("Total de acessos nos últimos 30 dias", 80),
    "logins_30d_anteriores": ("Total de acessos nos 30 dias anteriores a esses", 95),
    "funcionalidades_usadas": ("Funcionalidades distintas usadas até a foto", 4),
    "onboarding_concluido": ("Implantação concluída até a foto (1 = sim, 0 = não)", 1),
    "chamados_90d": ("Chamados criados nos últimos 90 dias", 3),
    "chamados_abertos": ("Chamados ainda em aberto na data da foto", 1),
    "faturas_atrasadas_90d": ("Faturas que atrasaram nos últimos 90 dias", 0),
    "nps": ("Nota individual de 0 a 10. Sem resposta, deixe em branco.", 8),
    "cancelou": ("Cancelou nos 60 dias após a foto (1 = sim, 0 = não)", 1),
    "data_foto": ("Data da foto, há pelo menos 60 dias. Se usar, preencha todas.", "01/01/2025"),
    "tipo_cancelamento": ("voluntario, involuntario ou vazio", "voluntario"),
}


def _formatar(aba, larguras):
    aba.freeze_panes = "A2"
    aba.row_dimensions[1].height = 22
    for celula, largura in zip(aba[1], larguras):
        celula.font = Font(bold=True, color="FFFFFF")
        celula.fill = PatternFill("solid", fgColor="135854")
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
    for coluna in exemplo.columns:
        obrigatoria = coluna not in {"data_foto", "tipo_cancelamento"}
        dicionario.append([coluna, *_DICIONARIO[coluna], "Sim" if obrigatoria else "Não"])
    _formatar(dicionario, [30, 76, 20, 26])
    arquivo = BytesIO()
    livro.save(arquivo)
    return arquivo.getvalue()
