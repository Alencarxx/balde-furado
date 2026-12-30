"""Postgres com DATABASE_URL ou POSTGRES_URL, SQLite local com ESTANQUE_BANCO."""
import os
import sqlite3
from pathlib import Path

import psycopg
from fastapi import Request

ESQUEMA = """
CREATE TABLE IF NOT EXISTS empresas (
    id {id} PRIMARY KEY, nome TEXT NOT NULL UNIQUE,
    ativa INTEGER NOT NULL DEFAULT 1, criada_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS usuarios (
    id {id} PRIMARY KEY, empresa_id BIGINT REFERENCES empresas(id),
    nome TEXT NOT NULL, email TEXT NOT NULL UNIQUE, senha_hash TEXT NOT NULL,
    papel TEXT NOT NULL CHECK (papel IN ('admin', 'cliente')),
    ativo INTEGER NOT NULL DEFAULT 1, trocar_senha INTEGER NOT NULL DEFAULT 1,
    criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK ((papel = 'admin') = (empresa_id IS NULL)));
CREATE TABLE IF NOT EXISTS sessoes (
    token_hash TEXT PRIMARY KEY, usuario_id BIGINT NOT NULL REFERENCES usuarios(id),
    csrf TEXT NOT NULL, expira_em DOUBLE PRECISION NOT NULL);
CREATE TABLE IF NOT EXISTS falhas_login (chave TEXT NOT NULL, quando DOUBLE PRECISION NOT NULL);
CREATE INDEX IF NOT EXISTS falhas_por_chave ON falhas_login (chave, quando);
CREATE TABLE IF NOT EXISTS chaves_api (
    id {id} PRIMARY KEY, empresa_id BIGINT NOT NULL REFERENCES empresas(id),
    nome TEXT NOT NULL, prefixo TEXT NOT NULL, chave_hash TEXT NOT NULL UNIQUE,
    criada_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, revogada_em TEXT, ultimo_uso TEXT);
CREATE TABLE IF NOT EXISTS analises (
    id {id} PRIMARY KEY, empresa_id BIGINT NOT NULL REFERENCES empresas(id),
    origem TEXT NOT NULL CHECK (origem IN ('arquivo', 'api')),
    criada_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, relatorio TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS auditoria (
    id {id} PRIMARY KEY, quando TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    usuario_id BIGINT, empresa_id BIGINT, acao TEXT NOT NULL, detalhe TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS acompanhamento (
    empresa_id BIGINT NOT NULL REFERENCES empresas(id), cliente_id TEXT NOT NULL,
    situacao TEXT NOT NULL CHECK (situacao IN ('contatado', 'resolvido')),
    atualizado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, usuario_id BIGINT,
    PRIMARY KEY (empresa_id, cliente_id));
CREATE TABLE IF NOT EXISTS verificacoes (
    analise_id BIGINT PRIMARY KEY REFERENCES analises(id) ON DELETE CASCADE,
    empresa_id BIGINT NOT NULL REFERENCES empresas(id),
    criada_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, resultado TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS recuperacoes (
    token_hash TEXT PRIMARY KEY, usuario_id BIGINT NOT NULL REFERENCES usuarios(id),
    expira_em DOUBLE PRECISION NOT NULL);
CREATE TABLE IF NOT EXISTS preferencias (
    usuario_id BIGINT PRIMARY KEY REFERENCES usuarios(id),
    tema TEXT NOT NULL DEFAULT 'sistema' CHECK (tema IN ('sistema', 'claro', 'escuro')),
    menu_recolhido INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS responsaveis (
    empresa_id BIGINT NOT NULL REFERENCES empresas(id), cliente_id TEXT NOT NULL,
    responsavel_id BIGINT REFERENCES usuarios(id), prazo TEXT,
    atualizado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (empresa_id, cliente_id));
CREATE TABLE IF NOT EXISTS contatos (
    id {id} PRIMARY KEY, empresa_id BIGINT NOT NULL REFERENCES empresas(id), cliente_id TEXT NOT NULL,
    usuario_id BIGINT NOT NULL REFERENCES usuarios(id), canal TEXT NOT NULL, resultado TEXT NOT NULL,
    nota TEXT NOT NULL DEFAULT '', criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS contatos_por_cliente ON contatos (empresa_id, cliente_id);
CREATE TABLE IF NOT EXISTS passos_dispensados (
    usuario_id BIGINT PRIMARY KEY REFERENCES usuarios(id));
CREATE TABLE IF NOT EXISTS codigos_recuperacao (
    codigo_hash TEXT PRIMARY KEY, usuario_id BIGINT NOT NULL REFERENCES usuarios(id));
CREATE TABLE IF NOT EXISTS telefones (
    usuario_id BIGINT PRIMARY KEY REFERENCES usuarios(id), numero TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS codigos_sms (
    usuario_id BIGINT NOT NULL REFERENCES usuarios(id),
    finalidade TEXT NOT NULL CHECK (finalidade IN ('cadastro', 'senha')),
    codigo_hash TEXT NOT NULL, numero TEXT NOT NULL, expira_em DOUBLE PRECISION NOT NULL,
    tentativas INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (usuario_id, finalidade));
CREATE TABLE IF NOT EXISTS envios_sms (chave TEXT NOT NULL, quando DOUBLE PRECISION NOT NULL);
CREATE INDEX IF NOT EXISTS envios_sms_por_chave ON envios_sms (chave, quando);
"""

# Suporte por chamados e central de ajuda.
ESQUEMA += """
CREATE TABLE IF NOT EXISTS chamados (
    id {id} PRIMARY KEY, empresa_id BIGINT NOT NULL REFERENCES empresas(id),
    usuario_id BIGINT NOT NULL REFERENCES usuarios(id),
    categoria TEXT NOT NULL, assunto TEXT NOT NULL, descricao TEXT NOT NULL,
    situacao TEXT NOT NULL DEFAULT 'aberto'
        CHECK (situacao IN ('aberto', 'em_andamento', 'aguardando_cliente', 'resolvido')),
    prioridade TEXT NOT NULL DEFAULT 'normal' CHECK (prioridade IN ('baixa', 'normal', 'alta', 'urgente')),
    versao INTEGER NOT NULL DEFAULT 1,
    novo_para_cliente INTEGER NOT NULL DEFAULT 0, novo_para_admin INTEGER NOT NULL DEFAULT 1,
    criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    atualizado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS chamados_por_empresa ON chamados (empresa_id, atualizado_em);
CREATE TABLE IF NOT EXISTS mensagens_chamado (
    id {id} PRIMARY KEY, chamado_id BIGINT NOT NULL REFERENCES chamados(id),
    usuario_id BIGINT NOT NULL REFERENCES usuarios(id), interna INTEGER NOT NULL DEFAULT 0,
    texto TEXT NOT NULL, criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS mensagens_por_chamado ON mensagens_chamado (chamado_id, id);
CREATE TABLE IF NOT EXISTS artigos_ajuda (
    id {id} PRIMARY KEY, titulo TEXT NOT NULL,
    publico TEXT NOT NULL CHECK (publico IN ('todos', 'admin')), texto TEXT NOT NULL,
    atualizado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
"""

# Quem pediu para testar, pelo formulário público de /piloto.
ESQUEMA += """
CREATE TABLE IF NOT EXISTS interessados (
    id {id} PRIMARY KEY, nome TEXT NOT NULL, empresa TEXT NOT NULL, email TEXT NOT NULL,
    faixa TEXT NOT NULL DEFAULT '', mensagem TEXT NOT NULL DEFAULT '', termo TEXT NOT NULL,
    situacao TEXT NOT NULL DEFAULT 'novo' CHECK (situacao IN ('novo', 'em_conversa', 'encerrado')),
    criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
"""


def _linha_postgres(cursor):
    """Como sqlite3.Row, permite linha[0], linha["nome"], tuple(linha) e dict(linha)."""
    indices = {coluna.name: i for i, coluna in enumerate(cursor.description or ())}

    class Linha(tuple):
        def keys(self):
            return indices.keys()

        def __getitem__(self, chave):
            return super().__getitem__(indices[chave] if isinstance(chave, str) else chave)

    return Linha


class _Postgres(psycopg.Connection):
    def execute(self, query, params=None, **kwargs):
        # Só o SQL fixo da aplicação passa pela conversão. Os valores vão ao driver.
        query = query.replace("?", "%s").replace(
            "CURRENT_TIMESTAMP", "to_char(CURRENT_TIMESTAMP AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')"
        )
        return super().execute(query, params, **kwargs)


def conectar() -> sqlite3.Connection | _Postgres:
    url = os.getenv("DATABASE_URL") or os.getenv("POSTGRES_URL")
    if url:
        return _Postgres.connect(url, autocommit=True, prepare_threshold=None, row_factory=_linha_postgres)
    if os.getenv("VERCEL"):
        raise RuntimeError(
            "Configure DATABASE_URL ou POSTGRES_URL na Vercel. O disco local não mantém o banco SQLite."
        )
    caminho = Path(os.environ.get("ESTANQUE_BANCO", "dados/estanque.db"))
    caminho.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(caminho, isolation_level=None, check_same_thread=False, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def criar_esquema() -> None:
    con = conectar()
    try:
        if isinstance(con, _Postgres):
            # A trava dura só até o fim da transação, inclusive com pool de conexões.
            with con.transaction():
                con.execute("SELECT pg_advisory_xact_lock(hashtext('estanque.esquema'))")
                con.execute(ESQUEMA.format(id="BIGINT GENERATED BY DEFAULT AS IDENTITY"))
        else:
            con.execute("PRAGMA journal_mode = WAL")
            con.executescript(ESQUEMA.format(id="INTEGER"))
    finally:
        con.close()


def banco(request: Request):
    """Dependência do FastAPI: uma conexão por requisição, em autocommit."""
    con = conectar()
    request.state.con = con  # o menu usa a mesma para contar as novidades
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
