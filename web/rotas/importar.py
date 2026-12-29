from fastapi import APIRouter, Depends, HTTPException, Request, Response, UploadFile
from fastapi.responses import RedirectResponse

from estanque.dados import ErroNosDados, validar
from estanque.planilhas import gerar_modelo_xlsx, ler_arquivo
from estanque.relatorio import MAX_CORPO_MB, MAX_LINHAS, gerar_relatorio
from web import analises
from web.banco import auditar, banco
from web.paginas import pagina
from web.seguranca import exigir_cliente, verificar_csrf

rotas = APIRouter(include_in_schema=False)


def _modelo(historico: bool):
    nome = "historico.xlsx" if historico else "atuais.xlsx"
    return Response(
        gerar_modelo_xlsx(historico),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{nome}"'},
    )


@rotas.get("/modelos/historico.xlsx")
def modelo_historico():
    return _modelo(True)


@rotas.get("/modelos/atuais.xlsx")
def modelo_atuais():
    return _modelo(False)


def _pagina(request, usuario, con, erro=None):
    return pagina(
        request, "importar/index.html", usuario=usuario, erro=erro, status=422 if erro else 200,
        anteriores=analises.listar(con, usuario["empresa_id"]),
        max_linhas=f"{MAX_LINHAS:,}".replace(",", "."), max_corpo_mb=MAX_CORPO_MB,
    )


@rotas.get("/importar")
def importar(request: Request, usuario=Depends(exigir_cliente), con=Depends(banco)):
    return _pagina(request, usuario, con)


def _ler(arquivo, titulo):
    if not arquivo or not arquivo.filename:
        raise ErroNosDados(f"{titulo} — selecione um arquivo.")
    try:
        return ler_arquivo(arquivo.filename, arquivo.file.read())
    except ErroNosDados as erro:
        raise ErroNosDados(f"{titulo} — {erro}") from erro


def _relatorio(historico, atuais):
    try:
        return gerar_relatorio(historico, atuais)
    except ErroNosDados:
        # Só repita a validação em caso de erro, para identificar a tabela afetada.
        for titulo, tabela, passado in [("Histórico", historico, True), ("Clientes atuais", atuais, False)]:
            try:
                validar(tabela, passado)
            except ErroNosDados as erro:
                raise ErroNosDados(f"{titulo} — {erro}") from erro
        raise


@rotas.post("/importar", dependencies=[Depends(verificar_csrf)])
def enviar(request: Request, historico: UploadFile | None = None, atuais: UploadFile | None = None,
           usuario=Depends(exigir_cliente), con=Depends(banco)):
    empresa_id = usuario["empresa_id"]
    try:
        relatorio = _relatorio(_ler(historico, "Histórico"), _ler(atuais, "Clientes atuais"))
        analise_id = analises.salvar(con, empresa_id, origem="arquivo", relatorio=relatorio)
    except ErroNosDados as erro:
        return _pagina(request, usuario, con, str(erro))
    except (ValueError, OverflowError):
        return _pagina(request, usuario, con, "Confira se os números são finitos e estão na escala correta.")
    auditar(con, "análise importada", usuario["id"], empresa_id, f"Análise {analise_id}")
    return RedirectResponse(f"/painel?analise={analise_id}", 303)


@rotas.post("/importar/{analise_id}/apagar", dependencies=[Depends(verificar_csrf)])
def apagar(analise_id: int, usuario=Depends(exigir_cliente), con=Depends(banco)):
    empresa_id = usuario["empresa_id"]
    if not 1 <= analise_id < 2**63 or not analises.apagar(con, empresa_id, analise_id):
        raise HTTPException(404, "Análise não encontrada.")
    auditar(con, "análise apagada", usuario["id"], empresa_id, f"Análise {analise_id}")
    return RedirectResponse("/importar", 303)
