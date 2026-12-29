"""Renderização de páginas. Use sempre `pagina(...)`."""
from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

from web.formatos import inteiro, porcento, reais

PASTA = Path(__file__).parent
_modelos = Jinja2Templates(PASTA / "templates")
_modelos.env.filters.update(reais=reais, porcento=porcento)
_modelos.env.globals.update(inteiro=inteiro)  # as macros também usam


def pagina(request: Request, arquivo: str, usuario=None, status: int = 200, **contexto):
    """`usuario` vem de seguranca.*; com ele, base.html mostra o menu."""
    return _modelos.TemplateResponse(
        request, arquivo, {"usuario": usuario, **contexto}, status_code=status
    )
