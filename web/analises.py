"""Guarda e busca relatórios. Toda consulta exige a empresa dona do dado.

As planilhas enviadas não são guardadas: fica só o relatório.
"""
import json


def salvar(con, empresa_id: int, origem: str, relatorio: dict) -> int:
    return con.execute(
        "INSERT INTO analises (empresa_id, origem, relatorio) VALUES (?, ?, ?) RETURNING id",
        (empresa_id, origem, json.dumps(relatorio, ensure_ascii=False, allow_nan=False)),
    ).fetchone()[0]


def listar(con, empresa_id: int, limite: int = 50):
    return con.execute(
        "SELECT id, origem, criada_em FROM analises WHERE empresa_id = ? ORDER BY id DESC LIMIT ?",
        (empresa_id, limite),
    ).fetchall()


def obter(con, empresa_id: int, analise_id: int | None = None) -> dict | None:
    """A análise pedida, ou a mais recente. None se não existir ou for de outra empresa."""
    linha = con.execute(
        """SELECT id, origem, criada_em, relatorio FROM analises
           WHERE empresa_id = ? AND id = COALESCE(?, id) ORDER BY id DESC LIMIT 1""",
        (empresa_id, analise_id),
    ).fetchone()
    return None if linha is None else {**dict(linha), "relatorio": json.loads(linha["relatorio"])}


def apagar(con, empresa_id: int, analise_id: int) -> bool:
    return con.execute(
        "DELETE FROM analises WHERE empresa_id = ? AND id = ?", (empresa_id, analise_id)
    ).rowcount == 1
