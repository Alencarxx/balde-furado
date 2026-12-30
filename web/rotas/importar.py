import re

from fastapi import APIRouter, Depends, HTTPException, Request, Response, UploadFile
from fastapi.responses import RedirectResponse, StreamingResponse

from estanque.checagem import TITULOS, Checagem, agrupar, checar, prontidao
from estanque.marcacao import planilha_marcada
from estanque.planilhas import gerar_modelo_xlsx
from estanque.regras import ERRO, texto_de
from estanque.relatorio import MAX_CORPO_MB, MAX_LINHAS, gerar_relatorio
from web import analises
from web.banco import auditar, banco
from web.formatos import inteiro
from web.paginas import pagina
from web.seguranca import exigir_cliente, verificar_csrf

rotas = APIRouter(include_in_schema=False)

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PARCIAL = "x-estanque-parcial"  # o importar.js pede só o trecho com o resultado
# Células coladas vêm num campo de texto; o padrão do framework para campos é só 1 MB.
LIMITE_DO_FORMULARIO = {"max_part_size": MAX_CORPO_MB * 1024 * 1024}
MARCADAS = {"historico": "historico-marcado.xlsx", "atuais": "clientes-atuais-marcado.xlsx"}


def _modelo(historico: bool):
    nome = "historico.xlsx" if historico else "atuais.xlsx"
    return Response(
        gerar_modelo_xlsx(historico), media_type=XLSX,
        headers={"Content-Disposition": f'attachment; filename="{nome}"'},
    )


@rotas.get("/modelos/historico.xlsx")
def modelo_historico():
    return _modelo(True)


@rotas.get("/modelos/atuais.xlsx")
def modelo_atuais():
    return _modelo(False)


def _pagina(request, usuario, con, erro=None, status=None, **contexto):
    status = status or (422 if erro else 200)
    if request.headers.get(PARCIAL):
        return pagina(request, "importar/_resultado.html", usuario=usuario, erro=erro, status=status,
                      **contexto)
    return pagina(
        request, "importar/index.html", usuario=usuario, erro=erro, status=status,
        anteriores=analises.listar(con, usuario["empresa_id"]), recarregada=True,
        max_linhas=inteiro(MAX_LINHAS), max_corpo_mb=MAX_CORPO_MB, **contexto,
    )


@rotas.get("/importar")
def importar(request: Request, usuario=Depends(exigir_cliente), con=Depends(banco)):
    return _pagina(request, usuario, con)


async def campos_do_formulario(request: Request) -> dict[str, str]:
    return {nome: valor for nome, valor in (await request.form()).multi_items() if isinstance(valor, str)}


def _linhas_iguais(texto: str) -> str:
    return texto.replace("\r\n", "\n").replace("\r", "\n")


def escolhas_do_formulario(campos: dict) -> dict:
    """A correspondência de colunas, só depois que a pessoa a confirmou.

    Cada campo é `mapa_<arquivo>_<coluna>` = "posição:nome na planilha", ou vazio.
    """
    escolhas = {}
    if campos.get("mapa_confirmado") != "1":
        return escolhas
    for campo, valor in campos.items():
        achado = re.fullmatch(r"mapa_(historico|atuais)_([a-z0-9_]+)", campo)
        if achado:
            posicao, _, nome = valor.partition(":")
            escolha = (int(posicao), _linhas_iguais(nome).strip()) if posicao.isdecimal() else (None, "")
            escolhas.setdefault(achado[1], {})[achado[2]] = escolha
    return escolhas


class DuasEntradas(ValueError):
    """Veio arquivo e texto colado para a mesma tabela: não dá para saber qual vale."""


def envios_do_formulario(campos: dict, arquivos: dict[str, UploadFile | None]) -> dict:
    """{chave: (nome, bytes do arquivo ou texto colado) ou None}. `arquivos` diz quais chaves ler.

    Lidos na memória: nada vai para o disco nem para o banco.
    """
    envios = {}
    for chave, arquivo in arquivos.items():
        colado = campos.get(f"colado_{chave}", "")
        tem_arquivo = bool(arquivo and arquivo.filename)
        if tem_arquivo and colado.strip():
            raise DuasEntradas(f"{TITULOS[chave]} — você escolheu um arquivo e também colou células. "
                               "Use só um dos dois.")
        if tem_arquivo:
            envios[chave] = (arquivo.filename, arquivo.file.read())
        else:  # o nome só serve à planilha marcada, que trata o texto como um CSV
            envios[chave] = ("colado.csv", colado) if colado.strip() else None
    return envios


def _colunas_para_escolher(arquivo) -> dict | None:
    """O que a tela mostra na correspondência: o que foi reconhecido como o quê."""
    if not arquivo.verificacao:
        return None
    planilha = arquivo.planilha
    cabecalho = [_linhas_iguais(nome) for nome in planilha.cabecalho]
    linhas = []
    for item in arquivo.verificacao.colunas:
        escolhida = item.posicao if item.posicao is not None else item.sugestao
        exemplo = ""
        if escolhida is not None:
            exemplo = next((t for _, linha in planilha.linhas[:50]
                            if (t := texto_de(linha[escolhida])) is not None), "")
        if item.posicao is not None:
            como = item.como
        elif item.sugestao is not None:
            como = f"sugestão ({item.motivo_sugestao}): confirme"
        else:
            como = "não encontrada"
        linhas.append({
            "coluna": item.coluna, "obrigatoria": item.obrigatoria, "escolhida": escolhida,
            "como": como, "exemplo": exemplo[:40], "certa": item.como == "mesmo nome",
            "pendente": item.posicao is None and (item.obrigatoria or item.sugestao is not None),
        })
    return {
        "linhas": linhas,
        "opcoes": [(posicao, nome, nome[:60] or f"coluna {posicao + 1} (sem nome)")
                   for posicao, nome in enumerate(cabecalho)],
        "abrir": any(x["pendente"] or x["como"] == "escolhida por você" for x in linhas),
    }


def arquivos_da_checagem(checagem: Checagem) -> list[dict]:
    """O que o _arquivos.html precisa: os problemas e a correspondência de cada tabela."""
    arquivos = []
    for chave, arquivo in checagem.arquivos.items():
        partes = []
        for titulo, gravidade_erro in (("Impede a análise", True), ("Atenção", False)):
            problemas = [p for p in arquivo.problemas if (p.gravidade == ERRO) == gravidade_erro]
            grupos, ocultos = agrupar(problemas)
            partes.append({"titulo": titulo, "erro": gravidade_erro, "grupos": grupos,
                           "ocultos": ocultos, "total": len(problemas)})
        arquivos.append({
            "chave": chave, "titulo": arquivo.titulo, "partes": partes,
            "erros": len(arquivo.erros), "atencoes": len(arquivo.problemas) - len(arquivo.erros),
            "linhas": len(arquivo.planilha.linhas) if arquivo.planilha.legivel else None,
            "marcavel": arquivo.planilha.legivel and bool(arquivo.problemas),
            "colunas": _colunas_para_escolher(arquivo),
            "colado": arquivo.colado,
        })
    return arquivos


def _relatorio_da_checagem(checagem: Checagem, escolhas: dict) -> dict:
    """O que o _resultado.html precisa."""
    return {
        "arquivos": arquivos_da_checagem(checagem), "erros": len(checagem.erros),
        "aprovada": checagem.aprovada,
        "faltando": [titulo for chave, titulo in TITULOS.items() if chave not in checagem.arquivos],
        "prontidao": prontidao(checagem), "confirmado": bool(escolhas),
    }


def primeiro_erro(checagem: Checagem) -> str:
    primeiro = checagem.erros[0]
    mensagem = f"{TITULOS[primeiro.arquivo]} — {primeiro.frase}"
    outros = len(checagem.erros) - 1
    if outros:
        mensagem += f" (e mais {inteiro(outros)}: veja a lista abaixo)"
    return mensagem


def baixar_marcada(checagem: Checagem, chave: str, nome_original: str) -> StreamingResponse:
    conteudo = memoryview(planilha_marcada(checagem.arquivos[chave], nome_original))
    # Em pedaços: resposta em streaming não entra no limite de 4,5 MB da Vercel.
    partes = (bytes(conteudo[i:i + 65_536]) for i in range(0, len(conteudo), 65_536))
    return StreamingResponse(
        partes, media_type=XLSX,
        headers={"Content-Disposition": f'attachment; filename="{MARCADAS[chave]}"'},
    )


@rotas.post("/importar/verificar", dependencies=[Depends(verificar_csrf)],
            form_limits=LIMITE_DO_FORMULARIO)
def verificar(request: Request, historico: UploadFile | None = None, atuais: UploadFile | None = None,
              campos=Depends(campos_do_formulario), usuario=Depends(exigir_cliente), con=Depends(banco)):
    escolhas = escolhas_do_formulario(campos)
    try:
        envios = envios_do_formulario(campos, {"historico": historico, "atuais": atuais})
    except DuasEntradas as erro:
        return _pagina(request, usuario, con, str(erro))
    if not any(envios.values()):
        return _pagina(request, usuario, con,
                       "Selecione pelo menos um arquivo para verificar ou cole as células.")
    checagem = checar(envios, escolhas)
    return _pagina(request, usuario, con, relatorio=_relatorio_da_checagem(checagem, escolhas))


@rotas.post("/importar/marcada", dependencies=[Depends(verificar_csrf)],
            form_limits=LIMITE_DO_FORMULARIO)
def marcada(request: Request, historico: UploadFile | None = None, atuais: UploadFile | None = None,
            campos=Depends(campos_do_formulario), usuario=Depends(exigir_cliente), con=Depends(banco)):
    chave = campos.get("arquivo_marcado", "")
    if chave not in MARCADAS:
        raise HTTPException(400, "Escolha qual planilha baixar.")
    escolhas = escolhas_do_formulario(campos)
    try:
        envios = envios_do_formulario(campos, {"historico": historico, "atuais": atuais})
    except DuasEntradas as erro:
        return _pagina(request, usuario, con, str(erro))
    if not envios[chave]:
        return _pagina(request, usuario, con,
                       f"{TITULOS[chave]} — selecione o arquivo ou cole as células de novo.")
    checagem = checar(envios, escolhas)
    arquivo = checagem.arquivos[chave]
    if not arquivo.planilha.legivel:
        return _pagina(request, usuario, con, f"{TITULOS[chave]} — {arquivo.erros[0].frase}",
                       relatorio=_relatorio_da_checagem(checagem, escolhas))
    return baixar_marcada(checagem, chave, envios[chave][0])


@rotas.post("/importar", dependencies=[Depends(verificar_csrf)], form_limits=LIMITE_DO_FORMULARIO)
def enviar(request: Request, historico: UploadFile | None = None, atuais: UploadFile | None = None,
           campos=Depends(campos_do_formulario), usuario=Depends(exigir_cliente), con=Depends(banco)):
    empresa_id = usuario["empresa_id"]
    escolhas = escolhas_do_formulario(campos)
    try:
        envios = envios_do_formulario(campos, {"historico": historico, "atuais": atuais})
    except DuasEntradas as erro:
        return _pagina(request, usuario, con, str(erro))
    for chave, envio in envios.items():
        if not envio:
            return _pagina(request, usuario, con,
                           f"{TITULOS[chave]} — selecione um arquivo ou cole as células.")
    checagem = checar(envios, escolhas)
    if checagem.erros:
        return _pagina(request, usuario, con, primeiro_erro(checagem),
                       relatorio=_relatorio_da_checagem(checagem, escolhas))
    # Nada é lido de outro jeito em silêncio: mostre antes de analisar.
    if checagem.conversoes and campos.get("ciente") != "1":
        return _pagina(request, usuario, con, confirmar=True,
                       relatorio=_relatorio_da_checagem(checagem, escolhas))
    try:
        dados = [checagem.arquivos[c].verificacao.dados.reset_index(drop=True) for c in TITULOS]
        relatorio = gerar_relatorio(*dados)
        analise_id = analises.salvar(con, empresa_id, origem="arquivo", relatorio=relatorio)
    except (ValueError, OverflowError):
        return _pagina(request, usuario, con, "Confira se os números são finitos e estão na escala correta.")
    auditar(con, "análise importada", usuario["id"], empresa_id, f"Análise {analise_id}")
    destino = f"/painel?analise={analise_id}"
    if request.headers.get(PARCIAL):
        return Response(status_code=204, headers={"X-Estanque-Destino": destino})
    return RedirectResponse(destino, 303)


@rotas.post("/importar/{analise_id}/apagar", dependencies=[Depends(verificar_csrf)])
def apagar(analise_id: int, usuario=Depends(exigir_cliente), con=Depends(banco)):
    empresa_id = usuario["empresa_id"]
    if not 1 <= analise_id < 2**63 or not analises.apagar(con, empresa_id, analise_id):
        raise HTTPException(404, "Análise não encontrada.")
    auditar(con, "análise apagada", usuario["id"], empresa_id, f"Análise {analise_id}")
    return RedirectResponse("/importar", 303)
