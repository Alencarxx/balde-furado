"""Suporte por chamados: /suporte para o cliente, /admin/chamados para o administrador.

A empresa e o usuário vêm sempre da sessão. Chamado de outra empresa responde 404.
"""
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Path, Request
from fastapi.responses import RedirectResponse

from web import suporte
from web.banco import banco
from web.paginas import pagina
from web.rotas.painel import data_hora
from web.seguranca import exigir_admin, exigir_cliente, verificar_csrf

rotas = APIRouter(include_in_schema=False)

CSRF = [Depends(verificar_csrf)]
ChamadoId = Annotated[int, Path(ge=1, le=2**63 - 1)]
NAO_ACHADO = "Chamado não encontrado."
AVISOS_CLIENTE = {
    "aberto": "Chamado aberto. Quando houver resposta, o menu Suporte mostra a novidade.",
    "respondido": "Resposta enviada.",
    "encerrado": "Chamado encerrado. Se precisar, responda para reabrir.",
}
AVISOS_ADMIN = {"enviado": "Salvo.", "nota": "Nota interna salva. O cliente não a vê.",
                "prioridade": "Prioridade salva."}


def _com_datas(linhas) -> list[dict]:
    saida = []
    for linha in linhas:
        item = dict(linha)
        for campo in ("criado_em", "atualizado_em"):
            if campo in item:
                item[campo] = data_hora(item[campo])
        saida.append(item)
    return saida


def _nomes() -> dict:
    return {"categorias": suporte.CATEGORIAS, "situacoes": suporte.SITUACOES,
            "prioridades": suporte.PRIORIDADES, "max_assunto": suporte.MAX_ASSUNTO,
            "min_assunto": suporte.MIN_ASSUNTO, "max_texto": suporte.MAX_TEXTO}


def _erro_no_texto(texto: str, vazio: str) -> str | None:
    if not texto:
        return vazio
    if len(texto) > suporte.MAX_TEXTO:
        return f"O texto tem {len(texto)} caracteres. O limite é de {suporte.MAX_TEXTO}."
    return None


# Cliente

def _lista(request, con, usuario, status=200, erro=None, digitado=None):
    return pagina(
        request, "suporte/lista.html", usuario=usuario, status=status, erro=erro,
        chamados=_com_datas(suporte.lista_do_cliente(con, usuario["empresa_id"])),
        digitado=digitado or {}, max_na_lista=suporte.MAX_NA_LISTA, **_nomes(),
    )


def _do_cliente(con, usuario, chamado_id: int):
    chamado = suporte.do_cliente(con, usuario["empresa_id"], chamado_id)
    if chamado is None:
        raise HTTPException(404, NAO_ACHADO)
    return chamado


def _tela_cliente(request, con, usuario, chamado, status=200, erro=None, aviso=None, digitado=""):
    mensagens = _com_datas(suporte.mensagens(con, chamado["id"], com_internas=False))
    suporte.marcar_lido(con, chamado, para_admin=False)  # antes de desenhar o menu
    return pagina(
        request, "suporte/chamado.html", usuario=usuario, status=status, erro=erro, aviso=aviso,
        chamado=_com_datas([chamado])[0], mensagens=mensagens, digitado=digitado, **_nomes(),
    )


@rotas.get("/suporte")
def meus_chamados(request: Request, usuario=Depends(exigir_cliente), con=Depends(banco)):
    return _lista(request, con, usuario)


@rotas.post("/suporte", dependencies=CSRF)
def abrir_chamado(request: Request, categoria: str = Form(""), assunto: str = Form(""),
                  descricao: str = Form(""), usuario=Depends(exigir_cliente), con=Depends(banco)):
    # O assunto é uma linha só.
    assunto, descricao = " ".join(suporte.limpar(assunto).split()), suporte.limpar(descricao)
    digitado = {"categoria": categoria, "assunto": assunto, "descricao": descricao}

    def recusar(mensagem, status=400):
        return _lista(request, con, usuario, status, mensagem, digitado)

    if categoria not in suporte.CATEGORIAS:
        return recusar("Escolha a categoria.")
    if not suporte.MIN_ASSUNTO <= len(assunto) <= suporte.MAX_ASSUNTO:
        return recusar(f"O assunto deve ter de {suporte.MIN_ASSUNTO} a {suporte.MAX_ASSUNTO} caracteres.")
    erro = _erro_no_texto(descricao, "Descreva o que aconteceu.")
    if erro:
        return recusar(erro)
    numero = suporte.abrir(con, usuario, categoria, assunto, descricao)
    if numero is None:
        return recusar(f"Você já abriu {suporte.MAX_CHAMADOS_HORA} chamados na última hora. "
                       "Aguarde um pouco ou responda em um chamado aberto.", 429)
    suporte.avisar_administradores(con, usuario, numero)
    return RedirectResponse(f"/suporte/{numero}?ok=aberto", 303)


@rotas.get("/suporte/{chamado_id}")
def meu_chamado(request: Request, chamado_id: ChamadoId, ok: str = "",
                usuario=Depends(exigir_cliente), con=Depends(banco)):
    chamado = _do_cliente(con, usuario, chamado_id)
    return _tela_cliente(request, con, usuario, chamado, aviso=AVISOS_CLIENTE.get(ok))


@rotas.post("/suporte/{chamado_id}/responder", dependencies=CSRF)
def responder(request: Request, chamado_id: ChamadoId, texto: str = Form(""),
              usuario=Depends(exigir_cliente), con=Depends(banco)):
    chamado = _do_cliente(con, usuario, chamado_id)
    texto = suporte.limpar(texto)
    erro = _erro_no_texto(texto, "Escreva a resposta.")
    if erro:
        return _tela_cliente(request, con, usuario, chamado, 400, erro, digitado=texto)
    if not suporte.responder_cliente(con, usuario, chamado, texto):
        return _tela_cliente(request, con, usuario, chamado, 429,
                             f"Você já enviou {suporte.MAX_RESPOSTAS_HORA} respostas na última hora. "
                             "Aguarde um pouco.", digitado=texto)
    if not chamado["novo_para_admin"]:  # um e-mail por vez: o próximo, só depois de lido
        suporte.avisar_administradores(con, usuario, chamado_id)
    return RedirectResponse(f"/suporte/{chamado_id}?ok=respondido", 303)


@rotas.post("/suporte/{chamado_id}/encerrar", dependencies=CSRF)
def encerrar(chamado_id: ChamadoId, usuario=Depends(exigir_cliente), con=Depends(banco)):
    suporte.encerrar(con, usuario, _do_cliente(con, usuario, chamado_id))
    return RedirectResponse(f"/suporte/{chamado_id}?ok=encerrado", 303)


# Administrador

def _do_admin(con, chamado_id: int):
    chamado = suporte.para_o_admin(con, chamado_id)
    if chamado is None:
        raise HTTPException(404, NAO_ACHADO)
    return chamado


def _tela_admin(request, con, admin, chamado, status=200, erro=None, aviso=None, digitado=None):
    mensagens = _com_datas(suporte.mensagens(con, chamado["id"], com_internas=True))
    suporte.marcar_lido(con, chamado, para_admin=True)
    return pagina(
        request, "suporte/atender.html", usuario=admin, status=status, erro=erro, aviso=aviso,
        chamado=_com_datas([chamado])[0], mensagens=mensagens, digitado=digitado or {}, **_nomes(),
    )


@rotas.get("/admin/chamados")
def fila(request: Request, situacao: str = "pendentes", empresa: str = "", prioridade: str = "",
         admin=Depends(exigir_admin), con=Depends(banco)):
    # Filtro desconhecido vale como o padrão: é só um endereço digitado à mão.
    if situacao not in ("pendentes", "todas", *suporte.SITUACOES):
        situacao = "pendentes"
    if prioridade not in suporte.PRIORIDADES:
        prioridade = ""
    empresa_id = int(empresa) if empresa.isascii() and empresa.isdigit() and len(empresa) <= 18 else None
    return pagina(
        request, "suporte/fila.html", usuario=admin,
        chamados=_com_datas(suporte.fila(con, situacao, empresa_id, prioridade)),
        empresas=con.execute("SELECT id, nome FROM empresas ORDER BY lower(nome)").fetchall(),
        filtro_situacao=situacao, empresa_id=empresa_id, prioridade=prioridade,
        max_na_lista=suporte.MAX_NA_LISTA, **_nomes(),
    )


@rotas.get("/admin/chamados/{chamado_id}")
def atender(request: Request, chamado_id: ChamadoId, ok: str = "", admin=Depends(exigir_admin),
            con=Depends(banco)):
    chamado = _do_admin(con, chamado_id)
    return _tela_admin(request, con, admin, chamado, aviso=AVISOS_ADMIN.get(ok))


@rotas.post("/admin/chamados/{chamado_id}/responder", dependencies=CSRF)
def responder_como_admin(request: Request, chamado_id: ChamadoId, texto: str = Form(""),
                         situacao: str = Form(""), admin=Depends(exigir_admin), con=Depends(banco)):
    """Resposta que o cliente vê, mudança de situação, ou as duas."""
    chamado = _do_admin(con, chamado_id)
    texto = suporte.limpar(texto)

    def recusar(mensagem):
        return _tela_admin(request, con, admin, chamado, 400, mensagem,
                           digitado={"texto": texto, "situacao": situacao})

    if situacao not in suporte.SITUACOES:
        return recusar("Escolha a situação.")
    if len(texto) > suporte.MAX_TEXTO:
        return recusar(_erro_no_texto(texto, ""))
    if not texto and situacao == chamado["situacao"]:
        return recusar("Escreva a resposta ou mude a situação.")
    if suporte.responder_admin(con, admin, chamado, texto, False, situacao):
        if not chamado["novo_para_cliente"]:  # um e-mail por vez: o próximo, só depois de lido
            suporte.avisar_cliente(con, admin, chamado)
    return RedirectResponse(f"/admin/chamados/{chamado_id}?ok=enviado", 303)


# Formulário separado do de resposta, para uma nota não ir ao cliente por engano.
@rotas.post("/admin/chamados/{chamado_id}/nota", dependencies=CSRF)
def anotar(request: Request, chamado_id: ChamadoId, nota: str = Form(""),
           admin=Depends(exigir_admin), con=Depends(banco)):
    chamado = _do_admin(con, chamado_id)
    nota = suporte.limpar(nota)
    erro = _erro_no_texto(nota, "Escreva a nota interna.")
    if erro:
        return _tela_admin(request, con, admin, chamado, 400, erro, digitado={"nota": nota})
    suporte.responder_admin(con, admin, chamado, nota, True, chamado["situacao"])
    return RedirectResponse(f"/admin/chamados/{chamado_id}?ok=nota", 303)


@rotas.post("/admin/chamados/{chamado_id}/prioridade", dependencies=CSRF)
def mudar_prioridade(chamado_id: ChamadoId, prioridade: str = Form(""), admin=Depends(exigir_admin),
                     con=Depends(banco)):
    chamado = _do_admin(con, chamado_id)
    if prioridade not in suporte.PRIORIDADES:
        raise HTTPException(400, "Prioridade inválida.")
    suporte.definir_prioridade(con, admin, chamado, prioridade)
    return RedirectResponse(f"/admin/chamados/{chamado_id}?ok=prioridade", 303)
