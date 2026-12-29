"""Publicação na Vercel: configuração, limites e o que muda atrás do proxy dela."""
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

from estanque.dados import gerar_ficticios
from tests.conftest import SENHA
from web.rotas import acesso
from web.seguranca import criar_chave_api

# `web.app` como módulo, sem criar o banco: os testes trocam NA_VERCEL nele.
modulo_app = importlib.import_module("web.app")
RAIZ = Path(__file__).resolve().parents[1]


def _pacotes(arquivo):
    """{nome: restrição} das linhas de um requirements, sem os `-r`."""
    linhas = (RAIZ / arquivo).read_text(encoding="utf-8").splitlines()
    return _nomes(linha for linha in linhas if linha.strip() and not linha.startswith(("-", "#")))


def _nomes(linhas):
    partes = (re.match(r"([A-Za-z0-9_.\-]+(?:\[\w+\])?)(.*)", linha.strip()) for linha in linhas)
    return {p[1].lower(): p[2].strip() for p in partes}


def _pyproject():
    return tomllib.loads((RAIZ / "pyproject.toml").read_text(encoding="utf-8"))


def test_dependencias_da_vercel_acompanham_os_requirements():
    vercel = _nomes(_pyproject()["project"]["dependencies"])
    web, streamlit = _pacotes("requirements-web.txt"), _pacotes("requirements.txt")
    assert set(web) - {"uvicorn"} <= set(vercel)
    assert not {"streamlit", "pyarrow", "uvicorn", "pytest"} & set(vercel)
    for nome, versao in streamlit.items():
        if nome != "streamlit" and versao:
            assert vercel[nome] == versao, nome


def test_streamlit_continua_no_requirements():
    """Qualquer um destes teria prioridade sobre o requirements.txt no Community Cloud."""
    for nome in ["uv.lock", "Pipfile", "environment.yml"]:
        assert not (RAIZ / nome).exists(), nome
    assert "streamlit" in _pacotes("requirements.txt")


def test_entrada_e_configuracao():
    assert _pyproject()["tool"]["vercel"]["entrypoint"] == "web.app:app"
    configuracao = json.loads((RAIZ / "vercel.json").read_text(encoding="utf-8"))
    [(entrada, opcoes)] = configuracao["functions"].items()
    assert entrada == "web/app.py" and (RAIZ / entrada).is_file()
    for pasta in ["dados", "exemplos", "tests", ".venv"]:
        assert pasta in opcoes["excludeFiles"]
    assert len(opcoes["excludeFiles"]) <= 256  # limite do esquema do vercel.json


@pytest.mark.skipif(not shutil.which("git"), reason="precisa do git para ler o .vercelignore")
def test_vercelignore():
    def listar(*opcoes):
        saida = subprocess.run(["git", "ls-files", "--cached", "--others", *opcoes], cwd=RAIZ,
                               capture_output=True, text=True, check=True).stdout
        return set(saida.splitlines())

    ignorados = listar("--ignored", "--exclude-from=.vercelignore")
    assert {"app.py", "requirements.txt", "tests/test_vercel.py", "docs/vercel.md"} <= ignorados
    do_sistema = {nome for nome in listar("--exclude-standard")
                  if nome.startswith(("web/", "estanque/")) or nome in ("pyproject.toml", "vercel.json")}
    assert {"web/app.py", "web/templates/base.html", "web/static/estilo.css"} <= do_sistema
    assert not do_sistema & ignorados


@pytest.mark.parametrize("vercel,linhas,megas", [("", 50_000, 20), ("1", 10_000, 4)])
def test_limites_por_ambiente(vercel, linhas, megas):
    """Os limites são lidos ao importar; por isso, um processo novo para cada ambiente."""
    codigo = ("import json, web.app as a; from web.rotas import api; e = a.app.openapi();"
              "print(json.dumps([a.MAX_CORPO, api.MAX_LINHAS,"
              " e['paths']['/api/v1/analises']['post']['description']]))")
    saida = subprocess.run([sys.executable, "-c", codigo], cwd=RAIZ, check=True, capture_output=True,
                           text=True, env={**os.environ, "VERCEL": vercel}).stdout
    corpo, maximo, descricao = json.loads(saida)
    assert corpo == megas * 1024 * 1024 and maximo == linhas
    assert f"{linhas // 1000}.000 clientes" in descricao and f"{megas} MB" in descricao


def test_recusa_envio_acima_do_limite(cliente_http):
    megas = modulo_app.MAX_CORPO_MB
    r = cliente_http.post("/x", content=b"0" * (megas * 1024 * 1024 + 1))
    assert r.status_code == 413 and f"{megas} MB" in r.json()["detail"]


def test_hsts_so_na_vercel(cliente_http, monkeypatch):
    monkeypatch.setattr(modulo_app, "NA_VERCEL", False)
    assert "strict-transport-security" not in cliente_http.get("/saude").headers
    monkeypatch.setattr(modulo_app, "NA_VERCEL", True)
    assert cliente_http.get("/saude").headers["strict-transport-security"] == "max-age=63072000"


@pytest.mark.parametrize("na_vercel,cabecalho,esperado", [
    (False, "6.6.6.6", "10.0.0.1"),
    (True, "203.0.113.7", "203.0.113.7"),
    (True, "6.6.6.6, 203.0.113.7", "203.0.113.7"),
    (True, None, "10.0.0.1"),
])
def test_ip_do_visitante(monkeypatch, na_vercel, cabecalho, esperado):
    monkeypatch.setattr(acesso, "NA_VERCEL", na_vercel)
    pedido = SimpleNamespace(headers={"x-forwarded-for": cabecalho} if cabecalho else {},
                             client=SimpleNamespace(host="10.0.0.1"))
    assert acesso._ip(pedido) == esperado


def _entrar(http, senha, **cabecalhos):
    http.cookies.clear()
    return http.post("/entrar", data={"email": "a@a.com", "senha": senha}, headers=cabecalhos)


@pytest.mark.parametrize("na_vercel", [False, True])
def test_limite_de_tentativas_atras_do_proxy(cliente_http, criar_usuario, monkeypatch, na_vercel):
    monkeypatch.setattr(acesso, "NA_VERCEL", na_vercel)
    criar_usuario("a@a.com", "Acme")
    for numero in range(5):
        # Fora da Vercel, trocar o cabeçalho a cada tentativa não pode burlar o limite.
        endereco = "203.0.113.7" if na_vercel else f"203.0.113.{numero}"
        _entrar(cliente_http, "errada", **{"x-forwarded-for": endereco})
    r = _entrar(cliente_http, SENHA, **{"x-forwarded-for": "203.0.113.7"})
    assert r.status_code == 401
    # Na Vercel, o bloqueio vale para aquele visitante, não para o proxy (e todos os outros).
    r = _entrar(cliente_http, SENHA, **{"x-forwarded-for": "198.51.100.9"})
    assert r.status_code == (303 if na_vercel else 401)


def test_origem_no_endereco_publicado(cliente_http, criar_usuario, monkeypatch):
    monkeypatch.setattr(acesso, "NA_VERCEL", True)
    criar_usuario("a@a.com", "Acme")
    host = "estanque.vercel.app"
    r = _entrar(cliente_http, SENHA, host=host, origin=f"https://{host}")
    assert r.status_code == 303
    r = _entrar(cliente_http, SENHA, host=host, origin="https://malicioso.example",
                **{"x-forwarded-host": "malicioso.example"})
    assert r.status_code == 403


@pytest.mark.parametrize("lista", ["historico", "atuais"])
def test_cliente_id_longo(cliente_http, con, criar_usuario, lista):
    criar_usuario("a@a.com", "Acme")
    empresa_id = con.execute("SELECT id FROM empresas").fetchone()[0]
    cabecalhos = {"Authorization": f"Bearer {criar_chave_api(con, empresa_id, 'Teste')}"}

    def linhas(historico):
        tabela = gerar_ficticios(2, historico).drop(
            columns=["data_foto", "tipo_cancelamento"], errors="ignore")
        return tabela.astype(object).where(tabela.notna(), None).to_dict("records")

    dados = {"historico": linhas(True), "atuais": linhas(False)}
    dados[lista][1]["cliente_id"] = "é" * 64
    assert cliente_http.post("/api/v1/analises", json=dados, headers=cabecalhos).status_code == 201

    dados[lista][1]["cliente_id"] = "é" * 65
    r = cliente_http.post("/api/v1/analises", json=dados, headers=cabecalhos)
    assert r.status_code == 422
    assert r.json()["detail"] == f"{lista}.1.cliente_id — use até 64 caracteres."
    [problema] = r.json()["problemas"]
    assert (problema["arquivo"], problema["linha"], problema["coluna"]) == (lista, 2, "cliente_id")
    assert problema["valor"] is None and r.json()["total_problemas"] == 1
