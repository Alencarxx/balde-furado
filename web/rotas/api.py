from typing import Annotated

import pandas as pd
from fastapi import APIRouter, Depends, HTTPException, Path
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field

from estanque.dados import ErroNosDados
from estanque.relatorio import MAX_CORPO_MB, MAX_LINHAS, gerar_relatorio
from web import analises
from web.banco import auditar, banco
from web.formatos import inteiro
from web.seguranca import empresa_da_chave


# Cada código volta na resposta: sem um teto, ela passaria do limite de 4,5 MB da Vercel.
MAX_ID = 64
MAX_PROBLEMAS = 200  # o total vai junto; a lista não pode estourar o limite da resposta
# Só estes repetem o valor recebido: são números. Texto poderia ter dado pessoal.
COM_VALOR = {"negativo", "grande_demais", "nota_fora", "simnao_fora"}


def _recusar(mensagem: str, problemas: list[dict], total: int) -> JSONResponse:
    """`detail` continua sendo a mensagem de sempre; a lista vem ao lado."""
    return JSONResponse(
        {"detail": mensagem, "problemas": problemas[:MAX_PROBLEMAS], "total_problemas": total}, 422)


def _do_formato(falha: dict) -> dict:
    """Um erro do formato do JSON. Nunca repete o conteúdo recebido."""
    local = falha["loc"][1:]
    motivo = {
        "extra_forbidden": ("campo não permitido", "Retire o campo do pedido."),
        "missing": ("campo obrigatório", "Envie o campo. Só nps aceita null."),
        "finite_number": ("use um número finito", "NaN e infinito não são aceitos."),
        "float_type": ("valor inválido", "Envie um número JSON, sem aspas."),
        "string_type": ("valor inválido", "Envie um texto entre aspas."),
        "too_long": (f"o limite é de {inteiro(MAX_LINHAS)} clientes por lista", "Divida o envio."),
        "too_short": ("informe pelo menos um cliente", "Envie ao menos um cliente em cada lista."),
        "string_too_long": (f"use até {MAX_ID} caracteres", "Use um código curto, como C0001."),
        "string_too_short": ("valor inválido", "O código não pode ficar em branco."),
        "json_invalid": ("valor inválido", "O corpo do pedido não é um JSON válido."),
    }.get(falha["type"], ("valor inválido", "Confira o formato em docs/api.md."))
    lista = local[0] if local and local[0] in ("historico", "atuais") else None
    posicao = local[1] if lista and len(local) > 1 and isinstance(local[1], int) else None
    return {
        "arquivo": lista, "linha": None if posicao is None else posicao + 1,
        "coluna": str(local[-1]) if local and isinstance(local[-1], str) else None,
        "valor": None, "erro": motivo[0], "correcao": motivo[1],
    }


def _da_regra(p) -> dict:
    return {
        # Nas tabelas a linha 1 é o cabeçalho; na lista da API, o primeiro cliente é o 1.
        "arquivo": p.arquivo, "linha": None if p.linha is None else p.linha - 1, "coluna": p.coluna,
        "valor": p.valor if p.codigo in COM_VALOR else None, "erro": p.erro, "correcao": p.correcao,
    }


class RotaAPI(APIRoute):
    def get_route_handler(self):
        executar = super().get_route_handler()

        async def atender(request):
            try:
                return await executar(request)
            except RequestValidationError as erro:
                # Não devolva o conteúdo recebido. Pode conter dados pessoais ou NaN,
                # que nem sequer pode ser serializado na resposta JSON de erro.
                falhas = erro.errors()
                local = ".".join(str(p) for p in falhas[0]["loc"][1:]) or "JSON"
                return _recusar(f"{local} — {_do_formato(falhas[0])['erro']}.",
                                [_do_formato(f) for f in falhas[:MAX_PROBLEMAS]], len(falhas))

        return atender


rotas = APIRouter(prefix="/api/v1", route_class=RotaAPI)
IdAnalise = Annotated[int, Path(ge=1, le=2**63 - 1)]


class Cliente(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False, str_strip_whitespace=True)

    cliente_id: str = Field(min_length=1, max_length=MAX_ID, examples=["C0001"])
    meses_de_casa: float = Field(examples=[12])
    mrr: float = Field(examples=[399.90])
    usuarios_contratados: float = Field(examples=[10])
    usuarios_ativos_30d: float = Field(examples=[7])
    logins_30d: float = Field(examples=[80])
    logins_30d_anteriores: float = Field(examples=[95])
    funcionalidades_usadas: float = Field(examples=[4])
    onboarding_concluido: float = Field(examples=[1])
    chamados_90d: float = Field(examples=[3])
    chamados_abertos: float = Field(examples=[1])
    faturas_atrasadas_90d: float = Field(examples=[0])
    nps: float | None = Field(examples=[8])


class ClienteHistorico(Cliente):
    cancelou: float = Field(examples=[0])
    data_foto: str | None = Field(default=None, examples=["01/01/2025"])
    tipo_cancelamento: str | None = Field(default=None, examples=["voluntario"])


class PedidoAnalise(BaseModel):
    model_config = ConfigDict(extra="forbid")

    historico: list[ClienteHistorico] = Field(min_length=1, max_length=MAX_LINHAS)
    atuais: list[Cliente] = Field(min_length=1, max_length=MAX_LINHAS)


LIMITES = (f"Envie de 1 a {inteiro(MAX_LINHAS)} clientes em cada lista, "
           f"em um pedido de até {MAX_CORPO_MB} MB.")


@rotas.post("/analises", status_code=201, description=LIMITES)
def criar(pedido: PedidoAnalise, empresa_id=Depends(empresa_da_chave), con=Depends(banco)):
    tabelas = pedido.model_dump()
    historico = pd.DataFrame(tabelas["historico"])
    if historico["data_foto"].isna().all():
        del historico["data_foto"]
    atuais = pd.DataFrame(tabelas["atuais"])
    try:
        relatorio = gerar_relatorio(historico, atuais)
        analise_id = analises.salvar(con, empresa_id, origem="api", relatorio=relatorio)
    except ErroNosDados as erro:
        return _recusar(str(erro), [_da_regra(p) for p in erro.problemas[:MAX_PROBLEMAS]],
                        len(erro.problemas))
    except (ValueError, OverflowError) as erro:
        raise HTTPException(422, "Confira a escala dos números enviados.") from erro
    auditar(con, "análise criada pela API", empresa_id=empresa_id, detalhe=f"Análise {analise_id}")
    return {"id": analise_id, "relatorio": relatorio}


@rotas.get("/analises")
def listar(empresa_id=Depends(empresa_da_chave), con=Depends(banco)):
    return [dict(item) for item in analises.listar(con, empresa_id)]


@rotas.get("/analises/{id}")
def obter(id: IdAnalise, empresa_id=Depends(empresa_da_chave), con=Depends(banco)):
    analise = analises.obter(con, empresa_id, id)
    if analise is None:
        raise HTTPException(404, "Análise não encontrada.")
    return analise


@rotas.delete("/analises/{id}", status_code=204)
def apagar(id: IdAnalise, empresa_id=Depends(empresa_da_chave), con=Depends(banco)):
    if not analises.apagar(con, empresa_id, id):
        raise HTTPException(404, "Análise não encontrada.")
    auditar(con, "análise apagada pela API", empresa_id=empresa_id, detalhe=f"Análise {id}")
