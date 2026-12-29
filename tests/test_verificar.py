"""Verificar arquivos: todos os problemas de uma vez, com a linha que o Excel mostra."""
import io
import json
import re
from datetime import datetime, timedelta
from zipfile import ZipFile

import numpy as np
import pytest
from openpyxl import Workbook, load_workbook
from starlette.formparsers import MultiPartParser

from estanque.checagem import agrupar, checar, prontidao
from estanque.dados import ErroNosDados, gerar_ficticios, validar
from estanque.marcacao import planilha_marcada
from estanque.planilhas import gerar_modelo_xlsx
from estanque.regras import COLUNAS, ERRO, NUMERICAS, colunas_de, normalizar
from estanque.relatorio import gerar_relatorio
from web import analises
from web.seguranca import criar_chave_api

PARCIAL = {"X-Estanque-Parcial": "1"}


def _tabela(historico, n=5, **mudancas):
    """[[cabeçalho], [linha], ...] com textos, como num CSV brasileiro."""
    dados = gerar_ficticios(n, historico)
    texto = dados.astype(object).where(dados.notna(), "")
    linhas = [list(dados.columns)]
    for valores in texto.itertuples(index=False, name=None):
        linhas.append([str(v).replace(".", ",") if isinstance(v, float) else str(v) for v in valores])
    for coluna, por_linha in mudancas.items():
        for linha_excel, valor in por_linha.items():
            linhas[linha_excel - 1][linhas[0].index(coluna)] = valor
    return linhas


def _csv(linhas, separador=";"):
    def campo(v):
        v = str(v)
        return '"' + v.replace('"', '""') + '"' if any(c in v for c in (separador, '"', "\n")) else v
    return "".join(separador.join(map(campo, linha)) + "\n" for linha in linhas).encode("utf-8-sig")


def _xlsx(*abas):
    """Cada aba é (nome, linhas)."""
    livro = Workbook()
    livro.remove(livro.active)
    for nome, linhas in abas:
        aba = livro.create_sheet(nome)
        for i, linha in enumerate(linhas, 1):
            for j, valor in enumerate(linha, 1):
                if valor not in ("", None):
                    aba.cell(i, j).value = valor
    saida = io.BytesIO()
    livro.save(saida)
    return saida.getvalue()


def _checar(historico=None, atuais=None, escolhas=None, extensao="csv"):
    historico = _tabela(True) if historico is None else historico
    atuais = _tabela(False) if atuais is None else atuais
    return checar({
        "historico": (f"h.{extensao}", historico if isinstance(historico, bytes) else _csv(historico)),
        "atuais": (f"a.{extensao}", atuais if isinstance(atuais, bytes) else _csv(atuais)),
    }, escolhas)


def _onde(checagem, codigo, arquivo="atuais"):
    return [(p.linha, p.coluna, p.valor) for p in checagem.arquivos[arquivo].problemas if p.codigo == codigo]


# E1: todos os problemas, com linha, coluna, valor, o que está errado e como corrigir

def test_lista_todos_os_problemas_de_uma_vez():
    atuais = _tabela(False, 6, mrr={2: "mil reais", 5: "-10"}, nps={3: "50"}, logins_30d={4: ""},
                     onboarding_concluido={6: "3"}, cliente_id={7: "C0001"})
    c = _checar(atuais=atuais)
    assert not c.aprovada
    achados = {(p.codigo, p.linha, p.coluna, p.valor) for p in c.arquivos["atuais"].erros}
    assert achados == {
        ("nao_numero", 2, "mrr", "mil reais"), ("negativo", 5, "mrr", "-10"),
        ("nota_fora", 3, "nps", "50"), ("vazio", 4, "logins_30d", None),
        ("simnao_fora", 6, "onboarding_concluido", "3"),
        ("codigo_repetido", 2, "cliente_id", "C0001"), ("codigo_repetido", 7, "cliente_id", "C0001"),
    }
    assert all(p.erro and p.correcao and p.arquivo == "atuais" for p in c.problemas)


@pytest.mark.parametrize("extensao", ["csv", "xlsx"])
def test_linha_como_o_excel_numera_mesmo_com_linhas_em_branco(extensao):
    linhas = _tabela(False, 3)
    linhas.insert(2, [""] * len(linhas[0]))  # linha 3 em branco
    linhas[3][linhas[0].index("mrr")] = "abc"  # linha 4
    conteudo = _csv(linhas) if extensao == "csv" else _xlsx(("Dados", linhas))
    c = checar({"atuais": (f"a.{extensao}", conteudo)})
    assert _onde(c, "nao_numero") == [(4, "mrr", "abc")]


def test_quebra_de_linha_dentro_de_uma_celula_conta_como_uma_linha():
    linhas = _tabela(False, 2)
    linhas[0].append("observacao")
    linhas[1].append("primeira\nsegunda")
    linhas[2].append("")
    linhas[2][linhas[0].index("mrr")] = "abc"
    assert _onde(_checar(atuais=linhas), "nao_numero") == [(3, "mrr", "abc")]


@pytest.mark.parametrize("nome,conteudo,codigo", [
    ("a.xls", b"x", "formato_extensao"),
    ("a.csv", b"", "arquivo_vazio"),
    ("a.csv", b"   \n\n", "arquivo_vazio"),
    ("a.xlsx", b"quebrado", "arquivo_ilegivel"),
    ("a.xlsx", b"\xd0\xcf\x11\xe0resto", "formato_trocado"),
    ("a.csv", gerar_modelo_xlsx(False), "formato_trocado"),
    ("a.csv", b'cliente_id;mrr\n"C1;1\n', "csv_aspas"),
    ("a.xlsx", _xlsx(("Dados", [])), "aba_vazia"),
    ("a.csv", b"cliente_id;mrr\n", "sem_clientes"),
])
def test_problemas_do_arquivo(nome, conteudo, codigo):
    c = checar({"atuais": (nome, conteudo)})
    assert codigo in [p.codigo for p in c.erros], [p.codigo for p in c.problemas]
    assert not c.aprovada


@pytest.mark.parametrize("primeira", [[], [["Resumo do mês"], ["Total", 10]]], ids=["vazia", "outra coisa"])
def test_aba_errada(primeira):
    c = checar({"atuais": ("a.xlsx", _xlsx(("Capa", primeira), ("Base", _tabela(False))))})
    [problema] = c.erros
    assert problema.codigo == "aba_errada" and "Base" in problema.frase and "Base" in problema.correcao


def test_dicionario_do_modelo_nao_parece_aba_certa():
    c = checar({"atuais": ("a.xlsx", gerar_modelo_xlsx(False))})
    assert not c.problemas


def test_cabecalho_abaixo_de_um_titulo_e_avisado():
    linhas = [["Clientes de maio"], []] + _tabela(False, 3, mrr={3: "abc"})
    c = _checar(atuais=linhas)
    [aviso] = [p for p in c.problemas if p.codigo == "cabecalho_deslocado"]
    assert aviso.linha == 3 and aviso.gravidade != ERRO
    assert _onde(c, "nao_numero") == [(5, "mrr", "abc")]


def test_linhas_de_dados_acima_do_cabecalho_impedem():
    linhas = _tabela(False, 3)
    linhas.insert(0, list(linhas[1]))
    c = _checar(atuais=linhas)
    assert "dados_acima" in [p.codigo for p in c.erros]


def test_colunas_faltando_repetidas_e_sobrando():
    linhas = _tabela(False, 3)
    for coluna in ("mrr", "nps"):
        posicao = linhas[0].index(coluna)
        for linha in linhas:
            del linha[posicao]
    linhas = [linha + [linha[1], "x"] for linha in linhas]
    linhas[0][-2:] = [linhas[0][1], "obs"]
    c = _checar(atuais=linhas)
    assert [p.coluna for p in c.erros if p.codigo == "coluna_faltando"] == ["mrr", "nps"]
    assert "Faltam as colunas: mrr, nps" in [p.frase for p in c.erros]
    assert [p.coluna for p in c.problemas if p.codigo == "coluna_repetida"] == ["meses_de_casa"]
    assert [p.coluna for p in c.problemas if p.codigo == "coluna_sobrando"] == ["obs"]


def test_dado_em_coluna_sem_cabecalho():
    linhas = _tabela(False, 3)
    linhas[2].append("sobra")
    c = _checar(atuais=linhas)
    assert _onde(c, "sem_cabecalho") == [(3, "coluna N", "sobra")]


@pytest.mark.parametrize("cabecalho,valores,motivo", [
    ("Nome", ["x"], "nome"),
    ("E-mail do contato", ["x"], None),
    ("CPF", ["x"], "CPF"),
    ("cnpj", ["x"], "CNPJ"),
    ("Celular", ["x"], "telefone"),
    ("coluna1", ["ana@empresa.com", "bia@empresa.com"], "e-mail"),
    ("coluna1", ["529.982.247-25"], "CPF"),
    ("coluna1", ["52998224725"], "CPF"),
    ("coluna1", ["11.222.333/0001-81"], "CNPJ"),
    ("coluna1", ["(11) 98765-4321"], "telefone"),
    ("coluna1", ["Ana Souza", "Bia Lima", "Caio Reis", "Davi Melo", "Eva Cruz"], "nome de pessoa ou empresa"),
])
def test_dado_pessoal_pelo_cabecalho_e_pelo_conteudo(cabecalho, valores, motivo):
    linhas = _tabela(False, 5)
    linhas = [linha + [cabecalho if i == 0 else valores[(i - 1) % len(valores)]]
              for i, linha in enumerate(linhas)]
    c = _checar(atuais=linhas)
    [aviso] = [p for p in c.problemas if p.codigo == "dado_pessoal"]
    assert c.aprovada and aviso.gravidade != ERRO and aviso.valor is None
    if motivo:
        assert motivo in aviso.erro


@pytest.mark.parametrize("valores", [
    ["10", "20", "30"], ["12345678901", "98765432100", "11122233344"], ["Plano Pro", "Plano Pro"],
])
def test_coluna_comum_nao_e_tratada_como_dado_pessoal(valores):
    linhas = _tabela(False, 5)
    linhas = [linha + ["extra" if i == 0 else valores[(i - 1) % len(valores)]]
              for i, linha in enumerate(linhas)]
    assert "dado_pessoal" not in [p.codigo for p in _checar(atuais=linhas).problemas]


def test_codigo_do_cliente_que_e_dado_pessoal():
    linhas = _tabela(False, 3, cliente_id={2: "a@x.com", 3: "b@x.com", 4: "c@x.com"})
    c = _checar(atuais=linhas)
    assert c.aprovada and "codigo_pessoal" in [p.codigo for p in c.problemas]


@pytest.mark.parametrize("valor,codigo", [
    ("abc", "nao_numero"), ("50%", "nao_numero"), ("1,200.00", "nao_numero"), ("12,3,4", "nao_numero"),
    ("1.234.567", "nao_numero"), ("#DIV/0!", "erro_excel"), ("01/02/2025", "data_em_numero"),
    ("-1", "negativo"), ("inf", "nao_numero"), ("1e400", "grande_demais"), ("1e13", "grande_demais"),
    ("", "vazio"), ("N/A", "vazio"),
])
def test_valores_recusados(valor, codigo):
    c = _checar(atuais=_tabela(False, 3, logins_30d={3: valor}))
    assert [(p.codigo, p.linha) for p in c.erros] == [(codigo, 3)]


@pytest.mark.parametrize("data,codigo", [
    ("31/02/2025", "data_invalida"), ("maio", "data_invalida"), ("", "data_invalida"),
    ((datetime.now() - timedelta(days=10)).strftime("%d/%m/%Y"), "data_recente"),
])
def test_datas(data, codigo):
    c = _checar(historico=_tabela(True, 3, data_foto={3: data}))
    assert [(p.codigo, p.linha) for p in c.erros] == [(codigo, 3)]


def test_tipo_de_cancelamento_e_codigo_longo():
    c = _checar(historico=_tabela(True, 3, tipo_cancelamento={2: "outro"}, cliente_id={4: "x" * 65}))
    assert [(p.codigo, p.linha) for p in c.erros] == [("codigo_longo", 4), ("tipo_invalido", 2)]


def test_erros_repetidos_sao_agrupados_e_limitados():
    c = _checar(atuais=_tabela(False, 100, mrr={i: "abc" for i in range(2, 102)}))
    grupos, ocultos = agrupar(c.problemas, exemplos=3)
    grupo = next(g for g in grupos if g["codigo"] == "nao_numero")
    assert grupo["total"] == 100 and [e["linha"] for e in grupo["exemplos"]] == [2, 3, 4] and not ocultos
    assert agrupar(c.problemas, maximo=0) == ([], len(grupos))


# Uma fonte única: o que o verificador aprova, a análise aceita, e vice-versa

LIXO = ["", "0", "1", "2", "-1", "abc", "1.200", "R$ 1.200,00", "sim", "não", "31/12/2024", "50", "1,5",
        "1e13", "nan", "  7  ", "C0001", "voluntario", "outro", "x" * 70, "#N/A", "=1+1", "10,5,2"]


def _analisa(checagem) -> bool:
    """A análise, a partir das tabelas cruas do arquivo (como a API e a demonstração fazem)."""
    dados = [checagem.arquivos[c].verificacao.dados.reset_index(drop=True) for c in ("historico", "atuais")]
    gerar_relatorio(*dados)
    return True


@pytest.mark.parametrize("semente", range(4))
def test_o_que_o_verificador_aprova_a_analise_aceita(cliente_http, criar_usuario, entrar_como, con, semente):
    csrf = entrar_como(criar_usuario("a@a.com", "A"))
    sorteio = np.random.default_rng(semente)
    aprovados = recusados = 0
    for _ in range(30):
        tabelas = {True: _tabela(True, 6), False: _tabela(False, 4)}
        for _ in range(int(sorteio.integers(1, 3))):
            linhas = tabelas[bool(sorteio.integers(2))]
            linha = int(sorteio.integers(1, len(linhas)))
            linhas[linha][int(sorteio.integers(len(linhas[0])))] = str(sorteio.choice(LIXO))
        arquivos = {"historico": ("h.csv", _csv(tabelas[True])), "atuais": ("a.csv", _csv(tabelas[False]))}
        c = checar(arquivos)
        r = cliente_http.post("/importar", data={"csrf": csrf, "ciente": "1"}, files=arquivos)
        assert (r.status_code == 303) == c.aprovada, (r.status_code, [p.frase for p in c.erros])
        if c.aprovada:
            aprovados += 1
            assert _analisa(c)
        else:
            recusados += 1
            assert r.status_code == 422
    assert aprovados and recusados


def test_validar_usa_as_mesmas_regras():
    tabela = gerar_ficticios(10, True).astype({"mrr": object})
    tabela.loc[3, "mrr"] = "abc"
    tabela.loc[4, "mrr"] = "-1"
    with pytest.raises(ErroNosDados) as erro:
        validar(tabela, True)
    assert [(p.codigo, p.linha) for p in erro.value.problemas] == [("nao_numero", 5), ("negativo", 6)]
    # O que passa uma vez continua passando.
    limpo = validar(gerar_ficticios(30, True), True)
    assert validar(limpo, True).equals(limpo)


def test_fonte_unica_das_colunas():
    assert [c.nome for c in colunas_de(True)] == list(gerar_ficticios(1, True).columns)
    assert NUMERICAS == list(gerar_ficticios(1, False).columns)[1:]
    sinonimos = [s for c in COLUNAS.values() for s in c.sinonimos]
    assert len(sinonimos) == len(set(sinonimos))  # nenhum nome aponta para duas colunas
    assert all(normalizar(s) == s for s in sinonimos) and not set(sinonimos) & set(COLUNAS)


# E2: nomes de colunas do cliente

OUTROS_NOMES = {"cliente_id": "Código do Cliente", "mrr": "Receita Mensal (R$)", "nps": " Nota NPS ",
                "meses_de_casa": "Meses de Casa", "usuarios_ativos_30d": "Usuários Ativos"}


def _renomeada(historico=False):
    linhas = _tabela(historico, 4)
    linhas[0] = [OUTROS_NOMES.get(n, n) for n in linhas[0]]
    return linhas


def _escolhas_sugeridas(checagem, linhas):
    return {c.coluna: (c.sugestao, linhas[0][c.sugestao].strip())
            for c in checagem.arquivos["atuais"].verificacao.colunas if c.sugestao is not None}


def test_sugere_mas_nao_troca_sozinho():
    linhas = _renomeada()
    c = _checar(atuais=linhas)
    faltam = {p.coluna for p in c.erros if p.codigo == "coluna_faltando"}
    assert faltam == set(OUTROS_NOMES)
    sugestoes = {x.coluna: linhas[0][x.sugestao].strip()
                 for x in c.arquivos["atuais"].verificacao.colunas if x.sugestao is not None}
    assert sugestoes == {nome: outro.strip() for nome, outro in OUTROS_NOMES.items()}
    assert "confirme" in next(p.correcao for p in c.erros if p.coluna == "mrr")


def test_escolha_confirmada_vale():
    linhas = _renomeada()
    c = _checar(atuais=linhas, escolhas={"atuais": _escolhas_sugeridas(_checar(atuais=linhas), linhas)})
    assert c.aprovada, [p.frase for p in c.erros]
    assert list(c.arquivos["atuais"].verificacao.dados.columns) == ["cliente_id", *NUMERICAS]


def test_escolha_de_outro_arquivo_e_ignorada_e_coluna_usada_duas_vezes():
    linhas = _tabela(False)
    c = _checar(atuais=linhas, escolhas={"atuais": {"mrr": (2, "outra coisa")}})
    assert c.aprovada and "correspondencia_ignorada" in [p.codigo for p in c.problemas]
    c = _checar(atuais=linhas, escolhas={"atuais": {"mrr": (1, "meses_de_casa")}})
    assert "coluna_usada_duas_vezes" not in [p.codigo for p in c.problemas]  # o nome exato cede a vez
    c = _checar(atuais=linhas, escolhas={"atuais": {"mrr": (1, "meses_de_casa"),
                                                     "nps": (1, "meses_de_casa")}})
    assert "coluna_usada_duas_vezes" in [p.codigo for p in c.erros]


def test_nao_sugere_coluna_de_nomes_como_codigo():
    linhas = _tabela(False, 6)
    linhas[0][0] = "Cliente"
    for i, linha in enumerate(linhas[1:]):
        linha[0] = ["Ana Souza", "Bia Lima", "Caio Reis", "Davi Melo", "Eva Cruz", "Gil Paz"][i]
    c = _checar(atuais=linhas)
    codigo = c.arquivos["atuais"].verificacao.colunas[0]
    assert codigo.sugestao is None and "dado_pessoal" in [p.codigo for p in c.problemas]


def test_coluna_opcional_com_outro_nome_e_avisada():
    linhas = _tabela(True)
    linhas[0][linhas[0].index("data_foto")] = "Data da foto"
    c = _checar(historico=linhas)
    assert c.aprovada and [p.coluna for p in c.problemas if p.codigo == "coluna_nao_usada"] == ["Data da foto"]


def test_aceita_reais_e_sim_nao_avisando():
    linhas = _tabela(False, 3, mrr={2: "R$ 1.200,00", 3: "r$350", 4: "R$ 1.200"},
                     onboarding_concluido={2: "Sim", 3: "NÃO", 4: "1"})
    c = _checar(atuais=linhas)
    assert c.aprovada
    dados = c.arquivos["atuais"].verificacao.dados
    assert list(dados["mrr"]) == [1200, 350, 1200] and list(dados["onboarding_concluido"]) == [1, 0, 1]
    assert _onde(c, "moeda") == [(2, "mrr", "R$ 1.200,00"), (3, "mrr", "r$350"), (4, "mrr", "R$ 1.200")]
    assert len(_onde(c, "simnao_texto")) == 2 and len(c.conversoes) == 5
    # R$ só faz sentido na receita.
    assert not _checar(atuais=_tabela(False, 3, logins_30d={2: "R$ 10"})).aprovada


def test_ponto_que_pode_ser_milhar_e_avisado():
    c = _checar(atuais=_tabela(False, 3, mrr={2: "1.200", 3: "399.90", 4: "0.500"}))
    assert c.aprovada and _onde(c, "ponto_ambiguo") == [(2, "mrr", "1.200")]


# E3: a planilha do cliente, marcada

def _marcada(linhas, nome="a.csv", conteudo=None):
    c = checar({"atuais": (nome, conteudo or _csv(linhas))})
    saida = planilha_marcada(c.arquivos["atuais"], nome)
    return c, saida, load_workbook(io.BytesIO(saida))


def test_planilha_marcada_pinta_comenta_e_resume():
    linhas = _tabela(False, 3, mrr={3: "abc"})
    linhas[0].append("Nome")
    _, _, livro = _marcada(linhas)
    assert livro.sheetnames == ["Dados", "Resumo"]
    dados = livro["Dados"]
    coluna = linhas[0].index("mrr") + 1
    celula = dados.cell(3, coluna)
    assert celula.value == "abc" and celula.fill.fgColor.rgb.endswith("FFC7CE")
    assert "Texto onde deveria ser número" in celula.comment.text and "Como corrigir" in celula.comment.text
    nome = dados.cell(1, len(linhas[0]))
    assert nome.fill.fgColor.rgb.endswith("FFEB9C") and "dado pessoal" in nome.comment.text
    assert dados.cell(2, coluna).fill.fill_type is None
    resumo = [list(linha) for linha in livro["Resumo"].values]
    assert any(linha[:4] == ["Impede a análise", 3, "mrr", "abc"] for linha in resumo)


def test_planilha_marcada_nao_cria_formulas():
    perigos = ['=HYPERLINK("http://x";"y")', "+1+1", "-2+3", "@soma(1)", "=1+1", "#N/A"]
    linhas = _tabela(False, len(perigos))
    linhas[0].append("=cmd|' /C calc'!A0")
    for i, perigo in enumerate(perigos, 2):
        linhas[i - 1][linhas[0].index("mrr")] = perigo
        linhas[i - 1].append(perigo)
    _, saida, livro = _marcada(linhas)
    for aba in livro:
        assert not [c.coordinate for linha in aba.iter_rows() for c in linha if c.data_type in ("f", "e")]
    with ZipFile(io.BytesIO(saida)) as arquivo:
        for nome in arquivo.namelist():
            if nome.startswith("xl/worksheets/"):
                assert "<f>" not in arquivo.read(nome).decode()


def test_planilha_marcada_mantem_as_linhas_e_pode_ser_reenviada():
    linhas = [["Relatório"], []] + _tabela(False, 3, mrr={3: "abc"})
    _, saida, livro = _marcada(linhas, "a.xlsx", _xlsx(("Clientes", linhas)))
    aba = livro["Clientes"]
    assert aba["A1"].value == "Relatório" and aba["A3"].value == "cliente_id"
    coluna = linhas[2].index("mrr") + 1
    assert aba.cell(5, coluna).value == "abc" and aba.cell(5, coluna).comment
    aba.cell(5, coluna).value = 100
    corrigida = io.BytesIO()
    livro.save(corrigida)
    assert checar({"atuais": ("a.xlsx", corrigida.getvalue())}).erros == []


def test_csv_volta_como_numero_no_excel_so_quando_nao_ha_duvida():
    linhas = _tabela(False, 3, mrr={2: "399,90", 3: "1.200"}, cliente_id={2: "007"})
    _, _, livro = _marcada(linhas)
    coluna = linhas[0].index("mrr") + 1
    assert livro["Dados"].cell(2, coluna).value == 399.9
    assert livro["Dados"].cell(3, coluna).value == "1.200"
    assert livro["Dados"]["A2"].value == "007"


# E4: alertas que não bloqueiam

@pytest.mark.parametrize("mudancas,codigo", [
    ({"usuarios_ativos_30d": {3: "900"}}, "ativos_acima"),
    ({"chamados_abertos": {3: "900"}}, "abertos_acima"),
    ({"mrr": {3: "0"}}, "mrr_zero"),
    ({"mrr": {3: "999999999"}}, "fora_do_padrao"),
    ({"nps": {i: "" for i in range(2, 30)}}, "nps_quase_vazio"),
    ({"funcionalidades_usadas": {i: "3" for i in range(2, 32)}}, "coluna_constante"),
])
def test_alertas(mudancas, codigo):
    c = _checar(atuais=_tabela(False, 30, **mudancas))
    assert c.aprovada and codigo in [p.codigo for p in c.problemas], [p.codigo for p in c.problemas]


def test_dados_normais_nao_geram_alerta():
    c = _checar(historico=_tabela(True, 2000), atuais=_tabela(False, 300))
    assert [p.codigo for p in c.problemas] == []


def test_alertas_entre_os_arquivos():
    historico = _tabela(True, 30, cancelou={2: "1"}, tipo_cancelamento={2: "voluntario"},
                        cliente_id={2: "C0001"})
    c = _checar(historico=historico)
    assert _onde(c, "cancelado_ativo") == [(2, "cliente_id", "C0001")] and c.aprovada

    numericos = _tabela(False, 5, cliente_id={i: str(i) for i in range(2, 7)})
    assert "codigos_diferentes" in [p.codigo for p in _checar(atuais=numericos).problemas]
    com_zeros = _tabela(True, 5, cliente_id={i: f"{i:05d}" for i in range(2, 7)})
    c = _checar(historico=com_zeros, atuais=numericos)
    assert "codigos_diferentes" in [p.codigo for p in c.problemas]
    # Prefixos diferentes, mesmo formato: não é motivo de alerta.
    assert "codigos_diferentes" not in [p.codigo for p in _checar().problemas]


def test_receita_zero_de_quem_cancelou_e_vazamento():
    historico = _tabela(True, 3, cancelou={2: "1"}, mrr={2: "0"}, tipo_cancelamento={2: ""})
    c = _checar(historico=historico)
    assert _onde(c, "mrr_zero_cancelado", "historico") == [(2, "mrr", "0")]


# E5: prontidão

def test_prontidao_mostra_contagens_e_consequencias():
    historico = _tabela(True, 40, cancelou={i: "1" if i < 14 else "0" for i in range(2, 42)},
                        tipo_cancelamento={i: "" for i in range(2, 42)})
    p = prontidao(_checar(historico=historico))
    assert p["historico"]["cancelaram"] == 12 and p["historico"]["faltam_cancelaram"] == 18
    assert p["historico"]["ficaram"] == 28 and p["historico"]["faltam_ficaram"] == 2
    previsao = p["entregas"][1]
    assert previsao["situacao"] == "nao" and "faltam 18 clientes que cancelaram" in previsao["explicacao"]
    assert p["atuais"] == {"clientes": 5}
    assert not re.search(r"nota \d|pontua|score", json.dumps(p, ensure_ascii=False).lower())


def test_prontidao_com_dados_suficientes_e_sem_um_arquivo():
    c = _checar(historico=_tabela(True, 2000))
    assert [e["situacao"] for e in prontidao(c)["entregas"]] == ["sim"] * 5
    so = checar({"historico": ("h.csv", _csv(_tabela(True, 2000)))})
    assert prontidao(so)["entregas"][1]["situacao"] == "depois" and prontidao(so)["atuais"] is None
    so = checar({"atuais": ("a.csv", _csv(_tabela(False)))})
    assert prontidao(so)["historico"] is None and "histórico" in prontidao(so)["entregas"][0]["explicacao"]


# Telas e rotas

@pytest.fixture
def acme(criar_usuario, entrar_como):
    return entrar_como(criar_usuario("a@a.com", "Acme"))


def _envio(historico=None, atuais=None):
    return {"historico": ("h.csv", _csv(historico or _tabela(True))),
            "atuais": ("a.csv", _csv(atuais or _tabela(False)))}


def test_verificar_nao_analisa_nem_guarda(cliente_http, acme, con, conteudo_banco):
    antes = conteudo_banco().count("\n")
    atuais = _tabela(False, mrr={3: "abc"}, cliente_id={2: "codigo-que-nao-pode-ficar"})
    r = cliente_http.post("/importar/verificar", data={"csrf": acme}, files=_envio(atuais=atuais))
    assert r.status_code == 200 and "<!doctype html>" in r.text
    assert "Texto onde deveria ser número" in r.text and "Linha 3" in r.text and "<q>abc</q>" in r.text
    assert "Baixar planilha com os problemas marcados" in r.text and "Gerar análise</button>" in r.text
    assert not analises.listar(con, 1) and "codigo-que-nao-pode-ficar" not in conteudo_banco()
    assert conteudo_banco().count("\n") == antes
    assert MultiPartParser.spool_max_size > 4 * 1024 * 1024  # o envio não passa por disco


def test_verificar_so_um_arquivo_e_resposta_parcial(cliente_http, acme):
    r = cliente_http.post("/importar/verificar", data={"csrf": acme}, headers=PARCIAL,
                          files={"atuais": ("a.csv", _csv(_tabela(False)))})
    assert r.status_code == 200 and "<!doctype" not in r.text and "Falta escolher: Histórico" in r.text
    assert 'formaction="/importar" name="ciente"' not in r.text
    r = cliente_http.post("/importar/verificar", data={"csrf": acme}, headers=PARCIAL)
    assert r.status_code == 422 and "Selecione pelo menos um arquivo" in r.text


def test_valores_do_arquivo_nao_viram_html(cliente_http, acme):
    atuais = _tabela(False, mrr={2: '<img src=x onerror=alert(1)>'})
    atuais[0].append('"><script>x</script>')
    atuais = [atuais[0]] + [linha + ["1"] for linha in atuais[1:]]
    r = cliente_http.post("/importar/verificar", data={"csrf": acme}, files=_envio(atuais=atuais))
    assert "<img src=x" not in r.text and "<script>x" not in r.text and "&lt;img src=x" in r.text


def test_escolher_colunas_pela_tela(cliente_http, acme, con):
    linhas = _renomeada()
    arquivos = _envio(atuais=linhas)
    r = cliente_http.post("/importar/verificar", data={"csrf": acme}, headers=PARCIAL, files=arquivos)
    assert "sugestão" in r.text and "Usar estas colunas" in r.text
    campos = dict(re.findall(r'<select name="(mapa_atuais_\w+)".*?<option value="([^"]*)" selected', r.text, re.S))
    assert len(campos) == 13 and campos["mapa_atuais_mrr"] == "2:Receita Mensal (R$)"
    # Sem confirmar, a análise não usa a sugestão.
    r = cliente_http.post("/importar", data={"csrf": acme, **campos}, files=arquivos)
    assert r.status_code == 422 and "Clientes atuais — Faltam as colunas" in r.text
    confirmados = {"csrf": acme, "mapa_confirmado": "1", **campos}
    r = cliente_http.post("/importar/verificar", data=confirmados, headers=PARCIAL, files=arquivos)
    assert "Os dois arquivos podem ser analisados" in r.text and "escolhida por você" in r.text
    assert 'name="mapa_confirmado" value="1">' in r.text
    r = cliente_http.post("/importar", data=confirmados, headers=PARCIAL, files=arquivos)
    assert r.status_code == 204 and r.headers["x-estanque-destino"].startswith("/painel?analise=")
    assert len(analises.listar(con, 1)) == 1


def test_conversoes_pedem_confirmacao(cliente_http, acme, con):
    arquivos = _envio(atuais=_tabela(False, mrr={2: "R$ 1.200,00"}))
    r = cliente_http.post("/importar", data={"csrf": acme}, files=arquivos)
    assert r.status_code == 200 and "confira como alguns valores foram lidos" in r.text
    assert "R$ 1.200,00" in r.text and not analises.listar(con, 1)
    r = cliente_http.post("/importar", data={"csrf": acme, "ciente": "1"}, files=arquivos)
    assert r.status_code == 303 and len(analises.listar(con, 1)) == 1


def test_baixar_marcada_pela_tela(cliente_http, acme):
    arquivos = _envio(atuais=_tabela(False, mrr={3: "abc"}))
    r = cliente_http.post("/importar/marcada", data={"csrf": acme, "arquivo_marcado": "atuais"}, files=arquivos)
    assert r.status_code == 200 and "clientes-atuais-marcado.xlsx" in r.headers["content-disposition"]
    assert "content-length" not in r.headers  # streaming
    assert load_workbook(io.BytesIO(r.content)).sheetnames == ["Dados", "Resumo"]
    r = cliente_http.post("/importar/marcada", data={"csrf": acme, "arquivo_marcado": "x"}, files=arquivos)
    assert r.status_code == 400
    r = cliente_http.post("/importar/marcada", data={"csrf": acme, "arquivo_marcado": "atuais"},
                          files={"atuais": ("a.csv", b"")})
    assert r.status_code == 422 and "O arquivo está vazio" in r.text


@pytest.mark.parametrize("caminho", ["/importar/verificar", "/importar/marcada"])
def test_rotas_novas_exigem_sessao_cliente_e_csrf(cliente_http, criar_usuario, entrar_como, caminho):
    dados = {"arquivo_marcado": "atuais"}
    assert cliente_http.post(caminho, data=dados, files=_envio()).headers["location"] == "/entrar"
    csrf = entrar_como(criar_usuario("adm@a.com"))
    assert cliente_http.post(caminho, data={**dados, "csrf": csrf}, files=_envio()).status_code == 403
    entrar_como(criar_usuario("c@a.com", "A"))
    for errado in ({}, {"csrf": csrf}):
        assert cliente_http.post(caminho, data={**dados, **errado}, files=_envio()).status_code == 403


def test_resposta_com_muitos_erros_cabe_no_limite(cliente_http, acme):
    linhas = _tabela(False, 10)
    linhas = [linhas[0]] + [["", *["abc" * 5] * (len(linhas[0]) - 1)] for _ in range(10_000)]
    r = cliente_http.post("/importar/verificar", data={"csrf": acme}, headers=PARCIAL,
                          files={"atuais": ("a.csv", _csv(linhas))})
    assert r.status_code == 200 and len(r.content) < 200_000 and "10.000 vezes" in r.text


# E6: API, resultados e outros formulários

def test_api_devolve_todos_os_problemas(cliente_http, acme, con):
    cabecalhos = {"Authorization": f"Bearer {criar_chave_api(con, 1, 'T')}"}

    def registros(historico, n):
        return json.loads(gerar_ficticios(n, historico).to_json(orient="records"))

    pedido = {"historico": registros(True, 3), "atuais": registros(False, 2)}
    pedido["historico"][1]["mrr"] = -5
    pedido["atuais"][1]["nps"] = 50
    pedido["atuais"][1]["cliente_id"] = pedido["atuais"][0]["cliente_id"]
    r = cliente_http.post("/api/v1/analises", json=pedido, headers=cabecalhos)
    assert r.status_code == 422 and r.json()["detail"] == "Coluna 'mrr' tem valores negativos."
    achados = [(p["arquivo"], p["linha"], p["coluna"], p["valor"]) for p in r.json()["problemas"]]
    assert achados == [("historico", 2, "mrr", "-5"), ("atuais", 1, "cliente_id", None),
                       ("atuais", 2, "cliente_id", None), ("atuais", 2, "nps", "50")]
    assert r.json()["total_problemas"] == 4 and all(p["erro"] and p["correcao"] for p in r.json()["problemas"])

    pedido = {"historico": registros(True, 3), "atuais": registros(False, 2)}
    pedido["historico"][0]["mrr"] = "segredo@pessoa.com"
    del pedido["atuais"][1]["logins_30d"]
    r = cliente_http.post("/api/v1/analises", json=pedido, headers=cabecalhos)
    assert r.json()["detail"] == "historico.0.mrr — valor inválido." and "segredo" not in r.text
    assert [(p["arquivo"], p["linha"], p["coluna"]) for p in r.json()["problemas"]] == [
        ("historico", 1, "mrr"), ("atuais", 2, "logins_30d")]
    assert not analises.listar(con, 1)

    pedido = {"historico": registros(True, 500), "atuais": registros(False, 2)}
    for linha in pedido["historico"]:
        linha["mrr"] = -1
    r = cliente_http.post("/api/v1/analises", json=pedido, headers=cabecalhos)
    assert r.json()["total_problemas"] == 500 and len(r.json()["problemas"]) == 200


def test_resultados_listam_os_problemas(cliente_http, acme, con):
    r = cliente_http.post("/importar", data={"csrf": acme}, files=_envio(_tabela(True, 2000)))
    analise = r.headers["location"].split("=")[1]
    conteudo = _csv([["cliente_id", "cancelou"], ["C0001", "talvez"], ["", "1"], ["C0001", "0"]])
    r = cliente_http.post(f"/resultados/{analise}", data={"csrf": acme}, files={"arquivo": ("r.csv", conteudo)})
    assert r.status_code == 422 and "Problemas no arquivo" in r.text
    for trecho in ("Linha 2", "<q>talvez</q>", "Linha 3", "sem código", "Linha 4", "repetido"):
        assert trecho in r.text, trecho
    conteudo = _csv([["Cliente ID", "Cancelou?"], ["C0001", "1"]])
    r = cliente_http.post(f"/resultados/{analise}", data={"csrf": acme}, files={"arquivo": ("r.csv", conteudo)})
    assert "Renomeie a coluna “Cliente ID” para cliente_id" in r.text
    conteudo = _csv([["cliente_id", "cancelou"], ["C0001", "Sim"], ["C0002", "não"]])
    r = cliente_http.post(f"/resultados/{analise}", data={"csrf": acme}, files={"arquivo": ("r.csv", conteudo)})
    assert r.status_code == 303
    assert "Na leitura do arquivo" in cliente_http.get(f"/resultados/{analise}").text


def test_mensagens_dos_formularios_dizem_o_que_corrigir(cliente_http, criar_usuario, entrar_como, con):
    csrf = entrar_como(criar_usuario("adm@a.com"))
    cliente_http.post("/admin/empresas", data={"csrf": csrf, "nome": "Acme"})
    empresa = con.execute("SELECT id FROM empresas").fetchone()[0]
    url = f"/admin/empresas/{empresa}/usuarios"

    def enviar(nome, email):
        return cliente_http.post(url, data={"csrf": csrf, "nome": nome, "email": email}).text

    assert "Informe o nome do usuário" in enviar("", "x@y.com")
    assert "até 120 caracteres" in enviar("n" * 121, "x@y.com")
    assert "O e-mail precisa ter @" in enviar("Ana", "sem-arroba")
    enviar("Ana", "x@y.com")
    assert "em outra empresa" in enviar("Bia", "x@y.com")
