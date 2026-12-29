"""As mesmas telas do sistema em um HTML único, para o Streamlit. Sem FastAPI."""
import re
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

from web.formatos import contexto_do_relatorio, porcento, reais

PASTA = Path(__file__).parent
_modelos = Environment(loader=FileSystemLoader(PASTA / "templates"), autoescape=True)
_modelos.filters.update(reais=reais, porcento=porcento)
AJUSTE = ("body{background:transparent}main{max-width:none;padding:0 0 1rem}.tabela .acao{min-width:12rem}"
          ".marca-topo{justify-content:flex-start;margin:0 0 1.25rem}")


def _estatico(nome: str) -> str:
    return (PASTA / "static" / nome).read_text(encoding="utf-8")


def pagina_unica(arquivo: str, relatorio: dict, descricao: str) -> str:
    html = _modelos.get_template(arquivo).render(
        relatorio=relatorio, descricao=descricao, incorporado=True,
        **contexto_do_relatorio(relatorio),
    )
    html = re.sub(r'  <link rel="icon"[^>]*>\n', "", html)
    html = html.replace('<link rel="stylesheet" href="/static/estilo.css">',
                        f"<style>{_estatico('estilo.css')}{AJUSTE}</style>")
    return re.sub(r'<script src="/static/([a-z]+\.js)"></script>',
                  lambda m: f"<script>{_estatico(m[1])}</script>", html)
