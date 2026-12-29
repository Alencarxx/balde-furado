"""Use ESTANQUE_TESTE_POSTGRES para exercitar o Postgres em esquemas isolados."""
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone

import psycopg
import pytest
from fastapi import Response
from fastapi.testclient import TestClient

from estanque.relatorio import MAX_CORPO_MB, MAX_LINHAS
from web import analises
from web.app import app
from web.banco import conectar, criar_esquema
from web.seguranca import abrir_sessao


def test_vercel_sem_postgres_recusa_inicio(monkeypatch, tmp_path):
    for nome in ("DATABASE_URL", "POSTGRES_URL"):
        monkeypatch.delenv(nome, raising=False)
    monkeypatch.setenv("VERCEL", "1")
    arquivo = tmp_path / "nao-criar.db"
    monkeypatch.setenv("ESTANQUE_BANCO", str(arquivo))
    with pytest.raises(RuntimeError, match="DATABASE_URL.*POSTGRES_URL"):
        with TestClient(app):
            pytest.fail("Iniciou sem Postgres na Vercel")
    assert not arquivo.exists()


def test_cookie_secure_na_vercel(con, criar_usuario, monkeypatch):
    usuario_id = criar_usuario("admin@exemplo.com")
    monkeypatch.setenv("VERCEL", "1")
    resposta = Response()
    abrir_sessao(con, resposta, usuario_id)
    assert "Secure" in resposta.headers["set-cookie"]


def test_limites_da_importacao(cliente_http, criar_usuario, entrar_como):
    entrar_como(criar_usuario("cliente@exemplo.com", "Acme"))
    pagina = cliente_http.get("/importar")
    linhas = f"{MAX_LINHAS:,}".replace(",", ".")
    assert f"até {linhas} clientes por arquivo e {MAX_CORPO_MB} MB por envio" in pagina.text


def test_ids_grandes_horario_utc_e_autocommit(con):
    empresa_id = 2**40
    nome = "Teste ? %s CURRENT_TIMESTAMP"
    if isinstance(con, psycopg.Connection):
        con.execute("SET TIME ZONE 'America/Sao_Paulo'")
    con.execute("INSERT INTO empresas (id, nome) VALUES (?, ?)", (empresa_id, nome))
    numero = analises.salvar(con, empresa_id, "api", {"valor": "ação"})
    with closing(conectar()) as outra:
        linha = outra.execute("SELECT nome, criada_em FROM empresas WHERE id = ?", (empresa_id,)).fetchone()
        assert linha[0] == linha["nome"] == nome
        assert dict(linha)["criada_em"] == tuple(linha)[1]
        resultado = analises.obter(outra, empresa_id)
        assert resultado["id"] == numero and resultado["relatorio"] == {"valor": "ação"}
        for texto in [linha["criada_em"], resultado["criada_em"]]:
            instante = datetime.strptime(texto, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
            assert abs((datetime.now(timezone.utc) - instante).total_seconds()) < 60


@pytest.mark.skipif(not os.getenv("ESTANQUE_TESTE_POSTGRES"), reason="Requer Postgres")
def test_postgres_url_e_inicializacao_concorrente(banco_teste, monkeypatch):
    monkeypatch.setenv("POSTGRES_URL", os.environ["DATABASE_URL"])
    monkeypatch.delenv("DATABASE_URL")
    monkeypatch.setenv("VERCEL", "1")
    with ThreadPoolExecutor(max_workers=4) as executor:
        tarefas = [executor.submit(criar_esquema) for _ in range(4)]
        for tarefa in tarefas:
            tarefa.result()
    with closing(conectar()) as con:
        assert isinstance(con, psycopg.Connection)
        assert con.autocommit and con.prepare_threshold is None
        assert con.execute("SELECT COUNT(*) FROM empresas").fetchone()[0] == 0
        assert con.execute("SELECT current_schema()").fetchone()[0].startswith("teste_")
