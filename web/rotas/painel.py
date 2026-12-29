"""Painel, lista de clientes, CSV e demonstração."""
import csv
import io
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response

from estanque.relatorio import relatorio_demonstracao
from web import analises
from web.banco import banco
from web.paginas import pagina
from web.seguranca import exigir_cliente

rotas = APIRouter()

BRASILIA = timezone(timedelta(hours=-3))  # sem horário de verão desde 2019
ORIGENS = {"arquivo": "arquivo", "api": "API"}
INICIO_DE_FORMULA = ("=", "+", "-", "@", "\t", "\r")
AnaliseId = Annotated[int | None, Query(ge=1, le=2**63 - 1)]


def _inteiro(valor: float) -> str:
    return f"{valor:,.0f}".replace(",", ".")


def _porcento1(valor: float) -> str:
    return f"{valor * 100:.1f}".replace(".", ",") + "%"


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


def _dados_dos_graficos(relatorio: dict) -> dict:
    previsao = relatorio["previsao"]
    furos = sorted(previsao["furos"], key=lambda f: f["mrr_em_risco"], reverse=True) if previsao else []
    return {
        "furos": [
            {"rotulo": f["furo_principal"], "valor": f["mrr_em_risco"],
             "detalhe": f"{_inteiro(f['clientes'])} clientes"}
            for f in furos
        ],
        "tempo": [
            {"rotulo": t["faixa"], "valor": t["taxa"],
             "detalhe": f"{_inteiro(t['cancelaram'])} de {_inteiro(t['clientes'])} clientes cancelaram"}
            for t in relatorio["historico"]["por_tempo_de_casa"]
        ],
    }


def _pagina_painel(request: Request, relatorio: dict | None, **contexto):
    return pagina(
        request, "painel/painel.html", relatorio=relatorio,
        graficos=_dados_dos_graficos(relatorio) if relatorio else None,
        inteiro=_inteiro, porcento1=_porcento1, **contexto,
    )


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
    previsao = relatorio["previsao"] if relatorio else None
    return pagina(
        request, "painel/clientes.html", usuario=usuario, relatorio=relatorio,
        analise_id=atual["id"] if atual else None,
        descricao=f"Análise de {_rotulo(atual)}" if atual else None,
        furos=sorted({c["furo_principal"] for c in previsao["clientes"]}) if previsao else [],
        porcento1=_porcento1,
    )


def _texto_seguro(valor) -> str:
    """Impede que o Excel trate o texto como fórmula."""
    texto = str(valor)
    return "'" + texto if texto.startswith(INICIO_DE_FORMULA) else texto


def _decimal(valor: float, casas: int = 2) -> str:
    return f"{valor:.{casas}f}".replace(".", ",")


@rotas.get("/clientes.csv", include_in_schema=False)
def clientes_csv(analise: AnaliseId = None, usuario=Depends(exigir_cliente), con=Depends(banco)):
    atual = _buscar(con, usuario["empresa_id"], analise)
    if atual is None or atual["relatorio"]["previsao"] is None:
        raise HTTPException(404, "Não há previsão por cliente para baixar.")
    saida = io.StringIO()
    escritor = csv.writer(saida, delimiter=";")
    escritor.writerow(["Cliente", "Risco (%)", "Receita mensal", "Receita em risco",
                       "Furo principal", "Ação sugerida"])
    for c in atual["relatorio"]["previsao"]["clientes"]:
        escritor.writerow([
            _texto_seguro(c["cliente_id"]), _decimal(c["risco"] * 100, 1), _decimal(c["mrr"]),
            _decimal(c["mrr_em_risco"]), _texto_seguro(c["furo_principal"]),
            _texto_seguro(c["acao_sugerida"]),
        ])
    return Response(
        saida.getvalue().encode("utf-8-sig"), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="clientes-em-risco.csv"'},
    )
