"""Responsável, prazo e histórico de contatos de cada cliente.

Toda consulta exige a empresa da sessão. Nada aqui depende da análise: apagar
uma análise não apaga o histórico.
"""
from datetime import date, datetime, timedelta, timezone

BRASILIA = timezone(timedelta(hours=-3))  # sem horário de verão desde 2019
CANAIS = {"ligacao": "Ligação", "email": "E-mail", "reuniao": "Reunião", "mensagem": "Mensagem"}
RESULTADOS = {
    "sem_resposta": "Sem resposta",
    "retorno_combinado": "Retorno combinado",
    "problema_em_tratamento": "Problema em tratamento",
    "problema_resolvido": "Problema resolvido",
    "sem_problema": "Sem problema identificado",
    "quer_cancelar": "Quer cancelar",
}
MAX_NOTA = 280
MAX_HISTORICO = 200  # o que a página de um cliente mostra


def hoje() -> str:
    return datetime.now(BRASILIA).date().isoformat()


def ler_prazo(texto: str) -> str | None:
    """None se vazio. ValueError se não for uma data razoável."""
    texto = texto.strip()
    if not texto:
        return None
    prazo = date.fromisoformat(texto)
    if not 2000 <= prazo.year <= 2100:
        raise ValueError("Prazo fora do intervalo.")
    return prazo.isoformat()


def limpar_nota(texto: str) -> str:
    """O navegador envia quebras de linha como dois caracteres; o Postgres não guarda o nulo."""
    return texto.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "").strip()


def equipe(con, empresa_id: int) -> list[dict]:
    """Quem pode ser responsável: os usuários ativos da própria empresa."""
    pessoas = [dict(p) for p in con.execute(
        """SELECT id, nome, email FROM usuarios
           WHERE empresa_id = ? AND papel = 'cliente' AND ativo = 1 ORDER BY lower(nome), id""",
        (empresa_id,),
    ).fetchall()]
    nomes = [p["nome"] for p in pessoas]
    for p in pessoas:  # nomes iguais precisam do e-mail para serem distinguidos
        p["rotulo"] = f"{p['nome']} ({p['email']})" if nomes.count(p["nome"]) > 1 else p["nome"]
    return pessoas


def _acompanhamento(linha) -> dict:
    prazo = linha["prazo"]
    return {
        "responsavel_id": linha["responsavel_id"], "responsavel": linha["nome"],
        "ativo": bool(linha["ativo"]), "prazo": prazo,
        "prazo_br": date.fromisoformat(prazo).strftime("%d/%m/%Y") if prazo else None,
        "vencido": bool(prazo) and prazo < hoje(),
    }


_ACOMPANHAMENTOS = """SELECT r.cliente_id, r.responsavel_id, r.prazo, u.nome, u.ativo
                      FROM responsaveis r LEFT JOIN usuarios u ON u.id = r.responsavel_id
                      WHERE r.empresa_id = ?"""


def acompanhamentos(con, empresa_id: int) -> dict[str, dict]:
    """{código do cliente: responsável e prazo}."""
    return {linha["cliente_id"]: _acompanhamento(linha)
            for linha in con.execute(_ACOMPANHAMENTOS, (empresa_id,)).fetchall()}


def acompanhamento(con, empresa_id: int, cliente_id: str) -> dict | None:
    linha = con.execute(_ACOMPANHAMENTOS + " AND r.cliente_id = ?", (empresa_id, cliente_id)).fetchone()
    return None if linha is None else _acompanhamento(linha)


def definir(con, empresa_id: int, cliente_id: str, responsavel_id: int | None, prazo: str | None) -> None:
    """`responsavel_id` precisa ter sido conferido contra `equipe`."""
    if responsavel_id is None and prazo is None:
        con.execute("DELETE FROM responsaveis WHERE empresa_id = ? AND cliente_id = ?",
                    (empresa_id, cliente_id))
        return
    con.execute(
        """INSERT INTO responsaveis (empresa_id, cliente_id, responsavel_id, prazo) VALUES (?, ?, ?, ?)
           ON CONFLICT (empresa_id, cliente_id) DO UPDATE SET responsavel_id = excluded.responsavel_id,
           prazo = excluded.prazo, atualizado_em = CURRENT_TIMESTAMP""",
        (empresa_id, cliente_id, responsavel_id, prazo),
    )


def historico(con, empresa_id: int, cliente_id: str):
    """Do contato mais novo para o mais antigo."""
    return con.execute(
        """SELECT c.id, c.usuario_id, c.canal, c.resultado, c.nota, c.criado_em, u.nome, u.ativo
           FROM contatos c JOIN usuarios u ON u.id = c.usuario_id
           WHERE c.empresa_id = ? AND c.cliente_id = ? ORDER BY c.id DESC LIMIT ?""",
        (empresa_id, cliente_id, MAX_HISTORICO),
    ).fetchall()


def ultimos(con, empresa_id: int) -> dict:
    """{código do cliente: o contato mais novo dele}."""
    return {linha["cliente_id"]: linha for linha in con.execute(
        """SELECT c.cliente_id, c.canal, c.resultado, c.criado_em, u.nome FROM contatos c
           JOIN usuarios u ON u.id = c.usuario_id
           WHERE c.id IN (SELECT MAX(id) FROM contatos WHERE empresa_id = ? GROUP BY cliente_id)""",
        (empresa_id,),
    ).fetchall()}


def registrar(con, empresa_id: int, cliente_id: str, usuario_id: int,
              canal: str, resultado: str, nota: str) -> int:
    """Grava o contato e marca o cliente como contatado. Quem já está resolvido continua assim."""
    contato = con.execute(
        """INSERT INTO contatos (empresa_id, cliente_id, usuario_id, canal, resultado, nota)
           VALUES (?, ?, ?, ?, ?, ?) RETURNING id""",
        (empresa_id, cliente_id, usuario_id, canal, resultado, nota),
    ).fetchone()[0]
    con.execute(
        """INSERT INTO acompanhamento (empresa_id, cliente_id, situacao, usuario_id)
           VALUES (?, ?, 'contatado', ?) ON CONFLICT (empresa_id, cliente_id) DO NOTHING""",
        (empresa_id, cliente_id, usuario_id),
    )
    return contato


def autor(con, empresa_id: int, cliente_id: str, contato_id: int) -> int | None:
    """Quem registrou o contato, ou None se ele não é deste cliente desta empresa."""
    linha = con.execute(
        "SELECT usuario_id FROM contatos WHERE id = ? AND empresa_id = ? AND cliente_id = ?",
        (contato_id, empresa_id, cliente_id),
    ).fetchone()
    return None if linha is None else linha["usuario_id"]


def excluir(con, empresa_id: int, contato_id: int, usuario_id: int) -> None:
    """Só o que a própria pessoa registrou."""
    con.execute("DELETE FROM contatos WHERE id = ? AND empresa_id = ? AND usuario_id = ?",
                (contato_id, empresa_id, usuario_id))
