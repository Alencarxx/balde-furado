import json

import pytest

from estanque.dados import gerar_ficticios
from estanque.relatorio import gerar_relatorio, relatorio_demonstracao
from tests.conftest import SENHA
from web import analises
from web.seguranca import (autenticar, conferir_senha, criar_chave_api, empresa_da_chave,
                           gerar_hash_senha)


def test_relatorio_e_json_valido():
    r = relatorio_demonstracao()
    json.dumps(r, allow_nan=False)
    assert len(r["previsao"]["clientes"]) == r["atuais"]["clientes"] == 300


def test_relatorio_sem_previsao_quando_ha_poucos_dados():
    r = gerar_relatorio(gerar_ficticios(100, True), gerar_ficticios(10, False))
    assert r["previsao"] is None and "diagnóstico" in r["aviso"]
    json.dumps(r, allow_nan=False)


def test_senha():
    guardado = gerar_hash_senha("uma senha bem longa")
    assert conferir_senha("uma senha bem longa", guardado)
    assert not conferir_senha("outra senha qualquer", guardado)
    with pytest.raises(ValueError):
        gerar_hash_senha("curta")


def test_bloqueia_apos_varias_falhas(con, criar_usuario):
    criar_usuario("a@a.com", "Acme")
    assert autenticar(con, "A@a.com ", SENHA, "1.1.1.1")
    for _ in range(5):
        assert autenticar(con, "a@a.com", "errada", "1.1.1.1") is None
    assert autenticar(con, "a@a.com", SENHA, "1.1.1.1") is None


def test_sem_sessao_vai_para_entrar(cliente_http):
    r = cliente_http.get("/")
    assert r.status_code == 303 and r.headers["location"] == "/entrar"
    assert "default-src 'self'" in r.headers["content-security-policy"]


def test_inicio_por_papel_e_senha_provisoria(cliente_http, criar_usuario, entrar_como):
    for id_, destino in [(criar_usuario("adm@a.com"), "/admin/inicio"),
                         (criar_usuario("c@a.com", "Acme"), "/painel"),
                         (criar_usuario("n@a.com", "Acme", trocar_senha=1), "/trocar-senha")]:
        entrar_como(id_)
        assert cliente_http.get("/").headers["location"] == destino


def test_empresa_desativada_perde_o_acesso(cliente_http, con, criar_usuario, entrar_como):
    entrar_como(criar_usuario("c@a.com", "Acme"))
    con.execute("UPDATE empresas SET ativa = 0")
    assert cliente_http.get("/").headers["location"] == "/entrar"


def test_analise_nao_vaza_entre_empresas(con, criar_usuario):
    criar_usuario("a@a.com", "A"), criar_usuario("b@b.com", "B")
    id_ = analises.salvar(con, 1, "api", {"x": 1})
    assert analises.obter(con, 1, id_)["relatorio"] == {"x": 1}
    assert analises.obter(con, 2, id_) is None and analises.obter(con, 2) is None
    assert not analises.apagar(con, 2, id_)


def test_chave_api_guardada_so_como_hash(con, criar_usuario):
    criar_usuario("a@a.com", "A")
    chave = criar_chave_api(con, 1, "Teste")
    assert chave not in str([tuple(l) for l in con.execute("SELECT * FROM chaves_api")])

    class Pedido:
        headers = {"authorization": f"Bearer {chave}"}
    assert empresa_da_chave(Pedido, con) == 1
    con.execute("UPDATE chaves_api SET revogada_em = CURRENT_TIMESTAMP")
    with pytest.raises(Exception, match="401"):
        empresa_da_chave(Pedido, con)


def test_recusa_envio_grande(cliente_http):
    assert cliente_http.post("/x", content=b"0" * (20 * 1024 * 1024 + 1)).status_code == 413


def test_erros_em_pagina_propria(cliente_http, criar_usuario, entrar_como):
    r = cliente_http.get("/nao-existe")
    assert r.status_code == 404 and "Página não encontrada" in r.text
    assert cliente_http.get("/api/nao-existe").json()["detail"] == "Not Found"
    entrar_como(criar_usuario("c@a.com", "Acme"))
    r = cliente_http.get("/painel?analise=abc")
    assert r.status_code == 422 and "valor inválido" in r.text
