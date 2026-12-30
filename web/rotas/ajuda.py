"""Central de ajuda: índice, busca, leitura e os artigos do administrador.

Para quem não é administrador, tudo o que é do administrador responde 404.
"""
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Path, Request
from fastapi.responses import RedirectResponse

from web import ajuda
from web.banco import auditar, banco
from web.paginas import pagina
from web.seguranca import usuario_atual, verificar_csrf

rotas = APIRouter(prefix="/ajuda", include_in_schema=False)

CSRF = [Depends(verificar_csrf)]
ArtigoId = Annotated[int, Path(ge=1, le=2**63 - 1)]
NAO_ACHADO = "Artigo não encontrado."
AVISOS = {"salvo": "Artigo salvo.", "apagado": "Artigo apagado."}


def _admin(usuario) -> bool:
    return usuario["papel"] == "admin"


def exigir_autor(usuario=Depends(usuario_atual)):
    """Só o administrador escreve. Para os outros, a página não existe."""
    if not _admin(usuario):
        raise HTTPException(404, NAO_ACHADO)
    return usuario


def _manuais(usuario) -> list[str]:
    return ["usuario", "admin"] if _admin(usuario) else ["usuario"]


@rotas.get("")
def indice(request: Request, q: str = "", ok: str = "", usuario=Depends(usuario_atual),
           con=Depends(banco)):
    busca = q.strip()[:ajuda.MAX_BUSCA]
    proprios = ajuda.proprios(con, _admin(usuario))
    achados = None
    if busca:
        visiveis = [a for nome in _manuais(usuario) for a in ajuda.manual(nome)] + proprios
        achados = ajuda.buscar(visiveis, busca)
    secoes = [{"titulo": ajuda.MANUAIS[nome], "artigos": ajuda.manual(nome),
               "extras": [a for a in proprios if (a["publico"] == "admin") == (nome == "admin")]}
              for nome in _manuais(usuario)]
    return pagina(request, "ajuda/indice.html", usuario=usuario, secoes=secoes, busca=busca,
                  achados=achados, aviso=AVISOS.get(ok), max_busca=ajuda.MAX_BUSCA)


def _leitura(request, usuario, artigo, lista, titulo_da_lista, **contexto):
    return pagina(
        request, "ajuda/artigo.html", usuario=usuario, artigo=artigo, blocos=ajuda.blocos(artigo["texto"]),
        lista=lista, titulo_da_lista=titulo_da_lista, **contexto,
    )


# Antes de /{manual}/{slug}: as rotas fixas vêm primeiro.
def _formulario(request, usuario, artigo=None, status=200, erro=None, digitado=None):
    valores = digitado or artigo or {"publico": "todos"}
    return pagina(request, "ajuda/editar.html", usuario=usuario, status=status, erro=erro,
                  artigo=artigo, valores=valores, publicos=ajuda.PUBLICOS,
                  max_titulo=ajuda.MAX_TITULO, max_texto=ajuda.MAX_TEXTO)


def _erro_no_artigo(titulo: str, publico: str, texto: str) -> str | None:
    if not titulo or len(titulo) > ajuda.MAX_TITULO:
        return f"Informe o título, com até {ajuda.MAX_TITULO} caracteres."
    if publico not in ajuda.PUBLICOS:
        return "Escolha quem pode ler."
    if not texto:
        return "Escreva o texto do artigo."
    if len(texto) > ajuda.MAX_TEXTO:
        return f"O texto tem {len(texto)} caracteres. O limite é de {ajuda.MAX_TEXTO}."
    return None


def _do_admin(con, artigo_id: int) -> dict:
    artigo = ajuda.proprio(con, artigo_id, True)
    if artigo is None:
        raise HTTPException(404, NAO_ACHADO)
    return artigo


@rotas.get("/artigos/novo")
def novo(request: Request, usuario=Depends(exigir_autor)):
    return _formulario(request, usuario)


@rotas.post("/artigos", dependencies=CSRF)
def criar(request: Request, titulo: str = Form(""), publico: str = Form(""), texto: str = Form(""),
          usuario=Depends(exigir_autor), con=Depends(banco)):
    titulo, texto = " ".join(ajuda.limpar(titulo).split()), ajuda.limpar(texto)
    erro = _erro_no_artigo(titulo, publico, texto)
    if not erro and ajuda.total(con) >= ajuda.MAX_ARTIGOS:
        erro = f"O limite é de {ajuda.MAX_ARTIGOS} artigos. Apague um para criar outro."
    if erro:
        return _formulario(request, usuario, status=400, erro=erro,
                           digitado={"titulo": titulo, "publico": publico, "texto": texto})
    numero = ajuda.criar(con, titulo, publico, texto)
    auditar(con, "artigo de ajuda criado", usuario["id"], detalhe=f"artigo {numero}, público {publico}")
    return RedirectResponse(f"/ajuda/artigos/{numero}?ok=salvo", 303)


@rotas.get("/artigos/{artigo_id}")
def ler_proprio(request: Request, artigo_id: ArtigoId, ok: str = "", usuario=Depends(usuario_atual),
                con=Depends(banco)):
    artigo = ajuda.proprio(con, artigo_id, _admin(usuario))
    if artigo is None:
        raise HTTPException(404, NAO_ACHADO)
    mesmos = [a for a in ajuda.proprios(con, _admin(usuario)) if a["publico"] == artigo["publico"]]
    return _leitura(request, usuario, artigo, mesmos, "Outros artigos", proprio=True,
                    aviso=AVISOS.get(ok))


@rotas.get("/artigos/{artigo_id}/editar")
def editar(request: Request, artigo_id: ArtigoId, usuario=Depends(exigir_autor), con=Depends(banco)):
    return _formulario(request, usuario, _do_admin(con, artigo_id))


@rotas.post("/artigos/{artigo_id}", dependencies=CSRF)
def salvar(request: Request, artigo_id: ArtigoId, titulo: str = Form(""), publico: str = Form(""),
           texto: str = Form(""), usuario=Depends(exigir_autor), con=Depends(banco)):
    artigo = _do_admin(con, artigo_id)
    titulo, texto = " ".join(ajuda.limpar(titulo).split()), ajuda.limpar(texto)
    erro = _erro_no_artigo(titulo, publico, texto)
    if erro:
        return _formulario(request, usuario, artigo, 400, erro,
                           {"titulo": titulo, "publico": publico, "texto": texto})
    ajuda.salvar(con, artigo_id, titulo, publico, texto)
    auditar(con, "artigo de ajuda alterado", usuario["id"],
            detalhe=f"artigo {artigo_id}, público {publico}")
    return RedirectResponse(f"/ajuda/artigos/{artigo_id}?ok=salvo", 303)


@rotas.post("/artigos/{artigo_id}/apagar", dependencies=CSRF)
def apagar(request: Request, artigo_id: ArtigoId, confirmo: str = Form(""),
           usuario=Depends(exigir_autor), con=Depends(banco)):
    artigo = _do_admin(con, artigo_id)
    if confirmo != "sim":
        return _formulario(request, usuario, artigo, 400, "Marque a caixa “Confirmo” para apagar.")
    ajuda.apagar(con, artigo_id)
    auditar(con, "artigo de ajuda apagado", usuario["id"], detalhe=f"artigo {artigo_id}")
    return RedirectResponse("/ajuda?ok=apagado", 303)


@rotas.get("/{manual}/{slug}")
def ler(request: Request, manual: str, slug: str, usuario=Depends(usuario_atual)):
    if manual not in _manuais(usuario):
        raise HTTPException(404, NAO_ACHADO)
    artigos = ajuda.manual(manual)
    posicao = next((i for i, a in enumerate(artigos) if a["slug"] == slug), None)
    if posicao is None:
        raise HTTPException(404, NAO_ACHADO)
    return _leitura(
        request, usuario, artigos[posicao], artigos, ajuda.MANUAIS[manual],
        anterior=artigos[posicao - 1] if posicao else None,
        proximo=artigos[posicao + 1] if posicao + 1 < len(artigos) else None,
    )
