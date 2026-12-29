"""Banco SQLite. O caminho vem de ESTANQUE_BANCO."""
import os
import sqlite3
from pathlib import Path

ESQUEMA = """
CREATE TABLE IF NOT EXISTS empresas (
    id INTEGER PRIMARY KEY, nome TEXT NOT NULL UNIQUE,
    ativa INTEGER NOT NULL DEFAULT 1, criada_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS usuarios (
    id INTEGER PRIMARY KEY, empresa_id INTEGER REFERENCES empresas(id),
    nome TEXT NOT NULL, email TEXT NOT NULL UNIQUE, senha_hash TEXT NOT NULL,
    papel TEXT NOT NULL CHECK (papel IN ('admin', 'cliente')),
    ativo INTEGER NOT NULL DEFAULT 1, trocar_senha INTEGER NOT NULL DEFAULT 1,
    criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK ((papel = 'admin') = (empresa_id IS NULL)));
CREATE TABLE IF NOT EXISTS sessoes (
    token_hash TEXT PRIMARY KEY, usuario_id INTEGER NOT NULL REFERENCES usuarios(id),
    csrf TEXT NOT NULL, expira_em REAL NOT NULL);
CREATE TABLE IF NOT EXISTS falhas_login (chave TEXT NOT NULL, quando REAL NOT NULL);
CREATE INDEX IF NOT EXISTS falhas_por_chave ON falhas_login (chave, quando);
CREATE TABLE IF NOT EXISTS chaves_api (
    id INTEGER PRIMARY KEY, empresa_id INTEGER NOT NULL REFERENCES empresas(id),
    nome TEXT NOT NULL, prefixo TEXT NOT NULL, chave_hash TEXT NOT NULL UNIQUE,
    criada_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, revogada_em TEXT, ultimo_uso TEXT);
CREATE TABLE IF NOT EXISTS analises (
    id INTEGER PRIMARY KEY, empresa_id INTEGER NOT NULL REFERENCES empresas(id),
    origem TEXT NOT NULL CHECK (origem IN ('arquivo', 'api')),
    criada_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, relatorio TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS auditoria (
    id INTEGER PRIMARY KEY, quando TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    usuario_id INTEGER, empresa_id INTEGER, acao TEXT NOT NULL, detalhe TEXT NOT NULL DEFAULT '');
"""


def conectar() -> sqlite3.Connection:
    caminho = Path(os.environ.get("ESTANQUE_BANCO", "dados/estanque.db"))
    caminho.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(caminho, isolation_level=None, check_same_thread=False, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def criar_esquema() -> None:
    con = conectar()
    try:
        con.execute("PRAGMA journal_mode = WAL")
        con.executescript(ESQUEMA)
    finally:
        con.close()


def banco():
    """Dependência do FastAPI: uma conexão por requisição, em autocommit."""
    con = conectar()
    try:
        yield con
    finally:
        con.close()


def auditar(con, acao: str, usuario_id=None, empresa_id=None, detalhe: str = "") -> None:
    """Nunca coloque senhas, chaves ou dados dos clientes finais em `detalhe`."""
    con.execute(
        "INSERT INTO auditoria (usuario_id, empresa_id, acao, detalhe) VALUES (?, ?, ?, ?)",
        (usuario_id, empresa_id, acao, detalhe),
    )
