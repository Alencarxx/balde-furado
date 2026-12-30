"""Atualizar só os clientes atuais, com o modelo da última análise com previsão."""
from fastapi import APIRouter, Depends, HTTPException, Request, Response, UploadFile
from fastapi.responses import RedirectResponse

from estanque.checagem import TITULOS, checar
from estanque.relatorio import MAX_CORPO_MB, MAX_LINHAS, atualizar_relatorio
from web import analises
from web.banco import auditar, banco
from web.formatos import inteiro
from web.paginas import pagina
from web.rotas.importar import (LIMITE_DO_FORMULARIO, PARCIAL, DuasEntradas, arquivos_da_checagem,
                                baixar_marcada, campos_do_formulario, envios_do_formulario,
                                escolhas_do_formulario, primeiro_erro)
from web.rotas.painel import origem_do_modelo, ultima_com_previsao
from web.seguranca import exigir_cliente, verificar_csrf

rotas = APIRouter(prefix="/atualizar", include_in_schema=False)

SEM_MODELO = "Ainda não há um modelo para usar. Veja nesta página o que fazer."


def _pagina(request, usuario, con, erro=None, **contexto):
    status = 422 if erro else 200
    if request.headers.get(PARCIAL):
        return pagina(request, "atualizar/_resultado.html", usuario=usuario, erro=erro, status=status,
                      **contexto)
    atual = ultima_com_previsao(con, usuario["empresa_id"])
    return pagina(
        request, "atualizar/index.html", usuario=usuario, erro=erro, status=status, recarregada=True,
        modelo=origem_do_modelo(atual) if atual else None, max_linhas=inteiro(MAX_LINHAS),
        max_corpo_mb=MAX_CORPO_MB, **contexto,
    )


def _resultado(checagem, escolhas) -> dict:
    return {"arquivos": arquivos_da_checagem(checagem), "erros": len(checagem.erros),
            "confirmado": bool(escolhas)}


def _checar(campos: dict, atuais: UploadFile | None):
    """(checagem, escolhas, envios). checagem é None se nada foi enviado. Lança DuasEntradas."""
    escolhas = escolhas_do_formulario(campos)
    envios = envios_do_formulario(campos, {"atuais": atuais})
    return (checar(envios, escolhas) if envios["atuais"] else None), escolhas, envios


@rotas.get("")
def formulario(request: Request, usuario=Depends(exigir_cliente), con=Depends(banco)):
    return _pagina(request, usuario, con)


@rotas.post("/verificar", dependencies=[Depends(verificar_csrf)], form_limits=LIMITE_DO_FORMULARIO)
def verificar(request: Request, atuais: UploadFile | None = None,
              campos=Depends(campos_do_formulario), usuario=Depends(exigir_cliente), con=Depends(banco)):
    try:
        checagem, escolhas, _ = _checar(campos, atuais)
    except DuasEntradas as erro:
        return _pagina(request, usuario, con, str(erro))
    if checagem is None:
        return _pagina(request, usuario, con, "Selecione um arquivo ou cole as células para verificar.")
    return _pagina(request, usuario, con, relatorio=_resultado(checagem, escolhas))


@rotas.post("/marcada", dependencies=[Depends(verificar_csrf)], form_limits=LIMITE_DO_FORMULARIO)
def marcada(request: Request, atuais: UploadFile | None = None,
            campos=Depends(campos_do_formulario), usuario=Depends(exigir_cliente), con=Depends(banco)):
    if campos.get("arquivo_marcado") != "atuais":
        raise HTTPException(400, "Escolha qual planilha baixar.")
    try:
        checagem, escolhas, envios = _checar(campos, atuais)
    except DuasEntradas as erro:
        return _pagina(request, usuario, con, str(erro))
    if checagem is None:
        return _pagina(request, usuario, con, "Selecione o arquivo ou cole as células de novo.")
    arquivo = checagem.arquivos["atuais"]
    if not arquivo.planilha.legivel:
        return _pagina(request, usuario, con, f"{TITULOS['atuais']} — {arquivo.erros[0].frase}",
                       relatorio=_resultado(checagem, escolhas))
    return baixar_marcada(checagem, "atuais", envios["atuais"][0])


@rotas.post("", dependencies=[Depends(verificar_csrf)], form_limits=LIMITE_DO_FORMULARIO)
def gerar(request: Request, atuais: UploadFile | None = None,
          campos=Depends(campos_do_formulario), usuario=Depends(exigir_cliente), con=Depends(banco)):
    empresa_id = usuario["empresa_id"]
    base = ultima_com_previsao(con, empresa_id)
    modelo = origem_do_modelo(base) if base else None
    if not modelo or not modelo["utilizavel"]:
        return _pagina(request, usuario, con, SEM_MODELO)
    try:
        checagem, escolhas, _ = _checar(campos, atuais)
    except DuasEntradas as erro:
        return _pagina(request, usuario, con, str(erro))
    if checagem is None:
        return _pagina(request, usuario, con, "Selecione um arquivo ou cole as células.")
    if checagem.erros:
        return _pagina(request, usuario, con, primeiro_erro(checagem),
                       relatorio=_resultado(checagem, escolhas))
    # Nada é lido de outro jeito em silêncio: mostre antes de analisar.
    if checagem.conversoes and campos.get("ciente") != "1":
        return _pagina(request, usuario, con, confirmar=True, relatorio=_resultado(checagem, escolhas))
    try:
        dados = checagem.arquivos["atuais"].verificacao.dados.reset_index(drop=True)
        relatorio = atualizar_relatorio(
            base["relatorio"], dados, modelo["analise_id"], modelo["treinado_em"])
        # O banco só aceita "arquivo" e "api"; o relatório diz que foi uma atualização.
        analise_id = analises.salvar(con, empresa_id, origem="arquivo", relatorio=relatorio)
    except (ValueError, OverflowError):
        return _pagina(request, usuario, con, "Confira se os números são finitos e estão na escala correta.")
    auditar(con, "análise atualizada", usuario["id"], empresa_id, f"Análise {analise_id}")
    destino = f"/painel?analise={analise_id}"
    if request.headers.get(PARCIAL):
        return Response(status_code=204, headers={"X-Estanque-Destino": destino})
    return RedirectResponse(destino, 303)
