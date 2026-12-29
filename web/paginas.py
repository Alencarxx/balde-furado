"""Renderização de páginas. Use sempre `pagina(...)`."""
from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

PASTA = Path(__file__).parent
_modelos = Jinja2Templates(PASTA / "templates")


def reais(valor: float) -> str:
    return "R$ " + f"{valor:,.0f}".replace(",", ".")


def porcento(valor: float) -> str:
    return f"{valor * 100:.0f}%"


_modelos.env.filters.update(reais=reais, porcento=porcento)


def pagina(request: Request, arquivo: str, usuario=None, status: int = 200, **contexto):
    """`usuario` vem de seguranca.*; com ele, base.html mostra o menu."""
    return _modelos.TemplateResponse(
        request, arquivo, {"usuario": usuario, **contexto}, status_code=status
    )
