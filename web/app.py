from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.formparsers import MultiPartParser
from starlette.exceptions import HTTPException

from estanque.relatorio import MAX_CORPO_MB, NA_VERCEL
from web.banco import criar_esquema
from web.paginas import PASTA, pagina
from web.rotas import (acesso, admin, api, atualizar, cliente, conta, importar, painel, primeiros_passos,
                       recuperar, resultados, simular)
from web.seguranca import PrecisaEntrar, PrecisaTrocarSenha, usuario_atual
from web.rotas import ajuda, inicio_admin, suporte  # ajuda, suporte e início da administração
from web.rotas import piloto

MAX_CORPO = MAX_CORPO_MB * 1024 * 1024
# Prometemos não guardar as planilhas: sem isto, envios acima de 1 MB passariam por um
# arquivo temporário em disco.
MultiPartParser.spool_max_size = MAX_CORPO + 1
CABECALHOS = {
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
                               "form-action 'self'; object-src 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "Cache-Control": "no-store",
}


@asynccontextmanager
async def _inicio(_app):
    criar_esquema()
    yield


app = FastAPI(title="Estanque", lifespan=_inicio, docs_url=None, redoc_url=None,
              openapi_url="/api/openapi.json")
app.mount("/static", StaticFiles(directory=PASTA / "static"), name="static")
for modulo in (acesso, recuperar, conta, admin, painel, primeiros_passos, cliente, importar, atualizar,
               simular, resultados, api):
    app.include_router(modulo.rotas)
for modulo in (ajuda, suporte, inicio_admin, piloto):
    app.include_router(modulo.rotas)


@app.middleware("http")
async def protecoes(request: Request, seguir):
    tamanho = request.headers.get("content-length")
    if request.method in {"POST", "PUT", "PATCH"} and tamanho is None:
        resposta = JSONResponse({"detail": "Informe o tamanho do conteúdo."}, 411)
    elif tamanho and (not tamanho.isdigit() or int(tamanho) > MAX_CORPO):
        resposta = JSONResponse({"detail": f"O limite é de {MAX_CORPO_MB} MB por envio."}, 413)
    else:
        resposta = await seguir(request)
    for nome, valor in CABECALHOS.items():
        resposta.headers.setdefault(nome, valor)
    if NA_VERCEL:  # lá o endereço é sempre HTTPS
        resposta.headers.setdefault("Strict-Transport-Security", "max-age=63072000")
    return resposta


@app.exception_handler(PrecisaEntrar)
async def _entrar(request, erro):
    return RedirectResponse("/entrar", 303)


@app.exception_handler(PrecisaTrocarSenha)
async def _trocar(request, erro):
    return RedirectResponse("/trocar-senha", 303)


@app.exception_handler(HTTPException)
async def _erro(request: Request, erro: HTTPException):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": erro.detail}, erro.status_code, headers=erro.headers)
    padrao = {404: "Página não encontrada.", 405: "Esta página não aceita esse tipo de envio."}
    mensagem = erro.detail
    if mensagem in ("Not Found", "Method Not Allowed"):  # textos do próprio framework
        mensagem = padrao[erro.status_code]
    return pagina(request, "erro.html", status=erro.status_code, mensagem=mensagem)


@app.exception_handler(RequestValidationError)
async def _invalido(request: Request, erro: RequestValidationError):
    if request.url.path.startswith("/api/"):
        return await request_validation_exception_handler(request, erro)
    return pagina(request, "erro.html", status=422, mensagem="O endereço ou o formulário tem um valor inválido.")


@app.get("/", include_in_schema=False)
def inicio(usuario=Depends(usuario_atual)):
    return RedirectResponse("/admin/inicio" if usuario["papel"] == "admin" else "/painel", 303)


@app.get("/saude", include_in_schema=False)
def saude():
    return {"estado": "ok"}
