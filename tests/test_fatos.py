"""A1: o motivo com os números do próprio cliente."""
import csv
import io
import json

import pandas as pd
import pytest

from estanque import relatorio as modulo_relatorio
from estanque.dados import gerar_ficticios
from estanque.fatos import escolher, frases
from estanque.modelo import FUROS, analisar_com
from estanque.relatorio import atualizar_relatorio, gerar_relatorio, relatorio_demonstracao
from web import analises
from web.formatos import motivo
from web.seguranca import criar_chave_api

LIMITE = 4_500_000
CLIENTE = {
    "meses_de_casa": 12, "mrr": 500, "usuarios_contratados": 20, "usuarios_ativos_30d": 4,
    "logins_30d": 38, "logins_30d_anteriores": 95, "funcionalidades_usadas": 4,
    "onboarding_concluido": 0, "chamados_90d": 0, "chamados_abertos": 0,
    "faturas_atrasadas_90d": 3, "nps": None,
}
SEM_PESO = dict.fromkeys(FUROS, 0.0)


@pytest.fixture(scope="module")
def demonstracao():
    return relatorio_demonstracao()


def _frases(furo, pesos, **mudancas):
    return frases(escolher({**CLIENTE, **mudancas}, {**SEM_PESO, **pesos}, furo, FUROS))


def test_o_furo_principal_vem_primeiro():
    assert _frases("Baixo uso", {"variacao_logins": 2.0, "uso_das_licencas": 1.0}) == [
        "Os acessos caíram 60% (de 95 para 38 em 30 dias)",
        "4 de 20 licenças em uso", "Implantação não concluída"]
    assert _frases("Pagamento", {"faturas_atrasadas_90d": 3.0, "variacao_logins": 1.0})[:2] == [
        "3 faturas atrasadas em 90 dias", "Os acessos caíram 60% (de 95 para 38 em 30 dias)"]
    assert _frases("Implantação", {"onboarding_pendente": 1.0})[0] == "Implantação não concluída"


def test_so_fatos_que_os_dados_sustentam():
    bom = dict(usuarios_ativos_30d=20, logins_30d=95, onboarding_concluido=1,
               faturas_atrasadas_90d=0, nps=9)
    assert _frases("Sem furo claro", {}, **bom) == []
    # Queda pequena, ou acesso que subiu, não vira comparação.
    for agora in (94, 120):
        assert _frases("Sem furo claro", {}, **{**bom, "logins_30d": agora}) == []
    # A queda é arredondada para baixo: quase tudo não vira "100%".
    assert "caíram 99%" in _frases("Sem furo claro", {}, **{**bom, "logins_30d": 1,
                                                           "logins_30d_anteriores": 1000})[0]
    assert _frases("Sem furo claro", {}, **{**bom, "logins_30d": 0, "logins_30d_anteriores": 0}) == [
        "Nenhum acesso nos últimos 60 dias"]
    # Cliente sem nota em "Satisfação": não se fala de uma avaliação que não existe.
    assert _frases("Satisfação", {"nps": .01}, **{**bom, "nps": float("nan")}) == ["Sem nota de satisfação"]
    assert _frases("Satisfação", {"nps": 1}, **{**bom, "nps": 7.5}) == ["Nota de satisfação 7,5, de 0 a 10"]
    assert _frases("Baixo uso", {"logins_por_usuario": 1}, **{**bom, "logins_30d": 95}) == [
        "95 acessos em 30 dias para 20 licenças"]


def test_analise_guarda_no_maximo_tres_e_as_antigas_ficam_com_o_texto_de_hoje(demonstracao):
    clientes = demonstracao["previsao"]["clientes"]
    assert all(len(c["fatos"]) <= 3 for c in clientes)
    assert sum(bool(c["fatos"]) for c in clientes) > len(clientes) * .8
    com = next(c for c in clientes if c["fatos"])
    assert motivo(com) == ". ".join(frases(com["fatos"])) + "."
    antigo = {k: v for k, v in com.items() if k != "fatos"}
    antigo["furo_principal"] = "Pagamento"
    assert motivo(antigo).startswith("O histórico de atrasos nas faturas é o principal sinal")
    json.dumps(demonstracao, allow_nan=False)


def _clientes_do_csv(texto):
    return list(csv.DictReader(io.StringIO(texto.lstrip("﻿"), newline=""), delimiter=";"))


def test_fatos_em_todas_as_telas_e_entradas(cliente_http, con, criar_usuario, entrar_como):
    csrf = entrar_como(criar_usuario("c@a.com", "Acme"))
    empresa = con.execute("SELECT id FROM empresas").fetchone()[0]
    historico, atuais = gerar_ficticios(600, True), gerar_ficticios(20, False, semente=7)
    base = gerar_relatorio(historico, atuais)
    atualizada = atualizar_relatorio(base, atuais, 1, "2026-01-01 00:00:00")
    assert atualizada["previsao"]["clientes"] == base["previsao"]["clientes"]
    primeiro = base["previsao"]["clientes"][0]
    esperado = motivo(primeiro)
    assert primeiro["fatos"] and esperado.endswith(".")

    id_ = analises.salvar(con, empresa, "arquivo", base)
    for caminho in ("/clientes", "/esta-semana", "/relatorio"):
        assert esperado in cliente_http.get(caminho).text, caminho
    pagina = cliente_http.get(f"/cliente?analise={id_}&linha=0").text
    assert all(f"<li>{f}</li>" in pagina for f in frases(primeiro["fatos"]))
    linha = _clientes_do_csv(cliente_http.get("/clientes.csv").content.decode("utf-8-sig"))[0]
    assert linha["Motivo"] == esperado

    simulado = {c: "" if v is None else str(v) for c, v in CLIENTE.items()}
    r = cliente_http.post("/simular", data={"csrf": csrf, **simulado})
    assert "3 faturas atrasadas em 90 dias" in r.text

    chave = {"Authorization": f"Bearer {criar_chave_api(con, empresa, 'Teste')}"}
    registros = lambda t: t.astype(object).where(t.notna(), None).to_dict("records")
    r = cliente_http.post("/api/v1/analises", headers=chave,
                          json={"historico": registros(historico), "atuais": registros(atuais)})
    assert r.status_code == 201, r.text
    assert r.json()["relatorio"]["previsao"]["clientes"][0]["fatos"] == primeiro["fatos"]


def test_motivo_no_csv_nao_vira_formula(demonstracao):
    from web.formatos import csv_clientes
    cliente = {**demonstracao["previsao"]["clientes"][0], "fatos": [], "motivo": "=1+1"}
    assert _clientes_do_csv(csv_clientes([cliente]).decode("utf-8-sig"))[0]["Motivo"] == "'=1+1"


def test_maximo_de_clientes_cabe_na_resposta(cliente_http, con, criar_usuario, monkeypatch, demonstracao):
    """10.000 clientes, o teto da Vercel, com códigos de 64 caracteres e os maiores fatos."""
    criar_usuario("c@a.com", "Acme")
    empresa = con.execute("SELECT id FROM empresas").fetchone()[0]
    chave = {"Authorization": f"Bearer {criar_chave_api(con, empresa, 'Teste')}"}
    pior = {
        "furo_principal": "Pagamento", "risco": .12345678901234568, "mrr": 999999.99,
        "mrr_em_risco": 123456.78901234567,
        "acao_sugerida": "Verificar cobrança: cartão vencido, boleto ou dificuldade financeira.",
    }
    fatos = [["acessos", 999999999, 999999998], ["licencas", 999999999, 999999999],
             ["chamados_abertos", 999999999]]

    def medir(letra):
        clientes = [{"cliente_id": f"{i:05d}".ljust(64, letra), **pior, "fatos": fatos}
                    for i in range(10_000)]
        cortados = modulo_relatorio._caber(clientes, 4_400_000)
        relatorio = {**demonstracao, "previsao": {**demonstracao["previsao"], "clientes": cortados}}
        numero = analises.salvar(con, empresa, "api", relatorio)
        r = cliente_http.get(f"/api/v1/analises/{numero}", headers=chave)
        return len(r.content), sum("fatos" in c for c in cortados), cortados

    tamanho, com_fatos, _ = medir("a")
    assert tamanho < LIMITE and com_fatos == 10_000
    tamanho, com_fatos, clientes = medir("é")  # 128 bytes por código
    assert tamanho < LIMITE and com_fatos > 9_000
    # Sai do fim: quem tem mais receita em risco continua com os fatos.
    assert "fatos" in clientes[0] and "fatos" not in clientes[-1]


def test_na_vercel_o_relatorio_respeita_o_orcamento(monkeypatch, demonstracao):
    atuais = pd.DataFrame([{"cliente_id": f"C{i}", **CLIENTE} for i in range(50)]).astype(
        {c: float for c in CLIENTE})
    sem_limite = analisar_com(demonstracao["modelo"], atuais)
    assert sem_limite["fatos"].map(bool).all()
    monkeypatch.setattr(modulo_relatorio, "MAX_BYTES_CLIENTES", 1_000)
    previsao = modulo_relatorio._previsao(demonstracao["modelo"], atuais, {})
    assert not any("fatos" in c for c in previsao["clientes"])
    assert motivo(previsao["clientes"][0])  # sem fatos, vale o texto geral
