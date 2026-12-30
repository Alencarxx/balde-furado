"""Células coladas, atualização só dos clientes atuais, simulação e a lista da semana."""
import io
import json
from pathlib import Path

import numpy as np
import pytest
from openpyxl import load_workbook

from estanque.checagem import checar
from estanque.dados import gerar_ficticios, validar
from estanque.modelo import analisar_com, parametros, treinar, variaveis
from estanque.regras import ErroNosDados
from estanque.relatorio import (MAX_CORPO_MB, MAX_LINHAS, atualizar_relatorio, gerar_relatorio,
                                relatorio_demonstracao)
from estanque.simulacao import CAMPOS, simular, verificar_cliente
from web import analises
from web.seguranca import criar_chave_api

PARCIAL = {"X-Estanque-Parcial": "1"}
EXEMPLOS = Path("D:/Projetos/Balde_Furado/exemplos/empresa_teste")


@pytest.fixture(scope="module")
def tabelas():
    return gerar_ficticios(600, True), gerar_ficticios(30, False, semente=7)


@pytest.fixture(scope="module")
def relatorio(tabelas):
    return gerar_relatorio(*tabelas)


def _copia(dado):
    return json.loads(json.dumps(dado))


def _colado(tabela, fim="\r\n"):
    """Como o Excel copia: tabulação entre colunas e vírgula decimal."""
    texto = tabela.astype(object).where(tabela.notna(), "")
    linhas = [list(tabela.columns)]
    linhas += [[str(v).replace(".", ",") if isinstance(v, float) else str(v) for v in linha]
               for linha in texto.itertuples(index=False, name=None)]
    return fim.join("\t".join(linha) for linha in linhas) + fim


def _csv(tabela):
    return tabela.to_csv(index=False, sep=";", decimal=",").encode("utf-8-sig")


@pytest.fixture
def empresa(criar_usuario, entrar_como, con):
    """empresa("Acme") entra como um usuário dela e devolve (id da empresa, csrf)."""
    def entrar(nome="Acme"):
        usuario = criar_usuario(f"{nome.lower()}@a.com", nome)
        csrf = entrar_como(usuario)
        return con.execute("SELECT id FROM empresas WHERE nome = ?", (nome,)).fetchone()[0], csrf
    return entrar


def _total(con):
    return con.execute("SELECT COUNT(*) FROM analises").fetchone()[0]


# ---------- N1: colar células

@pytest.mark.parametrize("fim", ["\r\n", "\n"])
def test_colado_le_como_o_arquivo(tabelas, fim):
    historico, atuais = tabelas
    colado = checar({"historico": ("", _colado(historico, fim)), "atuais": ("", _colado(atuais, fim))})
    arquivo = checar({"historico": ("h.csv", _csv(historico)), "atuais": ("a.csv", _csv(atuais))})
    assert not colado.erros and colado.aprovada
    for chave in ("historico", "atuais"):
        assert colado.arquivos[chave].colado and not arquivo.arquivos[chave].colado
        assert colado.arquivos[chave].verificacao.dados.equals(arquivo.arquivos[chave].verificacao.dados)


@pytest.mark.parametrize("texto,codigo", [
    ("cliente_id;mrr\nC1;200", "colado_sem_colunas"),
    ('cliente_id\tmrr\n"C1\t200', "colado_aspas"),
    ("cliente_id\tmrr\nC\x001\t200", "colado_ilegivel"),
    ("cliente_id\tmrr\n", "sem_clientes"),
])
def test_colado_com_problema(texto, codigo):
    assert codigo in [p.codigo for p in checar({"atuais": ("", texto)}).erros]


def test_colado_respeita_limites():
    linhas = "cliente_id\tmrr\n" + "C\t1\n" * (MAX_LINHAS + 1)
    assert [p.codigo for p in checar({"atuais": ("", linhas)}).erros] == ["limite_linhas"]
    largo = "\t".join(f"c{i}" for i in range(101)) + "\n"
    assert [p.codigo for p in checar({"atuais": ("", largo)}).erros] == ["limite_colunas"]


def test_importar_colando(cliente_http, con, empresa, tabelas, conteudo_banco):
    empresa_id, csrf = empresa()
    historico, atuais = tabelas
    historico = historico.copy()
    historico.loc[0, "cliente_id"] = "so-no-texto-colado"
    dados = {"csrf": csrf, "colado_historico": _colado(historico), "colado_atuais": _colado(atuais)}
    # O formulário é sempre multipart; o arquivo vazio é o campo que ninguém preencheu.
    vazio = {"historico": ("", b""), "atuais": ("", b"")}

    r = cliente_http.post("/importar/verificar", data=dados, files=vazio, headers=PARCIAL)
    assert r.status_code == 200 and "Os dois arquivos podem ser analisados" in r.text
    assert "Lido das células coladas" in r.text and _total(con) == 0

    r = cliente_http.post("/importar", data=dados, files=vazio)
    assert r.status_code == 303, r.text
    salvo = analises.obter(con, empresa_id)["relatorio"]
    assert salvo == gerar_relatorio(historico, atuais)
    dump = conteudo_banco()
    assert "so-no-texto-colado" not in dump and "logins_30d_anteriores\t" not in dump


def test_colar_mais_de_1_mb(cliente_http, con, empresa):
    """O framework limita campos de texto a 1 MB; o limite daqui é o da aplicação."""
    _, csrf = empresa()
    atuais = gerar_ficticios(12_000, False)
    atuais["observacao"] = "x" * 60
    texto = _colado(atuais)
    assert 1024 * 1024 < len(texto) < MAX_CORPO_MB * 1024 * 1024
    r = cliente_http.post("/importar/verificar", data={"csrf": csrf, "colado_atuais": texto},
                          files={"historico": ("", b"")}, headers=PARCIAL)
    assert r.status_code == 200 and "Nada impede a análise" in r.text


def test_colado_com_alertas_colunas_e_planilha_marcada(cliente_http, con, empresa, tabelas):
    _, csrf = empresa()
    atuais = tabelas[1].copy().astype(object)
    atuais.loc[0, "usuarios_ativos_30d"] = 999
    atuais.loc[1, "mrr"] = "mil reais"
    atuais = atuais.rename(columns={"mrr": "Mensalidade"})
    dados = {"csrf": csrf, "colado_atuais": _colado(atuais)}
    files = {"historico": ("", b""), "atuais": ("", b"")}

    r = cliente_http.post("/importar/verificar", data=dados, files=files, headers=PARCIAL)
    assert "Correspondência de colunas" in r.text and "Mensalidade" in r.text
    assert "Mais usuários ativos" in r.text

    posicao = list(atuais.columns).index("Mensalidade")
    dados.update(mapa_confirmado="1", mapa_atuais_mrr=f"{posicao}:Mensalidade")
    r = cliente_http.post("/importar/verificar", data=dados, files=files, headers=PARCIAL)
    assert "escolhida por você" in r.text and "Texto onde deveria ser número" in r.text

    r = cliente_http.post("/importar/marcada", data={**dados, "arquivo_marcado": "atuais"}, files=files)
    assert r.status_code == 200
    aba = load_workbook(io.BytesIO(r.content)).worksheets[0]
    celula = aba.cell(3, posicao + 1)
    assert celula.value == "mil reais" and celula.comment


def test_arquivo_e_texto_juntos_sao_recusados(cliente_http, con, empresa, tabelas):
    _, csrf = empresa()
    historico, atuais = tabelas
    r = cliente_http.post(
        "/importar", data={"csrf": csrf, "colado_atuais": _colado(atuais)},
        files={"historico": ("h.csv", _csv(historico)), "atuais": ("a.csv", _csv(atuais))})
    assert r.status_code == 422 and "Use só um dos dois" in r.text and _total(con) == 0


# ---------- N2: parâmetros do modelo

@pytest.mark.parametrize("caso", ["normal", "nps_vazio_no_treino", "coluna_constante"])
def test_parametros_dao_o_mesmo_risco(caso):
    historico = validar(gerar_ficticios(600, True), True)
    atuais = validar(gerar_ficticios(200, False, semente=11), False)
    if caso == "nps_vazio_no_treino":
        historico["nps"] = np.nan
    if caso == "coluna_constante":
        historico["onboarding_concluido"] = 1.0
    resultado = treinar(historico)
    modelo = _copia(parametros(resultado.pipeline))  # ida e volta pelo JSON
    esperado = resultado.pipeline.predict_proba(variaveis(atuais))[:, 1]
    obtido = analisar_com(modelo, atuais).set_index("cliente_id")["risco"][atuais["cliente_id"]]
    np.testing.assert_allclose(obtido.to_numpy(), esperado, rtol=1e-12, atol=0)


def test_modelo_guarda_so_numeros(relatorio, tabelas):
    modelo = relatorio["modelo"]
    assert set(modelo) == {"variaveis", "preenchimento", "media", "escala", "coeficientes", "intercepto"}
    variaveis_ = len(modelo["variaveis"])
    for chave in ("preenchimento", "media", "escala", "coeficientes"):
        assert len(modelo[chave]) == variaveis_ and all(type(v) is float for v in modelo[chave])
    assert len(json.dumps(modelo)) < 2_000  # não cresce com o número de clientes
    assert not any(c in json.dumps(relatorio) for c in tabelas[0]["cliente_id"])


def test_sem_previsao_nao_guarda_modelo():
    pouco = gerar_relatorio(gerar_ficticios(60, True), gerar_ficticios(5, False))
    assert pouco["previsao"] is None and "modelo" not in pouco


def test_atualizar_usa_o_modelo_e_o_diagnostico_da_origem(relatorio, tabelas):
    base = _copia(relatorio)
    novo = atualizar_relatorio(base, tabelas[1], 7, "2026-01-01 00:00:00")
    assert novo["previsao"] == relatorio["previsao"]  # mesmos clientes, mesmo resultado
    assert novo["historico"] == base["historico"] and novo["modelo"] == base["modelo"]
    assert novo["atualizacao"] == {"analise_origem": 7, "treinado_em": "2026-01-01 00:00:00"}
    with pytest.raises(ErroNosDados):
        atualizar_relatorio(base, tabelas[1].assign(mrr=-1), 7, "2026-01-01 00:00:00")
    base["modelo"]["variaveis"] = base["modelo"]["variaveis"][:-1]  # versão antiga
    with pytest.raises(ErroNosDados, match="Reenvie o histórico"):
        atualizar_relatorio(base, tabelas[1], 7, "2026-01-01 00:00:00")


@pytest.mark.parametrize("entrada", ["arquivo", "colado"])
def test_atualizar(cliente_http, con, empresa, relatorio, conteudo_banco, entrada):
    empresa_id, csrf = empresa()
    origem = analises.salvar(con, empresa_id, "api", relatorio)
    novos = gerar_ficticios(8, False, semente=99)
    novos["cliente_id"] = [f"NOVO{i}" for i in range(8)]

    pagina = cliente_http.get("/atualizar")
    assert pagina.status_code == 200 and f"na análise {origem}" in pagina.text

    dados, files = {"csrf": csrf}, {"atuais": ("", b"")}
    if entrada == "colado":
        dados["colado_atuais"] = _colado(novos)
    else:
        files = {"atuais": ("a.csv", _csv(novos))}
    r = cliente_http.post("/atualizar/verificar", data=dados, files=files, headers=PARCIAL)
    assert r.status_code == 200 and "Gerar análise atualizada" in r.text and _total(con) == 1

    r = cliente_http.post("/atualizar", data=dados, files=files)
    assert r.status_code == 303, r.text
    nova = analises.obter(con, empresa_id)
    assert r.headers["location"] == f"/painel?analise={nova['id']}" and nova["id"] != origem
    assert nova["relatorio"]["atualizacao"]["analise_origem"] == origem
    assert nova["relatorio"]["atuais"]["clientes"] == 8
    assert nova["relatorio"]["historico"] == relatorio["historico"]
    for caminho in ("/painel", "/clientes", "/relatorio"):
        texto = cliente_http.get(caminho).text
        assert "atualizou só os clientes atuais" in texto and f"número {origem}" in texto, caminho

    # Uma atualização de uma atualização continua apontando para o treino.
    cliente_http.post("/atualizar", data=dados, files=files)
    assert analises.obter(con, empresa_id)["relatorio"]["atualizacao"]["analise_origem"] == origem
    assert "logins_30d_anteriores\t" not in conteudo_banco()


def test_atualizar_pede_confirmacao_e_mostra_erros(cliente_http, con, empresa, relatorio, tabelas):
    empresa_id, csrf = empresa()
    analises.salvar(con, empresa_id, "api", relatorio)
    atuais = tabelas[1].astype(object).copy()
    atuais["mrr"] = [f"R$ {i + 100},00" for i in range(len(atuais))]
    dados = {"csrf": csrf, "colado_atuais": _colado(atuais)}
    vazio = {"atuais": ("", b"")}
    r = cliente_http.post("/atualizar", data=dados, files=vazio)
    assert r.status_code == 200 and "confira como alguns valores" in r.text and _total(con) == 1
    assert cliente_http.post("/atualizar", data={**dados, "ciente": "1"}, files=vazio).status_code == 303

    atuais["mrr"] = "-5"
    r = cliente_http.post("/atualizar", data={"csrf": csrf, "colado_atuais": _colado(atuais)}, files=vazio)
    assert r.status_code == 422 and "Número negativo" in r.text and _total(con) == 2
    r = cliente_http.post("/atualizar", data={"csrf": csrf}, files=vazio)
    assert r.status_code == 422 and _total(con) == 2


def test_modelo_velho_avisa(cliente_http, con, empresa, relatorio):
    empresa_id, _ = empresa()
    analises.salvar(con, empresa_id, "api", relatorio)
    paginas = ("/atualizar", "/simular", "/esta-semana", "/painel")
    for caminho in paginas:
        assert "mais de 90 dias" not in cliente_http.get(caminho).text, caminho
    con.execute("UPDATE analises SET criada_em = '2025-01-01 12:00:00'")
    for caminho in paginas:
        texto = cliente_http.get(caminho).text
        assert "01/01/2025" in texto and "90 dias" in texto and "reenvie o histórico" in texto.lower(), caminho


def test_analise_antiga_sem_parametros(cliente_http, con, empresa, relatorio, tabelas):
    empresa_id, csrf = empresa()
    antiga = _copia(relatorio)
    del antiga["modelo"]
    analises.salvar(con, empresa_id, "api", antiga)
    for caminho in ("/atualizar", "/simular"):
        r = cliente_http.get(caminho)
        assert r.status_code == 200 and "não guardou o modelo" in r.text, caminho
        assert "envie o histórico e os clientes atuais uma vez" in r.text
        assert "<form id=\"envio\"" not in r.text and 'action="/simular"' not in r.text
    r = cliente_http.post("/atualizar", data={"csrf": csrf, "colado_atuais": _colado(tabelas[1])},
                          files={"atuais": ("", b"")})
    assert r.status_code == 422 and _total(con) == 1
    assert cliente_http.post("/simular", data={"csrf": csrf}).status_code == 422
    # A lista da semana e o painel continuam funcionando sem o modelo.
    assert "Para contatar (10)" in cliente_http.get("/esta-semana").text
    assert cliente_http.get("/painel").status_code == 200


def test_sem_nenhuma_analise(cliente_http, empresa):
    empresa()
    for caminho, frase in (("/atualizar", "Ainda não há um modelo"), ("/simular", "Ainda não há um modelo"),
                           ("/esta-semana", "Ainda não há análises")):
        r = cliente_http.get(caminho)
        assert r.status_code == 200 and frase in r.text, caminho


def test_usa_a_ultima_analise_com_previsao(cliente_http, con, empresa, relatorio):
    empresa_id, _ = empresa()
    com = analises.salvar(con, empresa_id, "api", relatorio)
    analises.salvar(con, empresa_id, "api",
                    gerar_relatorio(gerar_ficticios(60, True), gerar_ficticios(5, False)))
    assert f"na análise {com}" in cliente_http.get("/atualizar").text
    assert f"/clientes/situacao?analise={com}" in cliente_http.get("/esta-semana").text


# ---------- N3: simular

CLIENTE = {
    "meses_de_casa": "3", "mrr": "R$ 1.200,00", "usuarios_contratados": "20", "usuarios_ativos_30d": "2",
    "logins_30d": "5", "logins_30d_anteriores": "200", "funcionalidades_usadas": "1",
    "onboarding_concluido": "0", "chamados_90d": "6", "chamados_abertos": "4",
    "faturas_atrasadas_90d": "2", "nps": "3",
}


def test_simulacao_confere_com_a_analise(relatorio):
    verificacao = verificar_cliente(CLIENTE)
    resultado = simular(relatorio["modelo"], verificacao)
    direto = analisar_com(relatorio["modelo"], verificacao.dados).iloc[0]
    assert resultado["risco"] == pytest.approx(direto["risco"])
    assert resultado["mrr_em_risco"] == pytest.approx(1200 * direto["risco"])
    titulos = [c["titulo"] for c in resultado["cenarios"]]
    assert titulos[:3] == ["Implantação concluída", "Sem faturas atrasadas", "Sem chamados em aberto"]
    assert titulos[-1] == "Todas as mudanças acima juntas" and len(titulos) == 7
    for cenario in resultado["cenarios"]:
        assert cenario["diferenca"] == pytest.approx(cenario["risco"] - resultado["risco"])

    saudavel = {**CLIENTE, "onboarding_concluido": "1", "faturas_atrasadas_90d": "0", "nps": "",
                "chamados_abertos": "0", "logins_30d": "300", "usuarios_ativos_30d": "20"}
    assert simular(relatorio["modelo"], verificar_cliente(saudavel))["cenarios"] == []


def test_simular_na_tela_nao_salva_nada(cliente_http, con, empresa, relatorio, conteudo_banco):
    empresa_id, csrf = empresa()
    analises.salvar(con, empresa_id, "api", relatorio)
    formulario = cliente_http.get("/simular")
    assert formulario.status_code == 200 and all(f'name="{c.nome}"' in formulario.text for c in CAMPOS)
    antes = conteudo_banco().replace("\n", " ")
    r = cliente_http.post("/simular", data={"csrf": csrf, **CLIENTE})
    assert r.status_code == 200, r.text
    for frase in ("Risco de cancelar em 60 dias", "Principal sinal", "O que fazer", "O que muda se",
                  "Implantação concluída", "Sem faturas atrasadas", "estimativa, não uma causa",
                  'value="R$ 1.200,00"'):
        assert frase in r.text, frase
    assert conteudo_banco().replace("\n", " ") == antes


def test_simular_com_valores_errados(cliente_http, con, empresa, relatorio):
    empresa_id, csrf = empresa()
    analises.salvar(con, empresa_id, "api", relatorio)
    r = cliente_http.post("/simular", data={"csrf": csrf, **CLIENTE, "mrr": "abc", "nps": "12",
                                            "logins_30d": ""})
    assert r.status_code == 422 and "Corrija antes de simular" in r.text
    for frase in ("Texto onde deveria ser número", "Nota fora de 0 a 10", "Campo em branco"):
        assert frase in r.text, frase
    assert "Risco de cancelar" not in r.text
    r = cliente_http.post("/simular", data={"csrf": csrf, **CLIENTE, "usuarios_ativos_30d": "99"})
    assert r.status_code == 200 and "Mais usuários ativos" in r.text and "Risco de cancelar" in r.text
    r = cliente_http.post("/simular", data={"csrf": csrf, **CLIENTE, "nps": '"><script>x</script>'})
    assert "<script>x" not in r.text


# ---------- A3: esta semana

def _marcar(http, csrf, analise, linha, situacao, voltar="esta-semana"):
    return http.post(f"/clientes/situacao?analise={analise}",
                     data={"csrf": csrf, "linha": linha, "situacao": situacao, "voltar": voltar})


def test_esta_semana(cliente_http, con, empresa, relatorio):
    empresa_id, csrf = empresa()
    analise = analises.salvar(con, empresa_id, "api", relatorio)
    codigos = [c["cliente_id"] for c in relatorio["previsao"]["clientes"]]

    def secoes():
        texto = cliente_http.get("/esta-semana").text
        contatar, _, contatados = texto.partition("Já contatados")
        na_lista = lambda parte: [c for c in codigos if f">{c}</a></h3>" in parte]
        return texto, na_lista(contatar), na_lista(contatados)

    texto, contatar, contatados = secoes()
    assert contatar == codigos[:10] and contatados == []
    assert "receita em risco" in texto and "O que fazer:" in texto and "Há mais 20 sem contato" in texto
    assert [texto.index(f">{c}</a></h3>") for c in codigos[:10]] == sorted(
        texto.index(f">{c}</a></h3>") for c in codigos[:10])

    r = _marcar(cliente_http, csrf, analise, 0, "contatado")
    assert r.status_code == 303 and r.headers["location"] == "/esta-semana"
    _marcar(cliente_http, csrf, analise, 1, "resolvido")
    texto, contatar, contatados = secoes()
    assert contatar == codigos[2:12] and contatados == [codigos[0]]
    assert f">{codigos[1]}</a></h3>" not in texto and "1 resolvido fora da lista" in texto
    assert "Contatado em " in texto

    _marcar(cliente_http, csrf, analise, 0, "nenhuma")
    assert secoes()[1] == [codigos[0], *codigos[2:11]]
    # O destino do formulário não é livre.
    r = _marcar(cliente_http, csrf, analise, 0, "contatado", voltar="https://mal.example")
    assert r.headers["location"] == f"/clientes?analise={analise}#linha-0"


# ---------- segurança

def test_csrf_em_todo_post(cliente_http, con, empresa, relatorio, tabelas):
    empresa_id, _ = empresa()
    analises.salvar(con, empresa_id, "api", relatorio)
    dados = {"colado_atuais": _colado(tabelas[1]), "arquivo_marcado": "atuais"}
    for caminho in ("/atualizar", "/atualizar/verificar", "/atualizar/marcada", "/simular",
                    "/importar", "/importar/verificar", "/importar/marcada"):
        for csrf in ({}, {"csrf": "errado"}):
            r = cliente_http.post(caminho, data={**dados, **csrf}, files={"atuais": ("", b"")})
            assert r.status_code == 403, caminho
    assert _total(con) == 1


def test_isolamento_entre_empresas(cliente_http, con, empresa, relatorio, tabelas):
    acme, _ = empresa("Acme")
    alheia = analises.salvar(con, acme, "api", relatorio)
    beta, csrf = empresa("Beta")
    for caminho in ("/atualizar", "/simular", "/esta-semana"):
        texto = cliente_http.get(caminho).text
        assert "Ainda não há" in texto and relatorio["previsao"]["clientes"][0]["cliente_id"] not in texto
    r = cliente_http.post("/atualizar", data={"csrf": csrf, "colado_atuais": _colado(tabelas[1]),
                                              "empresa_id": acme}, files={"atuais": ("", b"")})
    assert r.status_code == 422 and _total(con) == 1
    assert cliente_http.post("/simular", data={"csrf": csrf, **CLIENTE}).status_code == 422
    assert _marcar(cliente_http, csrf, alheia, 0, "contatado").status_code == 404
    assert con.execute("SELECT COUNT(*) FROM acompanhamento").fetchone()[0] == 0
    assert analises.obter(con, beta) is None


def test_admin_e_visitante_ficam_fora(cliente_http, criar_usuario, entrar_como):
    for caminho in ("/atualizar", "/simular", "/esta-semana"):
        r = cliente_http.get(caminho)
        assert r.status_code == 303 and r.headers["location"] == "/entrar", caminho
    entrar_como(criar_usuario("adm@a.com"))
    for caminho in ("/atualizar", "/simular", "/esta-semana"):
        assert cliente_http.get(caminho).status_code == 403, caminho


def test_telas_novas_sem_estilo_nem_script_inline():
    import re

    from web.paginas import PASTA
    modelos = PASTA / "templates"
    nomes = ["_colar.html", "_modelo.html", "_origem.html", "importar/_arquivos.html",
             "atualizar/index.html", "atualizar/_resultado.html", "simular/index.html", "semana/index.html"]
    for nome in nomes:
        texto = (modelos / nome).read_text(encoding="utf-8")
        assert not re.search(r"\s(style|on[a-z]+)\s*=", texto, re.I), nome
        assert "|safe" not in texto.replace(" ", ""), nome


# ---------- limites e valores de referência

def test_resposta_da_api_cabe_com_o_modelo(cliente_http, con, empresa):
    """10.000 clientes (o teto da Vercel) com códigos de 64 caracteres."""
    empresa_id, _ = empresa()
    chave = {"Authorization": f"Bearer {criar_chave_api(con, empresa_id, 'Teste')}"}
    grande = relatorio_demonstracao()
    modelo_cliente = grande["previsao"]["clientes"][0]
    grande["previsao"]["clientes"] = [
        {**modelo_cliente, "cliente_id": f"{i:05d}".ljust(64, "é")} for i in range(10_000)]
    numero = analises.salvar(con, empresa_id, "api", grande)
    r = cliente_http.get(f"/api/v1/analises/{numero}", headers=chave)
    assert r.status_code == 200 and len(r.content) < 4_500_000
    assert "modelo" in r.json()["relatorio"]
    for caminho in ("/painel", "/clientes", "/esta-semana", "/simular", "/atualizar"):
        assert len(cliente_http.get(caminho).content) < 2_000_000, caminho


@pytest.mark.skipif(not EXEMPLOS.is_dir(), reason="precisa dos arquivos da empresa de teste")
def test_empresa_teste_continua_igual(cliente_http, con, empresa):
    empresa_id, csrf = empresa()
    historico = (EXEMPLOS / "1_historico.xlsx").read_bytes()
    atuais = (EXEMPLOS / "2_clientes_atuais.xlsx").read_bytes()
    r = cliente_http.post("/importar", data={"csrf": csrf},
                          files={"historico": ("h.xlsx", historico), "atuais": ("a.xlsx", atuais)})
    assert r.status_code == 303, r.text
    referencia = analises.obter(con, empresa_id)["relatorio"]
    assert round(referencia["atuais"]["mrr"]) == 97_566
    assert round(referencia["previsao"]["mrr_em_risco"]) == 18_101

    # Atualizar com a mesma lista, agora colada, dá os mesmos números.
    linhas = load_workbook(io.BytesIO(atuais), read_only=True, data_only=True).worksheets[0]
    texto = "\n".join("\t".join("" if v is None else str(v).replace(".", ",") if isinstance(v, float)
                                else str(v) for v in linha) for linha in linhas.iter_rows(values_only=True))
    r = cliente_http.post("/atualizar", data={"csrf": csrf, "colado_atuais": texto},
                          files={"atuais": ("", b"")})
    assert r.status_code == 303, r.text
    nova = analises.obter(con, empresa_id)["relatorio"]
    assert nova["previsao"] == referencia["previsao"] and nova["atuais"] == referencia["atuais"]
    painel = cliente_http.get("/painel").text
    assert "R$ 97.566" in painel and "R$ 18.101" in painel
