"""Conferência das previsões e evolução das análises no tempo."""
import json
from datetime import datetime, timedelta, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response, UploadFile
from fastapi.responses import RedirectResponse

from estanque.checagem import agrupar
from estanque.regras import ERRO, JANELA_DIAS, ErroNosDados
from estanque.relatorio import MAX_CORPO_MB, MAX_LINHAS
from estanque.verificacao import avaliar, gerar_modelo_resultados, ler_resultados, resumir
from web import analises
from web.banco import auditar, banco
from web.formatos import inteiro, porcento1, reais
from web.paginas import pagina
from web.seguranca import exigir_cliente, verificar_csrf

rotas = APIRouter(prefix="/resultados", include_in_schema=False)

BRASILIA = timezone(timedelta(hours=-3))  # sem horário de verão desde 2019
# Cada relatório pode ter milhares de clientes: mais que isto pesa demais na Vercel.
MAX_COMPARADAS = 24
AnaliseId = Annotated[int, Path(ge=1, le=2**63 - 1)]


def _quando(criada_em: str) -> datetime:
    """O banco grava em UTC."""
    return datetime.fromisoformat(criada_em).replace(tzinfo=timezone.utc).astimezone(BRASILIA)


def _hoje():
    return datetime.now(BRASILIA).date()


def _analise(con, empresa_id: int, analise_id: int) -> dict:
    analise = analises.obter(con, empresa_id, analise_id)
    if analise is None:
        raise HTTPException(404, "Análise não encontrada.")
    return analise


def _clientes(analise: dict) -> list[dict] | None:
    previsao = analise["relatorio"]["previsao"]
    return previsao["clientes"] if previsao else None


def _verificacoes(con, empresa_id: int) -> dict[int, dict]:
    linhas = con.execute(
        "SELECT analise_id, criada_em, resultado FROM verificacoes WHERE empresa_id = ?", (empresa_id,)
    ).fetchall()
    return {
        linha["analise_id"]: {**json.loads(linha["resultado"]), "criada_em": linha["criada_em"]}
        for linha in linhas
    }


def _evolucao(con, empresa_id: int) -> tuple[list[dict], bool]:
    """Da mais antiga para a mais nova, e se ficaram análises de fora."""
    lista = analises.listar(con, empresa_id, MAX_COMPARADAS + 1)
    conferidas = _verificacoes(con, empresa_id)
    itens = []
    # Um relatório por vez, para não guardar todos na memória.
    for linha in reversed(lista[:MAX_COMPARADAS]):
        analise = analises.obter(con, empresa_id, linha["id"])
        if analise is None:  # apagada enquanto a página era montada
            continue
        relatorio = analise["relatorio"]
        previsao = relatorio["previsao"]
        resumo = conferidas.get(analise["id"])
        itens.append({
            "id": analise["id"],
            "quando": _quando(analise["criada_em"]),
            "mrr": relatorio["atuais"]["mrr"],
            "clientes": relatorio["atuais"]["clientes"],
            "mrr_em_risco": previsao["mrr_em_risco"] if previsao else None,
            "verificacao": resumo,
            "avaliacao": avaliar(resumo) if resumo else None,
        })
    return itens, len(lista) > MAX_COMPARADAS


def _graficos(itens: list[dict]) -> dict:
    datas = [i["quando"].strftime("%d/%m/%y") for i in itens]
    for posicao, item in enumerate(itens):
        item["data"] = item["quando"].strftime("%d/%m/%Y às %H:%M")
        # Com duas análises no mesmo dia, o eixo precisa da hora.
        hora = item["quando"].strftime(" %H:%M") if datas.count(datas[posicao]) > 1 else ""
        item["rotulo"] = datas[posicao] + hora

    def serie(campo):
        return [{"rotulo": i["rotulo"], "valor": i[campo], "detalhe": f"Análise de {i['data']}"}
                for i in itens if i[campo] is not None]

    return {
        "risco": serie("mrr_em_risco"),
        "receita": serie("mrr"),
        "clientes": serie("clientes"),
        # Só as conferidas com casos suficientes: 1 acerto em 1 pareceria 100%.
        "acerto": [
            {"rotulo": i["rotulo"], "valor": i["avaliacao"]["acerto"],
             "referencia": i["avaliacao"]["taxa"],
             "detalhe": (f"{inteiro(i['verificacao']['acertos_topo'])} de "
                         f"{inteiro(i['verificacao']['cancelamentos'])}; o acaso acertaria "
                         f"{porcento1(i['avaliacao']['taxa'])}")}
            for i in itens if i["avaliacao"] and i["avaliacao"]["conclui"]
        ],
    }


@rotas.get("")
def evolucao(request: Request, usuario=Depends(exigir_cliente), con=Depends(banco)):
    itens, ha_mais = _evolucao(con, usuario["empresa_id"])
    return pagina(
        request, "resultados/index.html", usuario=usuario, itens=itens, ha_mais=ha_mais,
        graficos=_graficos(itens), maximo=MAX_COMPARADAS, janela=JANELA_DIAS,
        inteiro=inteiro, porcento1=porcento1, formatar_reais=reais,
    )


def _partes(problemas) -> list[dict]:
    """O mesmo formato da lista de Importar dados."""
    saida = []
    for titulo, impede in (("Impede a conferência", True), ("Atenção", False)):
        dos = [p for p in problemas if (p.gravidade == ERRO) == impede]
        grupos, ocultos = agrupar(dos)
        saida.append({"titulo": titulo, "erro": impede, "grupos": grupos, "ocultos": ocultos,
                      "total": len(dos)})
    return saida


def _pagina_conferir(request, con, usuario, analise: dict, erro=None, problemas=()):
    resumo = _verificacoes(con, usuario["empresa_id"]).get(analise["id"])
    feita = _quando(analise["criada_em"])
    liberada = feita.date() + timedelta(days=JANELA_DIAS)
    return pagina(
        request, "resultados/conferir.html", usuario=usuario, status=422 if erro else 200, erro=erro,
        analise_id=analise["id"], data=feita.strftime("%d/%m/%Y às %H:%M"),
        partes=_partes(problemas) if problemas else [],
        liberada=liberada.strftime("%d/%m/%Y"), faltam=max(0, (liberada - _hoje()).days),
        janela=JANELA_DIAS, tem_previsao=_clientes(analise) is not None,
        resumo=resumo, avaliacao=avaliar(resumo) if resumo else None,
        conferida_em=_quando(resumo["criada_em"]).strftime("%d/%m/%Y") if resumo else None,
        max_linhas=inteiro(MAX_LINHAS), max_corpo_mb=MAX_CORPO_MB,
        inteiro=inteiro, porcento1=porcento1, formatar_reais=reais,
    )


@rotas.get("/{analise_id}")
def conferir(request: Request, analise_id: AnaliseId,
             usuario=Depends(exigir_cliente), con=Depends(banco)):
    return _pagina_conferir(request, con, usuario, _analise(con, usuario["empresa_id"], analise_id))


@rotas.get("/{analise_id}/modelo.xlsx")
def modelo(analise_id: AnaliseId, usuario=Depends(exigir_cliente), con=Depends(banco)):
    clientes = _clientes(_analise(con, usuario["empresa_id"], analise_id))
    if clientes is None:
        raise HTTPException(404, "Esta análise não tem previsão por cliente.")
    return Response(
        gerar_modelo_resultados(clientes),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="resultados-analise-{analise_id}.xlsx"'},
    )


@rotas.post("/{analise_id}", dependencies=[Depends(verificar_csrf)])
def enviar(request: Request, analise_id: AnaliseId, arquivo: UploadFile | None = None,
           usuario=Depends(exigir_cliente), con=Depends(banco)):
    empresa_id = usuario["empresa_id"]
    analise = _analise(con, empresa_id, analise_id)
    try:
        clientes = _clientes(analise)
        if clientes is None:
            raise ErroNosDados("Esta análise não tem previsão por cliente para conferir.")
        if not arquivo or not arquivo.filename:
            raise ErroNosDados("Selecione o arquivo com os resultados.")
        avisos = []
        resumo = resumir(clientes, ler_resultados(arquivo.filename, arquivo.file.read(), avisos))
    except ErroNosDados as erro:
        return _pagina_conferir(request, con, usuario, analise, str(erro), erro.problemas)
    # Só contagens: o resumo guardado não leva códigos nem valores do arquivo.
    resumo["avisos"] = [{"erro": g["erro"], "total": g["total"]} for g in agrupar(avisos)[0]]
    resumo["dias"] = (_hoje() - _quando(analise["criada_em"]).date()).days
    con.execute(
        """INSERT INTO verificacoes (analise_id, empresa_id, resultado) VALUES (?, ?, ?)
           ON CONFLICT (analise_id) DO UPDATE
           SET resultado = excluded.resultado, criada_em = CURRENT_TIMESTAMP""",
        (analise_id, empresa_id, json.dumps(resumo, ensure_ascii=False, allow_nan=False)),
    )
    auditar(con, "resultado conferido", usuario["id"], empresa_id, f"Análise {analise_id}")
    return RedirectResponse(f"/resultados/{analise_id}", 303)
