"""Simular um cliente digitado em um formulário. Nada é salvo."""
from fastapi import APIRouter, Depends, Request

from estanque.regras import ERRO
from estanque.simulacao import CAMPOS, simular, verificar_cliente
from web.banco import banco
from web.formatos import motivo, porcento1
from web.paginas import pagina
from web.rotas.importar import campos_do_formulario
from web.rotas.painel import origem_do_modelo, ultima_com_previsao
from web.seguranca import exigir_cliente, verificar_csrf

rotas = APIRouter(prefix="/simular", include_in_schema=False)

ROTULOS = {
    "meses_de_casa": "Meses como cliente",
    "mrr": "Receita mensal (R$)",
    "usuarios_contratados": "Licenças contratadas",
    "usuarios_ativos_30d": "Usuários ativos nos últimos 30 dias",
    "logins_30d": "Acessos nos últimos 30 dias",
    "logins_30d_anteriores": "Acessos nos 30 dias anteriores a esses",
    "funcionalidades_usadas": "Funcionalidades usadas",
    "onboarding_concluido": "Implantação concluída?",
    "chamados_90d": "Chamados criados nos últimos 90 dias",
    "chamados_abertos": "Chamados ainda em aberto",
    "faturas_atrasadas_90d": "Faturas atrasadas nos últimos 90 dias",
    "nps": "Nota de satisfação, de 0 a 10 (pode ficar em branco)",
}


def _pagina(request, usuario, con, base=None, status=200, **contexto):
    base = base or ultima_com_previsao(con, usuario["empresa_id"])
    return pagina(
        request, "simular/index.html", usuario=usuario, status=status,
        modelo=origem_do_modelo(base) if base else None,
        campos=[(c.nome, ROTULOS[c.nome]) for c in CAMPOS], porcento1=porcento1, motivo=motivo,
        **contexto,
    )


def _nota(p) -> dict:
    erro, correcao = p.erro, p.correcao
    if p.codigo == "vazio":  # aqui é um campo de formulário, não uma célula
        erro, correcao = "Campo em branco", "Preencha. Se não houve nenhum, escreva 0."
    return {"campo": ROTULOS.get(p.coluna, p.coluna), "erro": erro, "correcao": correcao,
            "impede": p.gravidade == ERRO, "valor": p.valor}


@rotas.get("")
def formulario(request: Request, usuario=Depends(exigir_cliente), con=Depends(banco)):
    return _pagina(request, usuario, con, valores={})


@rotas.post("", dependencies=[Depends(verificar_csrf)])
def calcular(request: Request, enviado=Depends(campos_do_formulario),
             usuario=Depends(exigir_cliente), con=Depends(banco)):
    valores = {c.nome: enviado.get(c.nome, "")[:40] for c in CAMPOS}
    base = ultima_com_previsao(con, usuario["empresa_id"])
    if not base or not origem_do_modelo(base)["utilizavel"]:
        return _pagina(request, usuario, con, base, status=422, valores=valores)
    verificacao = verificar_cliente(valores)
    notas = [_nota(p) for p in verificacao.problemas if p.coluna != "cliente_id"]
    if any(n["impede"] for n in notas):
        return _pagina(request, usuario, con, base, status=422, valores=valores, notas=notas)
    return _pagina(request, usuario, con, base, valores=valores, notas=notas,
                   resultado=simular(base["relatorio"]["modelo"], verificacao))
