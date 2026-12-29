"""A planilha da pessoa de volta, com as células problemáticas pintadas e comentadas.

Nada é gravado em disco: o arquivo é montado na memória. Todo texto vai como texto,
para que um valor começado por "=" não vire fórmula no Excel.
"""
import io
import re
from collections import Counter
from copy import copy

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from estanque.checagem import Arquivo
from estanque.planilhas import COR_DA_MARCA
from estanque.regras import COLUNAS, ERRO, Problema, ler_numero

MAX_COMENTARIOS = 2_000  # a cor vai em todas; o comentário, nas primeiras
MAX_NA_LISTA = 5_000
FUNDO = {True: PatternFill("solid", fgColor="FFC7CE"), False: PatternFill("solid", fgColor="FFEB9C")}
NEGRITO = Font(bold=True)
NO_ALTO = Alignment(vertical="top", wrap_text=True)


def _limpo(texto: str) -> str:
    return ILLEGAL_CHARACTERS_RE.sub("", texto)[:32_000]


def _celula(aba, valor):
    celula = WriteOnlyCell(aba)
    if isinstance(valor, str):
        celula.value = _limpo(valor)
        celula.data_type = "s"  # nunca fórmula nem erro do Excel
    else:
        celula.value = valor
    return celula


def _dado(aba, valor):
    """Como `_celula`, mas sem criar objeto quando o openpyxl já trata o valor como texto."""
    if not isinstance(valor, str):
        return valor
    texto = _limpo(valor)
    return _celula(aba, texto) if texto.startswith(("=", "#")) else texto


def _modelos_de_estilo(aba) -> dict:
    """Aplicar um estilo custa caro: monte cada um uma vez e copie."""
    modelos = {}
    for erro in (True, False, None):  # vermelho, amarelo, sem cor
        for negrito in (True, False):
            celula = WriteOnlyCell(aba)
            if erro is not None:
                celula.fill = FUNDO[erro]
            if negrito:
                celula.font = NEGRITO
            modelos[erro, negrito] = celula._style
    return modelos


def _linha(aba, valores, **estilo):
    celulas = [_celula(aba, v) for v in valores]
    for celula in celulas:
        for nome, valor in estilo.items():
            setattr(celula, nome, valor)
    aba.append(celulas)


def _comentario(problemas: list[Problema]) -> Comment:
    partes = [f"{'Impede a análise' if p.gravidade == ERRO else 'Atenção'}: {p.erro}.\n"
              f"Como corrigir: {p.correcao}" for p in problemas[:3]]
    texto = ILLEGAL_CHARACTERS_RE.sub("", "\n\n".join(partes))[:2_000]
    return Comment(texto, "Estanque", width=320, height=130)


def _marcas(arquivo: Arquivo) -> dict[int, dict[int, list[Problema]]]:
    """{linha: {posição: problemas}}. O que não tem célula certa fica no cabeçalho."""
    cabecalho = arquivo.planilha.linha_cabecalho
    marcas = {}
    for p in sorted(arquivo.problemas, key=lambda p: p.gravidade != ERRO):
        marcas.setdefault(p.linha or cabecalho, {}).setdefault(p.posicao or 0, []).append(p)
    return marcas


def _numeros_do_csv(arquivo: Arquivo) -> set[int]:
    """Posições em que o texto do CSV pode voltar ao Excel como número."""
    if not arquivo.verificacao:
        return set()
    return {c.posicao for c in arquivo.verificacao.colunas
            if c.posicao is not None and COLUNAS[c.coluna].tipo in ("numero", "nota", "simnao")}


def _aba_de_dados(livro, arquivo: Arquivo, csv: bool):
    planilha = arquivo.planilha
    aba = livro.create_sheet(re.sub(r"[\[\]:*?/\\]", " ", planilha.aba)[:31] or "Dados")
    marcas = _marcas(arquivo)
    largura = max([len(planilha.cabecalho), *(len(linha) for _, linha in planilha.brutas)], default=1)
    for posicao in range(largura):
        aba.column_dimensions[get_column_letter(posicao + 1)].width = 22
    aba.freeze_panes = f"A{planilha.linha_cabecalho + 1}"
    conteudo = dict(planilha.brutas)
    numericas = _numeros_do_csv(arquivo) if csv else set()
    estilos, comentarios = _modelos_de_estilo(aba), 0
    for numero in range(1, max([*conteudo, *marcas], default=0) + 1):
        valores, marcadas = conteudo.get(numero, []), marcas.get(numero, {})
        saida = []
        for posicao in range(max([len(valores), *(p + 1 for p in marcadas)])):
            valor = valores[posicao] if posicao < len(valores) else None
            if valor == "":
                valor = None
            problemas = marcadas.get(posicao)
            if (posicao in numericas and numero > planilha.linha_cabecalho and valor is not None
                    and not problemas):
                # Número simples vai direto; o resto passa pela mesma leitura da verificação.
                lido, aviso = ((int(valor), None) if valor.isdecimal() and len(valor) < 12
                               else ler_numero(valor))
                if lido is not None and not aviso:
                    valor = int(lido) if lido == int(lido) else lido
            negrito = numero == planilha.linha_cabecalho
            if not problemas and not negrito:
                saida.append(_dado(aba, valor))
                continue
            celula = _celula(aba, valor)
            celula._style = copy(estilos[problemas[0].gravidade == ERRO if problemas else None, negrito])
            if problemas and comentarios < MAX_COMENTARIOS:
                celula.comment = _comentario(problemas)
                comentarios += 1
            saida.append(celula)
        aba.append(saida)


def _aba_de_resumo(livro, arquivo: Arquivo):
    aba = livro.create_sheet("Resumo")
    for letra, largura in zip("ABCDEF", (18, 10, 28, 28, 52, 70)):
        aba.column_dimensions[letra].width = largura
    erros = len(arquivo.erros)
    _linha(aba, [f"{arquivo.titulo}: {erros} problema(s) impedem a análise e "
                 f"{len(arquivo.problemas) - erros} ponto(s) de atenção."], font=NEGRITO)
    _linha(aba, ["As linhas abaixo são as da primeira aba. Em vermelho, o que impede a análise; "
                 "em amarelo, atenção."])
    _linha(aba, [])
    cabecalho = dict(font=Font(bold=True, color="FFFFFF"),
                     fill=PatternFill("solid", fgColor=COR_DA_MARCA))
    _linha(aba, ["Situação", "Vezes", "Coluna", "O que está errado"], **cabecalho)
    ordenados = sorted(arquivo.problemas, key=lambda p: (p.gravidade != ERRO, p.linha or 0))
    contagem = Counter((p.gravidade, p.coluna or "", p.erro) for p in ordenados)
    for (gravidade, coluna, erro), vezes in contagem.items():
        _linha(aba, ["Impede a análise" if gravidade == ERRO else "Atenção", vezes, coluna, erro])
    _linha(aba, [])
    _linha(aba, ["Situação", "Linha", "Coluna", "Valor encontrado", "O que está errado", "Como corrigir"],
           **cabecalho)
    for p in ordenados[:MAX_NA_LISTA]:
        _linha(aba, ["Impede a análise" if p.gravidade == ERRO else "Atenção", p.linha, p.coluna,
                     p.valor, p.erro, p.correcao], alignment=NO_ALTO)
    if len(ordenados) > MAX_NA_LISTA:
        _linha(aba, [f"A lista mostra {MAX_NA_LISTA} de {len(ordenados)} ocorrências. "
                     "Todas estão pintadas na primeira aba."])


def planilha_marcada(arquivo: Arquivo, nome_original: str) -> bytes:
    """Excel com os dados (primeira aba, pronta para reenviar) e a aba Resumo."""
    if not arquivo.planilha.legivel:
        raise ValueError("Não há tabela para marcar.")
    livro = Workbook(write_only=True)
    _aba_de_dados(livro, arquivo, nome_original.lower().endswith(".csv"))
    _aba_de_resumo(livro, arquivo)
    saida = io.BytesIO()
    livro.save(saida)
    return saida.getvalue()
