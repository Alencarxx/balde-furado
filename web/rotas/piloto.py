"""Convite para a empresa piloto (/piloto, sem login) e os interessados (/admin/interessados).

A página pública não lê a sessão: aparece igual para quem já entrou.
"""
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Path, Request
from fastapi.responses import RedirectResponse

from estanque.fatos import frases
from estanque.modelo import ACOES, MINIMO_POR_CLASSE
from estanque.relatorio import MAX_CORPO_MB, MAX_LINHAS
from estanque.verificacao import MINIMO_PARA_CONCLUIR
from web import correio, piloto
from web.banco import auditar, banco
from web.formatos import inteiro
from web.paginas import pagina
from web.rotas import acesso
from web.rotas.painel import data_hora
from web.seguranca import exigir_admin, verificar_csrf

rotas = APIRouter(include_in_schema=False)

CSRF = [Depends(verificar_csrf)]
Numero = Annotated[int, Path(ge=1, le=2**63 - 1)]
MAX_CORPO_FORMULARIO = 32 * 1024  # folga para a mensagem inteira em acentos e emojis
CAMPOS = ("nome", "empresa", "email", "faixa", "mensagem", "consentimento", "nao_preencher")
MUITOS_ENVIOS = "Recebemos muitos envios em pouco tempo. Tente de novo mais tarde."
NAO_ACHADO = "Registro não encontrado."
AVISOS = {"situacao": "Situação salva.", "excluido": "Contato excluído."}


def _cliente_de_exemplo(codigo: str, mrr: float, risco: float, furo: str, fatos: list) -> dict:
    """Fictício. O motivo e a ação saem das mesmas funções que o produto usa."""
    return {"codigo": codigo, "mrr": mrr, "risco": risco, "mrr_em_risco": mrr * risco, "furo": furo,
            "motivo": ". ".join(frases(fatos)) + ".", "acao": ACOES[furo]}


EXEMPLO = (
    _cliente_de_exemplo("CLI-0142", 2400, 0.71, "Baixo uso",
                        [["acessos", 210, 84], ["licencas", 4, 15]]),
    _cliente_de_exemplo("CLI-0087", 1890, 0.52, "Pagamento", [["faturas", 2], ["nota", 6]]),
    _cliente_de_exemplo("CLI-0311", 990, 0.46, "Suporte",
                        [["chamados_abertos", 4], ["chamados_90d", 11]]),
)


def _pagina_publica(request: Request, status: int = 200, erro=None, digitado=None, enviado=False):
    base = correio.endereco_do_site()
    return pagina(
        request, "piloto/pagina.html", status=status, erro=erro, digitado=digitado or {},
        enviado=enviado, base=base, exemplo=EXEMPLO, faixas=piloto.FAIXAS,
        max_nome=piloto.MAX_NOME, max_email=piloto.MAX_EMAIL, max_mensagem=piloto.MAX_MENSAGEM,
        minimo=MINIMO_POR_CLASSE, minimo_concluir=MINIMO_PARA_CONCLUIR,
        max_linhas=inteiro(MAX_LINHAS), max_corpo_mb=MAX_CORPO_MB,
    )


async def _formulario(request: Request) -> dict[str, str]:
    """Confere o tamanho antes de ler o corpo. O middleware já exige o content-length."""
    if int(request.headers.get("content-length") or 0) > MAX_CORPO_FORMULARIO:
        raise HTTPException(413, "O envio é grande demais. Encurte a mensagem.")
    dados = await request.form(max_files=0, max_fields=20)
    return {nome: valor for nome in CAMPOS if isinstance(valor := dados.get(nome), str)}


@rotas.get("/piloto")
def convite(request: Request, enviado: str = ""):
    return _pagina_publica(request, enviado=enviado == "1")


# Sem sessão não há token: a proteção contra outro site é a mesma de /entrar.
# `def`: o envio de e-mail bloqueia e acontece antes da resposta (ver rotas/acesso.py).
@rotas.post("/piloto", dependencies=[Depends(acesso.mesma_origem)])
def demonstrar_interesse(request: Request, campos: dict = Depends(_formulario), con=Depends(banco)):
    enviado = RedirectResponse("/piloto?enviado=1#interesse", 303)
    if campos.get("nao_preencher"):  # armadilha: o robô acha que deu certo
        return enviado
    valores, erro = piloto.conferir(campos)
    if erro:
        return _pagina_publica(request, 400, erro, valores)
    if not piloto.dentro_do_limite(con, acesso._ip(request)):
        return _pagina_publica(request, 429, MUITOS_ENVIOS, valores)
    piloto.avisar_administradores(con, piloto.gravar(con, valores))
    return enviado


# Administração

@rotas.get("/admin/interessados")
def interessados(request: Request, ok: str = "", admin=Depends(exigir_admin), con=Depends(banco)):
    return _tela_admin(request, con, admin, aviso=AVISOS.get(ok))


def _tela_admin(request, con, admin, status=200, erro=None, aviso=None):
    piloto.apagar_vencidos(con)
    linhas = [{**dict(linha), "criado_em": data_hora(linha["criado_em"])} for linha in piloto.lista(con)]
    return pagina(
        request, "admin/interessados.html", usuario=admin, status=status, erro=erro, aviso=aviso,
        interessados=linhas, situacoes=piloto.SITUACOES, faixas=piloto.FAIXAS,
        novos=piloto.contar(con, "novo"), max_na_lista=piloto.MAX_NA_LISTA,
    )


@rotas.post("/admin/interessados/{numero}/situacao", dependencies=CSRF)
def mudar_situacao(numero: Numero, situacao: str = Form(""), admin=Depends(exigir_admin),
                   con=Depends(banco)):
    if situacao not in piloto.SITUACOES:
        raise HTTPException(400, "Situação inválida.")
    if not piloto.mudar_situacao(con, admin["id"], numero, situacao):
        raise HTTPException(404, NAO_ACHADO)
    return RedirectResponse("/admin/interessados?ok=situacao", 303)


@rotas.post("/admin/interessados/{numero}/excluir", dependencies=CSRF)
def excluir(request: Request, numero: Numero, confirmo: str = Form(""), admin=Depends(exigir_admin),
            con=Depends(banco)):
    if confirmo != "sim":
        return _tela_admin(request, con, admin, 400, "Marque a caixa “Confirmo” para continuar.")
    if not piloto.excluir(con, admin["id"], numero):
        raise HTTPException(404, NAO_ACHADO)
    return RedirectResponse("/admin/interessados?ok=excluido", 303)
