"""Painel, lista de clientes, CSV e demonstração."""
from collections import Counter
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import RedirectResponse, StreamingResponse

from estanque.relatorio import relatorio_demonstracao
from web import analises
from web.banco import auditar, banco
from web.formatos import contexto_do_relatorio, csv_em_partes
from web.paginas import pagina
from web.seguranca import exigir_cliente, verificar_csrf

rotas = APIRouter()

BRASILIA = timezone(timedelta(hours=-3))  # sem horário de verão desde 2019
ORIGENS = {"arquivo": "arquivo", "api": "API"}
AnaliseId = Annotated[int | None, Query(ge=1, le=2**63 - 1)]


def _data(criada_em: str) -> str:
    """O banco grava em UTC."""
    quando = datetime.fromisoformat(criada_em).replace(tzinfo=timezone.utc)
    return quando.astimezone(BRASILIA).strftime("%d/%m/%Y às %H:%M")


def _rotulo(analise) -> str:
    return f"{_data(analise['criada_em'])} · {ORIGENS.get(analise['origem'], analise['origem'])}"


def _buscar(con, empresa_id: int, analise_id: int | None) -> dict | None:
    """None só quando a empresa ainda não tem análise. Pedida e não achada: 404."""
    analise = analises.obter(con, empresa_id, analise_id)
    if analise is None and analise_id is not None:
        raise HTTPException(404, "Análise não encontrada.")
    return analise


def _situacoes(con, empresa_id):
    return dict(con.execute(
        "SELECT cliente_id, situacao FROM acompanhamento WHERE empresa_id = ?", (empresa_id,)
    ).fetchall())


def _pagina_painel(request: Request, relatorio: dict | None, **contexto):
    if relatorio:
        contexto.update(contexto_do_relatorio(relatorio))
    return pagina(request, "painel/painel.html", relatorio=relatorio, **contexto)


@rotas.get("/painel", include_in_schema=False)
def painel(request: Request, analise: AnaliseId = None,
           usuario=Depends(exigir_cliente), con=Depends(banco)):
    atual = _buscar(con, usuario["empresa_id"], analise)
    anteriores = [{"id": a["id"], "rotulo": _rotulo(a)}
                  for a in analises.listar(con, usuario["empresa_id"])]
    if atual and all(a["id"] != atual["id"] for a in anteriores):
        anteriores.append({"id": atual["id"], "rotulo": _rotulo(atual)})
    return _pagina_painel(
        request, atual["relatorio"] if atual else None, usuario=usuario,
        analise_id=atual["id"] if atual else None,
        descricao=f"Análise de {_rotulo(atual)}" if atual else None,
        anteriores=anteriores,
    )


@lru_cache(maxsize=1)
def _relatorio_ficticio() -> dict:
    return relatorio_demonstracao()


@rotas.get("/demonstracao", include_in_schema=False)
def demonstracao(request: Request):
    return _pagina_painel(request, _relatorio_ficticio(), demonstracao=True)


@rotas.get("/clientes", include_in_schema=False)
def clientes(request: Request, analise: AnaliseId = None,
             usuario=Depends(exigir_cliente), con=Depends(banco)):
    atual = _buscar(con, usuario["empresa_id"], analise)
    relatorio = atual["relatorio"] if atual else None
    return pagina(
        request, "painel/clientes.html", usuario=usuario, relatorio=relatorio,
        situacoes=_situacoes(con, usuario["empresa_id"]),
        analise_id=atual["id"] if atual else None,
        descricao=f"Análise de {_rotulo(atual)}" if atual else None,
        **(contexto_do_relatorio(relatorio) if relatorio else {}),
    )


@rotas.get("/clientes.csv", include_in_schema=False)
def clientes_csv(analise: AnaliseId = None, usuario=Depends(exigir_cliente), con=Depends(banco)):
    atual = _buscar(con, usuario["empresa_id"], analise)
    if atual is None or atual["relatorio"]["previsao"] is None:
        raise HTTPException(404, "Não há previsão por cliente para baixar.")
    return StreamingResponse(
        csv_em_partes(atual["relatorio"]["previsao"]["clientes"],
                      situacoes=_situacoes(con, usuario["empresa_id"])),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="clientes-em-risco.csv"'},
    )


@rotas.post("/clientes/situacao", dependencies=[Depends(verificar_csrf)], include_in_schema=False)
def alterar_situacao(analise: Annotated[int, Query(ge=1, le=2**63 - 1)],
                     linha: Annotated[int, Form(ge=0)], situacao: Annotated[str, Form()],
                     usuario=Depends(exigir_cliente), con=Depends(banco)):
    empresa = usuario["empresa_id"]
    atual = _buscar(con, empresa, analise)
    previsao = atual["relatorio"]["previsao"]
    if not previsao or linha >= len(previsao["clientes"]):
        raise HTTPException(404, "Cliente não encontrado.")
    # A posição na análise salva identifica até códigos abreviados na tela.
    codigo = str(previsao["clientes"][linha]["cliente_id"])
    if situacao == "nenhuma":
        con.execute("DELETE FROM acompanhamento WHERE empresa_id = ? AND cliente_id = ?",
                    (empresa, codigo))
    elif situacao in ("contatado", "resolvido"):
        con.execute(
            """INSERT INTO acompanhamento (empresa_id, cliente_id, situacao, usuario_id)
               VALUES (?, ?, ?, ?) ON CONFLICT (empresa_id, cliente_id) DO UPDATE SET
               situacao = excluded.situacao, usuario_id = excluded.usuario_id,
               atualizado_em = CURRENT_TIMESTAMP""",
            (empresa, codigo, situacao, usuario["id"]),
        )
    else:
        raise HTTPException(400, "Situação inválida.")
    auditar(con, "acompanhamento", usuario["id"], empresa, situacao)
    return RedirectResponse(f"/clientes?analise={analise}#linha-{linha}", status_code=303)


@rotas.get("/relatorio", include_in_schema=False)
def relatorio_diretoria(request: Request, analise: AnaliseId = None,
                        usuario=Depends(exigir_cliente), con=Depends(banco)):
    atual = _buscar(con, usuario["empresa_id"], analise)
    if not atual:
        raise HTTPException(404, "Ainda não há análises.")
    dados = atual["relatorio"]
    situacoes = _situacoes(con, usuario["empresa_id"])
    clientes = dados["previsao"]["clientes"] if dados["previsao"] else []
    totais = Counter(situacoes.get(str(c["cliente_id"]), "nenhuma") for c in clientes)
    return pagina(
        request, "painel/relatorio.html", usuario=usuario, relatorio=dados,
        analise_id=atual["id"], descricao=_rotulo(atual), totais=totais,
        situacoes=situacoes, **contexto_do_relatorio(dados),
    )
