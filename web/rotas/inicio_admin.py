"""Página inicial da administração: só contagens e a auditoria, nunca o conteúdo das análises."""
from fastapi import APIRouter, Depends, Request

from web import correio, piloto, sms
from web.banco import banco
from web.paginas import pagina
from web.recuperacao import contar_codigos
from web.rotas.painel import data_hora
from web.seguranca import exigir_admin

rotas = APIRouter(prefix="/admin/inicio", include_in_schema=False)

ULTIMAS_ACOES = 10


def _contar(con, sql: str) -> int:
    return con.execute(sql).fetchone()[0]


@rotas.get("")
def inicio(request: Request, admin=Depends(exigir_admin), con=Depends(banco)):
    piloto.apagar_vencidos(con)
    resumo = {
        "empresas_ativas": _contar(con, "SELECT COUNT(*) FROM empresas WHERE ativa = 1"),
        "empresas_desativadas": _contar(con, "SELECT COUNT(*) FROM empresas WHERE ativa = 0"),
        "usuarios_ativos": _contar(
            con, "SELECT COUNT(*) FROM usuarios WHERE papel = 'cliente' AND ativo = 1"),
        "senhas_provisorias": _contar(
            con, "SELECT COUNT(*) FROM usuarios WHERE papel = 'cliente' AND ativo = 1 AND trocar_senha = 1"),
        "administradores": _contar(con, "SELECT COUNT(*) FROM usuarios WHERE papel = 'admin' AND ativo = 1"),
        "chamados_abertos": _contar(con, "SELECT COUNT(*) FROM chamados WHERE situacao <> 'resolvido'"),
        "chamados_novos": _contar(con, "SELECT COUNT(*) FROM chamados WHERE novo_para_admin = 1"),
        "interessados_novos": piloto.contar(con, "novo"),
    }
    linhas = con.execute(
        """SELECT a.quando, a.acao, u.email AS autor, e.nome AS empresa
           FROM auditoria a LEFT JOIN usuarios u ON u.id = a.usuario_id
           LEFT JOIN empresas e ON e.id = a.empresa_id
           ORDER BY a.id DESC LIMIT ?""",
        (ULTIMAS_ACOES,),
    ).fetchall()
    acoes = [{**dict(linha), "quando": data_hora(linha["quando"])} for linha in linhas]
    # Só se está ligado e quantos códigos há: nunca os valores.
    acesso = {"email": correio.configuracao() is not None, "sms": sms.configuracao() is not None,
              "codigos": contar_codigos(con, admin["id"])}
    return pagina(request, "inicio_admin/inicio.html", usuario=admin, resumo=resumo, acoes=acoes,
                  acesso=acesso)
