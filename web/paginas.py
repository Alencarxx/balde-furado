"""Renderização de páginas. Use sempre `pagina(...)`."""
from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

from web.formatos import inteiro, porcento, reais
from web.seguranca import COOKIE_TEMA
from web.suporte import novidades

PASTA = Path(__file__).parent
_modelos = Jinja2Templates(PASTA / "templates")
_modelos.env.filters.update(reais=reais, porcento=porcento)
_modelos.env.globals.update(inteiro=inteiro)  # as macros também usam
_modelos.env.globals.update(novidades=novidades)  # o menu


def pagina(request: Request, arquivo: str, usuario=None, status: int = 200, **contexto):
    """`usuario` vem de seguranca.*; com ele, base.html mostra o menu."""
    contexto = {"usuario": usuario, "tema_do_navegador": request.cookies.get(COOKIE_TEMA), **contexto}
    return _modelos.TemplateResponse(request, arquivo, contexto, status_code=status)
