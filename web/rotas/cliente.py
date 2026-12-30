"""A página de um cliente: motivo, ação, responsável, prazo e linha do tempo.

O endereço leva a análise e a linha, nunca o código: ele pode ter barra, acento ou
ser longo. Empresa e usuário vêm sempre da sessão.
"""
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Path, Query, Request
from fastapi.responses import RedirectResponse

from estanque.fatos import frases
from web import contatos
from web.banco import auditar, banco
from web.formatos import codigo_curto, motivo, porcento1
from web.paginas import pagina
from web.rotas.importar import campos_do_formulario
from web.rotas.painel import buscar_cliente, data_hora, origem_do_modelo, ultima_com_previsao
from web.seguranca import exigir_cliente, verificar_csrf

rotas = APIRouter(prefix="/cliente", include_in_schema=False)

Analise = Annotated[int, Query(ge=1, le=2**63 - 1)]
Linha = Annotated[int, Query(ge=0, le=2**63 - 1)]
ContatoId = Annotated[int, Path(ge=1, le=2**63 - 1)]
CSRF = [Depends(verificar_csrf)]


def _endereco(analise: int, linha: int, ancora: str = "") -> str:
    return f"/cliente?analise={analise}&linha={linha}{ancora}"


def _pagina(request, usuario, con, analise_id: int, linha: int, status=200, **contexto):
    empresa = usuario["empresa_id"]
    analise, cliente = buscar_cliente(con, empresa, analise_id, linha)
    codigo = str(cliente["cliente_id"])
    situacao = con.execute(
        "SELECT situacao FROM acompanhamento WHERE empresa_id = ? AND cliente_id = ?", (empresa, codigo)
    ).fetchone()
    # A lista pode ter mudado: avise e leve à análise mais nova, se o cliente está nela.
    nova, atual = None, ultima_com_previsao(con, empresa)
    if atual and atual["id"] > analise["id"]:
        posicao = next((i for i, c in enumerate(atual["relatorio"]["previsao"]["clientes"])
                        if str(c["cliente_id"]) == codigo), None)
        nova = {"endereco": None if posicao is None else _endereco(atual["id"], posicao)}
    registros = [{**dict(r), "quando": data_hora(r["criado_em"])}
                 for r in contatos.historico(con, empresa, codigo)]
    return pagina(
        request, "cliente/index.html", usuario=usuario, status=status, analise_id=analise_id, linha=linha,
        cliente=cliente, codigo=codigo_curto(codigo), fatos=frases(cliente.get("fatos")), motivo=motivo,
        porcento1=porcento1, descricao=data_hora(analise["criada_em"]), nova=nova,
        situacao=situacao["situacao"] if situacao else "nenhuma",
        acompanhamento=contatos.acompanhamento(con, empresa, codigo),
        equipe=contatos.equipe(con, empresa), registros=registros, canais=contatos.CANAIS,
        resultados=contatos.RESULTADOS, max_nota=contatos.MAX_NOTA,
        max_historico=contatos.MAX_HISTORICO, modelo=origem_do_modelo(analise), **contexto,
    )


@rotas.get("")
def cliente_da_lista(request: Request, analise: Analise, linha: Linha,
                     usuario=Depends(exigir_cliente), con=Depends(banco)):
    return _pagina(request, usuario, con, analise, linha)


@rotas.post("/responsavel", dependencies=CSRF)
def definir_responsavel(request: Request, analise: Analise, linha: Linha,
                        campos=Depends(campos_do_formulario),
                        usuario=Depends(exigir_cliente), con=Depends(banco)):
    # Lido cru: o FastAPI trataria o "Ninguém" (vazio) como campo que não veio.
    responsavel, prazo = campos.get("responsavel"), campos.get("prazo", "")
    empresa = usuario["empresa_id"]
    codigo = str(buscar_cliente(con, empresa, analise, linha)[1]["cliente_id"])

    def recusar(mensagem):
        return _pagina(request, usuario, con, analise, linha, 400, erro=mensagem)

    anterior = contatos.acompanhamento(con, empresa, codigo)
    if responsavel is None:
        # Responsável desativado aparece bloqueado na tela, e o navegador não o envia: mantenha.
        escolhido = anterior["responsavel_id"] if anterior else None
    elif not responsavel:
        escolhido = None
    else:
        ativos = {str(p["id"]): p["id"] for p in contatos.equipe(con, empresa)}
        if responsavel not in ativos:
            return recusar("Escolha uma pessoa ativa da sua empresa.")
        escolhido = ativos[responsavel]
    try:
        data = contatos.ler_prazo(prazo)
    except ValueError:
        return recusar("Confira o prazo: use uma data como 31/12/2026.")
    contatos.definir(con, empresa, codigo, escolhido, data)
    auditar(con, "responsável e prazo", usuario["id"], empresa,
            f"{f'usuário {escolhido}' if escolhido else 'sem responsável'}, "
            f"{'com' if data else 'sem'} prazo")
    return RedirectResponse(_endereco(analise, linha, "#responsavel"), 303)


@rotas.post("/contatos", dependencies=CSRF)
def registrar_contato(request: Request, analise: Analise, linha: Linha,
                      canal: Annotated[str, Form()] = "", resultado: Annotated[str, Form()] = "",
                      nota: Annotated[str, Form()] = "", voltar: Annotated[str, Form()] = "",
                      usuario=Depends(exigir_cliente), con=Depends(banco)):
    empresa = usuario["empresa_id"]
    codigo = str(buscar_cliente(con, empresa, analise, linha)[1]["cliente_id"])
    nota = contatos.limpar_nota(nota)
    erro = None
    if canal not in contatos.CANAIS or resultado not in contatos.RESULTADOS:
        erro = "Escolha o canal e o resultado do contato."
    elif len(nota) > contatos.MAX_NOTA:
        erro = f"A nota tem {len(nota)} caracteres. O limite é de {contatos.MAX_NOTA}."
    if erro:  # o que foi digitado volta para o formulário
        return _pagina(request, usuario, con, analise, linha, 400, erro=erro,
                       digitado={"canal": canal, "resultado": resultado, "nota": nota})
    contato = contatos.registrar(con, empresa, codigo, usuario["id"], canal, resultado, nota)
    auditar(con, "contato registrado", usuario["id"], empresa, f"contato {contato}: {canal}, {resultado}")
    destinos = {"esta-semana": "/esta-semana", "esta-semana-meus": "/esta-semana?meus=1"}
    # Só destinos fixos: o formulário não escolhe o endereço.
    return RedirectResponse(destinos.get(voltar, _endereco(analise, linha, "#linha-do-tempo")), 303)


@rotas.post("/contatos/{contato_id}/excluir", dependencies=CSRF)
def excluir_contato(contato_id: ContatoId, analise: Analise, linha: Linha,
                    usuario=Depends(exigir_cliente), con=Depends(banco)):
    empresa = usuario["empresa_id"]
    codigo = str(buscar_cliente(con, empresa, analise, linha)[1]["cliente_id"])
    criador = contatos.autor(con, empresa, codigo, contato_id)
    if criador is None:
        raise HTTPException(404, "Contato não encontrado.")
    if criador != usuario["id"]:
        raise HTTPException(403, "Só quem registrou o contato pode excluí-lo.")
    contatos.excluir(con, empresa, contato_id, usuario["id"])
    auditar(con, "contato excluído", usuario["id"], empresa, f"contato {contato_id}")
    return RedirectResponse(_endereco(analise, linha, "#linha-do-tempo"), 303)
