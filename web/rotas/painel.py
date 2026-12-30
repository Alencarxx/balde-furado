"""Painel, lista de clientes, CSV e demonstração."""
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import RedirectResponse, StreamingResponse

from estanque.modelo import modelo_utilizavel
from estanque.relatorio import PRAZO_MODELO_DIAS, relatorio_demonstracao
from web import analises
from web.banco import auditar, banco, conectar
from web.formatos import codigo_curto, contexto_do_relatorio, csv_em_partes, inteiro, motivo, porcento1
from web.paginas import pagina
from web.rotas import primeiros_passos
from web.seguranca import COOKIE, PrecisaEntrar, exigir_cliente, sessao_atual, verificar_csrf

rotas = APIRouter()

BRASILIA = timezone(timedelta(hours=-3))  # sem horário de verão desde 2019
ORIGENS = {"arquivo": "arquivo", "api": "API"}
AnaliseId = Annotated[int | None, Query(ge=1, le=2**63 - 1)]
POR_SEMANA = 10  # quantos clientes sem contato entram na lista da semana
MAX_CONTATADOS = 50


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


def ultima_com_previsao(con, empresa_id: int) -> dict | None:
    """A análise mais recente que prevê cliente a cliente: é dela que vêm o modelo e a lista."""
    for linha in analises.listar(con, empresa_id):  # um relatório por vez na memória
        analise = analises.obter(con, empresa_id, linha["id"])
        if analise and analise["relatorio"]["previsao"]:
            return analise
    return None


def origem_do_modelo(analise: dict) -> dict:
    """De quando é o modelo de uma análise com previsão e se já passou do prazo.

    Numa atualização, vale a análise em que o modelo foi treinado, não a atual.
    """
    relatorio = analise["relatorio"]
    origem = relatorio.get("atualizacao") or {}
    treinado_em = origem.get("treinado_em", analise["criada_em"])
    quando = datetime.fromisoformat(treinado_em).replace(tzinfo=timezone.utc)
    dias = max(0, (datetime.now(timezone.utc) - quando).days)
    return {
        "analise_id": origem.get("analise_origem", analise["id"]), "treinado_em": treinado_em,
        "data": quando.astimezone(BRASILIA).strftime("%d/%m/%Y"), "dias": dias,
        "velho": dias > PRAZO_MODELO_DIAS, "prazo": PRAZO_MODELO_DIAS,
        "atualizada": bool(origem), "utilizavel": modelo_utilizavel(relatorio.get("modelo")),
    }


def _origem(analise: dict | None) -> dict | None:
    return origem_do_modelo(analise) if analise and analise["relatorio"]["previsao"] else None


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
        anteriores=anteriores, modelo=_origem(atual),
        passos=primeiros_passos.para_o_painel(con, usuario),
    )


@lru_cache(maxsize=1)
def _relatorio_ficticio() -> dict:
    return relatorio_demonstracao()


def _voltar_da_demonstracao(request: Request) -> tuple[str, str]:
    """(endereço, texto do botão). Só abre o banco para quem tem cookie de sessão."""
    if request.cookies.get(COOKIE):
        with closing(conectar()) as con:
            try:
                usuario = sessao_atual(request, con)
            except PrecisaEntrar:
                pass
            else:
                if usuario["papel"] == "admin":
                    return "/admin", "Voltar à administração"
                return "/painel", "Voltar ao meu painel"
    return "/entrar", "Entrar"


@rotas.get("/demonstracao", include_in_schema=False)
def demonstracao(request: Request):
    return _pagina_painel(request, _relatorio_ficticio(), demonstracao=True,
                          voltar=_voltar_da_demonstracao(request))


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
        modelo=_origem(atual),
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
                     voltar: Annotated[str, Form()] = "",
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
    # Só destinos fixos: o formulário não escolhe o endereço.
    destino = "/esta-semana" if voltar == "esta-semana" else f"/clientes?analise={analise}#linha-{linha}"
    return RedirectResponse(destino, status_code=303)


@rotas.get("/esta-semana", include_in_schema=False)
def esta_semana(request: Request, usuario=Depends(exigir_cliente), con=Depends(banco)):
    empresa = usuario["empresa_id"]
    atual = ultima_com_previsao(con, empresa)
    contexto = {"usuario": usuario, "analise": atual, "por_semana": POR_SEMANA,
                "codigo_curto": codigo_curto, "porcento1": porcento1, "inteiro": inteiro, "motivo": motivo}
    if atual is None:
        return pagina(request, "semana/index.html", tem_analises=bool(analises.listar(con, empresa, 1)),
                      **contexto)
    marcas = {linha["cliente_id"]: linha for linha in con.execute(
        "SELECT cliente_id, situacao, atualizado_em FROM acompanhamento WHERE empresa_id = ?", (empresa,)
    ).fetchall()}
    contatar, contatados, resolvidos = [], [], 0
    # O relatório já vem ordenado da maior para a menor receita em risco.
    for posicao, cliente in enumerate(atual["relatorio"]["previsao"]["clientes"]):
        marca = marcas.get(str(cliente["cliente_id"]))
        if marca is None:
            if cliente["mrr_em_risco"] > 0:
                contatar.append({**cliente, "linha": posicao})
        elif marca["situacao"] == "contatado":
            contatados.append({**cliente, "linha": posicao, "em": _data(marca["atualizado_em"])[:10]})
        else:
            resolvidos += 1
    return pagina(
        request, "semana/index.html", contatar=contatar[:POR_SEMANA],
        demais=max(0, len(contatar) - POR_SEMANA), contatados=contatados[:MAX_CONTATADOS],
        total_contatados=len(contatados), resolvidos=resolvidos, descricao=_rotulo(atual),
        modelo=origem_do_modelo(atual), **contexto,
    )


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
        situacoes=situacoes, modelo=_origem(atual), **contexto_do_relatorio(dados),
    )
