"""Chamados de suporte: regras, consultas, novidades no menu e avisos por e-mail.

Do lado do cliente, toda consulta leva a empresa da sessão e nunca traz nota interna
nem prioridade. O texto dos chamados não vai para a auditoria, o log nem o e-mail.
"""
import logging
from datetime import datetime, timedelta, timezone

from fastapi import Request

from web import correio
from web.banco import auditar

CATEGORIAS = {
    "duvida": "Dúvida",
    "dados": "Planilha e importação",
    "resultado": "Painel e previsões",
    "conta": "Conta e acesso",
    "problema": "Algo não funcionou",
    "sugestao": "Sugestão",
}
SITUACOES = {
    "aberto": "Aberto",
    "em_andamento": "Em andamento",
    "aguardando_cliente": "Aguardando cliente",
    "resolvido": "Resolvido",
}
PRIORIDADES = {"baixa": "Baixa", "normal": "Normal", "alta": "Alta", "urgente": "Urgente"}
MIN_ASSUNTO = 5
MAX_ASSUNTO = 120
MAX_TEXTO = 4_000
MAX_CHAMADOS_HORA = 5  # por usuário
MAX_RESPOSTAS_HORA = 20  # por usuário
MAX_NA_LISTA = 200
MAX_MENSAGENS = 500  # o que a tela de um chamado mostra
MAX_AVISADOS = 5  # administradores que recebem o e-mail

ASSUNTO_EMAIL = "Estanque: novidade no chamado {numero}"
TEXTO_EMAIL = """Olá!

Há uma novidade no chamado {numero} do Estanque. Para ler, entre no sistema:

{link}

Por segurança, o conteúdo do chamado não vai por e-mail.
"""

_log = logging.getLogger(__name__)


def limpar(texto: str) -> str:
    """O navegador envia quebras de linha como dois caracteres; o Postgres não guarda o nulo."""
    return texto.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "").strip()


def _ha_uma_hora() -> str:
    """No mesmo formato e fuso (UTC) do CURRENT_TIMESTAMP gravado."""
    return (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")


def _dentro_do_limite(con, tabela: str, numero: int, usuario_id: int, maximo: int) -> bool:
    """Grava antes de contar, para que pedidos simultâneos não passem todos do limite.

    `tabela` é sempre um nome fixo deste módulo.
    """
    total = con.execute(
        f"SELECT COUNT(*) FROM {tabela} WHERE usuario_id = ? AND criado_em > ?",
        (usuario_id, _ha_uma_hora()),
    ).fetchone()[0]
    if total <= maximo:
        return True
    con.execute(f"DELETE FROM {tabela} WHERE id = ?", (numero,))
    return False


# Consultas

def do_cliente(con, empresa_id: int, chamado_id: int):
    """O chamado, só se for da empresa. Sem a prioridade, que é da equipe de suporte."""
    return con.execute(
        """SELECT c.id, c.empresa_id, c.usuario_id, c.categoria, c.assunto, c.descricao, c.situacao,
                  c.versao, c.novo_para_admin, c.criado_em, c.atualizado_em, u.nome
           FROM chamados c JOIN usuarios u ON u.id = c.usuario_id
           WHERE c.id = ? AND c.empresa_id = ?""",
        (chamado_id, empresa_id),
    ).fetchone()


def para_o_admin(con, chamado_id: int):
    return con.execute(
        """SELECT c.*, u.nome, u.email, e.nome AS empresa
           FROM chamados c JOIN usuarios u ON u.id = c.usuario_id
           JOIN empresas e ON e.id = c.empresa_id WHERE c.id = ?""",
        (chamado_id,),
    ).fetchone()


def lista_do_cliente(con, empresa_id: int):
    return con.execute(
        """SELECT c.id, c.categoria, c.assunto, c.situacao, c.novo_para_cliente, c.criado_em,
                  c.atualizado_em, u.nome
           FROM chamados c JOIN usuarios u ON u.id = c.usuario_id
           WHERE c.empresa_id = ? ORDER BY c.atualizado_em DESC, c.id DESC LIMIT ?""",
        (empresa_id, MAX_NA_LISTA),
    ).fetchall()


def fila(con, situacao: str = "pendentes", empresa_id: int | None = None, prioridade: str = ""):
    """Primeiro os mais urgentes; entre iguais, quem espera há mais tempo.

    `situacao`: "pendentes" (tudo menos resolvido), "todas" ou uma chave de SITUACOES.
    """
    condicoes, valores = [], []
    if situacao == "pendentes":
        condicoes.append("c.situacao <> 'resolvido'")
    elif situacao in SITUACOES:
        condicoes.append("c.situacao = ?")
        valores.append(situacao)
    if empresa_id is not None:
        condicoes.append("c.empresa_id = ?")
        valores.append(empresa_id)
    if prioridade in PRIORIDADES:
        condicoes.append("c.prioridade = ?")
        valores.append(prioridade)
    onde = "WHERE " + " AND ".join(condicoes) if condicoes else ""  # só texto fixo daqui
    return con.execute(
        f"""SELECT c.id, c.categoria, c.assunto, c.situacao, c.prioridade, c.novo_para_admin,
                   c.criado_em, c.atualizado_em, e.nome AS empresa, u.nome
            FROM chamados c JOIN usuarios u ON u.id = c.usuario_id
            JOIN empresas e ON e.id = c.empresa_id {onde}
            ORDER BY CASE c.situacao WHEN 'resolvido' THEN 1 ELSE 0 END,
                     CASE c.prioridade WHEN 'urgente' THEN 0 WHEN 'alta' THEN 1
                                       WHEN 'normal' THEN 2 ELSE 3 END,
                     c.atualizado_em, c.id LIMIT ?""",
        (*valores, MAX_NA_LISTA),
    ).fetchall()


def mensagens(con, chamado_id: int, com_internas: bool):
    """As mais novas até o limite, em ordem de envio. O cliente passa com_internas=False."""
    filtro = "" if com_internas else "AND m.interna = 0"
    linhas = con.execute(
        f"""SELECT m.texto, m.interna, m.criado_em, u.nome, u.papel
            FROM mensagens_chamado m JOIN usuarios u ON u.id = m.usuario_id
            WHERE m.chamado_id = ? {filtro} ORDER BY m.id DESC LIMIT ?""",
        (chamado_id, MAX_MENSAGENS),
    ).fetchall()
    return list(reversed(linhas))


def marcar_lido(con, chamado, para_admin: bool) -> None:
    """Só se nada mudou desde que `chamado` foi lido: o que chegou no meio continua como novidade."""
    coluna = "novo_para_admin" if para_admin else "novo_para_cliente"
    con.execute(f"UPDATE chamados SET {coluna} = 0 WHERE id = ? AND versao = ?",
                (chamado["id"], chamado["versao"]))


def novidades(request: Request, usuario) -> dict[str, int]:
    """{endereço do menu: quantos chamados com novidade}. Usado por _menu.html."""
    con = getattr(request.state, "con", None)  # a conexão desta requisição (web/banco.py)
    if con is None:
        return {}
    if usuario["papel"] == "admin":
        destino, sql, valores = "/admin/chamados", "novo_para_admin = 1", ()
    else:
        destino, sql = "/suporte", "novo_para_cliente = 1 AND empresa_id = ?"
        valores = (usuario["empresa_id"],)
    total = con.execute(f"SELECT COUNT(*) FROM chamados WHERE {sql}", valores).fetchone()[0]
    return {destino: total} if total else {}


# Mudanças

def abrir(con, usuario, categoria: str, assunto: str, descricao: str) -> int | None:
    """O número do chamado, ou None se o usuário passou do limite por hora."""
    numero = con.execute(
        """INSERT INTO chamados (empresa_id, usuario_id, categoria, assunto, descricao)
           VALUES (?, ?, ?, ?, ?) RETURNING id""",
        (usuario["empresa_id"], usuario["id"], categoria, assunto, descricao),
    ).fetchone()[0]
    if not _dentro_do_limite(con, "chamados", numero, usuario["id"], MAX_CHAMADOS_HORA):
        return None
    auditar(con, "chamado aberto", usuario["id"], usuario["empresa_id"],
            f"chamado {numero}, categoria {categoria}")
    return numero


def _mensagem(con, chamado_id: int, usuario_id: int, texto: str, interna: bool) -> int:
    return con.execute(
        """INSERT INTO mensagens_chamado (chamado_id, usuario_id, interna, texto)
           VALUES (?, ?, ?, ?) RETURNING id""",
        (chamado_id, usuario_id, int(interna), texto),
    ).fetchone()[0]


def responder_cliente(con, usuario, chamado, texto: str) -> bool:
    """`chamado` vem de do_cliente. False se o usuário passou do limite por hora.

    Responder a um chamado resolvido o reabre; a um que aguardava o cliente, devolve à equipe.
    """
    mensagem = _mensagem(con, chamado["id"], usuario["id"], texto, False)
    if not _dentro_do_limite(con, "mensagens_chamado", mensagem, usuario["id"], MAX_RESPOSTAS_HORA):
        return False
    con.execute(
        """UPDATE chamados SET situacao = CASE situacao WHEN 'resolvido' THEN 'aberto'
               WHEN 'aguardando_cliente' THEN 'em_andamento' ELSE situacao END,
           novo_para_admin = 1, versao = versao + 1, atualizado_em = CURRENT_TIMESTAMP
           WHERE id = ?""",
        (chamado["id"],),
    )
    auditar(con, "chamado respondido", usuario["id"], usuario["empresa_id"], f"chamado {chamado['id']}")
    return True


def encerrar(con, usuario, chamado) -> None:
    """Pelo cliente."""
    mudou = con.execute(
        """UPDATE chamados SET situacao = 'resolvido', novo_para_admin = 1, versao = versao + 1,
           atualizado_em = CURRENT_TIMESTAMP WHERE id = ? AND situacao <> 'resolvido'""",
        (chamado["id"],),
    ).rowcount
    if mudou:
        auditar(con, "chamado encerrado pelo cliente", usuario["id"], usuario["empresa_id"],
                f"chamado {chamado['id']}")


def responder_admin(con, admin, chamado, texto: str, interna: bool, situacao: str) -> bool:
    """Grava a mensagem (se houver) e a situação. True se o cliente tem algo novo para ver.

    Uma nota interna não muda nada do que o cliente enxerga: nem a data de atualização.
    """
    numero, empresa = chamado["id"], chamado["empresa_id"]
    if texto:
        _mensagem(con, numero, admin["id"], texto, interna)
        auditar(con, "nota interna no chamado" if interna else "chamado respondido", admin["id"],
                empresa, f"chamado {numero}")
    mudou = situacao != chamado["situacao"]
    if mudou:
        auditar(con, "situação do chamado", admin["id"], empresa,
                f"chamado {numero}: {chamado['situacao']} -> {situacao}")
    if not mudou and (interna or not texto):
        return False
    con.execute(
        """UPDATE chamados SET situacao = ?, novo_para_cliente = 1, versao = versao + 1,
           atualizado_em = CURRENT_TIMESTAMP WHERE id = ?""",
        (situacao, numero),
    )
    return True


def definir_prioridade(con, admin, chamado, prioridade: str) -> None:
    if prioridade == chamado["prioridade"]:
        return
    con.execute("UPDATE chamados SET prioridade = ? WHERE id = ?", (prioridade, chamado["id"]))
    auditar(con, "prioridade do chamado", admin["id"], chamado["empresa_id"],
            f"chamado {chamado['id']}: {chamado['prioridade']} -> {prioridade}")


# Avisos por e-mail

def _enviar(con, para: list[str], caminho: str, numero: int, usuario_id: int, empresa_id: int) -> None:
    """Nunca lança exceção: o chamado já está gravado, e o menu mostra a novidade."""
    try:
        dados = correio.configuracao()
        if dados is None:
            return
        texto = TEXTO_EMAIL.format(numero=numero, link=f"{dados['url']}{caminho}")
        for endereco in para:
            correio.enviar(dados, endereco, ASSUNTO_EMAIL.format(numero=numero), texto)
    except Exception as erro:
        # Só o tipo e o código: o texto do erro pode trazer o e-mail ou dados do servidor.
        motivo = f"{type(erro).__name__} {getattr(erro, 'smtp_code', '')}".strip()
        _log.error("Falha no aviso do chamado %s: %s", numero, motivo)
        auditar(con, "falha no aviso de chamado", usuario_id, empresa_id, f"chamado {numero}: {motivo}")


def avisar_administradores(con, usuario, numero: int) -> None:
    """`usuario` é o cliente que escreveu."""
    linhas = con.execute(
        "SELECT email FROM usuarios WHERE papel = 'admin' AND ativo = 1 ORDER BY id LIMIT ?",
        (MAX_AVISADOS,),
    ).fetchall()
    _enviar(con, [linha["email"] for linha in linhas], f"/admin/chamados/{numero}", numero,
            usuario["id"], usuario["empresa_id"])


def avisar_cliente(con, admin, chamado) -> None:
    """Só quem abriu o chamado, se ainda puder entrar."""
    linha = con.execute(
        """SELECT u.email FROM usuarios u JOIN empresas e ON e.id = u.empresa_id
           WHERE u.id = ? AND u.ativo = 1 AND e.ativa = 1""",
        (chamado["usuario_id"],),
    ).fetchone()
    if linha:
        _enviar(con, [linha["email"]], f"/suporte/{chamado['id']}", chamado["id"], admin["id"],
                chamado["empresa_id"])
