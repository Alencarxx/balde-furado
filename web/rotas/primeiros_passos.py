"""Primeiros passos: o que falta até o primeiro resultado.

O progresso vem do que existe no banco da empresa, nunca de cliques. A única escolha
guardada é a de cada usuário que dispensou o cartão do painel.
"""
import json
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from fastapi.responses import RedirectResponse

from estanque.modelo import MINIMO_POR_CLASSE
from estanque.regras import JANELA_DIAS
from web.banco import banco
from web.seguranca import exigir_cliente, verificar_csrf

rotas = APIRouter(prefix="/primeiros-passos", include_in_schema=False)

BRASILIA = timezone(timedelta(hours=-3))  # sem horário de verão desde 2019
# Como o relatório é gravado quando traz só o diagnóstico (ver web/analises.py).
SEM_PREVISAO = '%"previsao": null%'
MINIMO = (f"pelo menos {MINIMO_POR_CLASSE} clientes que cancelaram e {MINIMO_POR_CLASSE} "
          "que ficaram no histórico")


def _existe(con, sql: str, *parametros) -> bool:
    return con.execute(sql, parametros).fetchone() is not None


def _conferiu(con, empresa_id: int) -> bool:
    """Só vale a conferência feita depois do prazo: antes dele o acerto ainda não diz nada."""
    linhas = con.execute("SELECT resultado FROM verificacoes WHERE empresa_id = ?", (empresa_id,)).fetchall()
    return any(json.loads(linha["resultado"]).get("dias", 0) >= JANELA_DIAS for linha in linhas)


def _liberada_em(criada_em: str):
    """O dia, no horário de Brasília, em que a análise completa o prazo. O banco grava em UTC."""
    quando = datetime.fromisoformat(criada_em).replace(tzinfo=timezone.utc)
    return quando.astimezone(BRASILIA).date() + timedelta(days=JANELA_DIAS)


def passos(con, empresa_id: int) -> list[dict]:
    """Os cinco passos da empresa, cada um com o botão para a tela certa."""
    tem_analise = _existe(con, "SELECT 1 FROM analises WHERE empresa_id = ? LIMIT 1", empresa_id)
    # A mais antiga com previsão: é a primeira que dá para conferir.
    prevista = con.execute(
        "SELECT criada_em FROM analises WHERE empresa_id = ? AND relatorio NOT LIKE ? ORDER BY id LIMIT 1",
        (empresa_id, SEM_PREVISAO),
    ).fetchone()
    contatou = _existe(con, "SELECT 1 FROM acompanhamento WHERE empresa_id = ? LIMIT 1", empresa_id)
    so_diagnostico = tem_analise and prevista is None

    contatar = ("Em Esta semana, veja os clientes que mais valem a pena atender e marque "
                "quem você já contatou.")
    conferir = (f"{JANELA_DIAS} dias depois da análise, informe quem cancelou, em Resultados, "
                "para saber se a previsão acertou.")
    destino_contato, botao_contato = "/esta-semana", "Abrir Esta semana"
    if so_diagnostico:
        contatar = ("Sua análise traz só o diagnóstico e ainda não aponta quem atender. "
                    f"Para isso são precisos {MINIMO}.")
        conferir = "Só dá para conferir o acerto de uma análise com previsão por cliente."
        destino_contato, botao_contato = "/importar#verificar", "Enviar um histórico maior"
    elif prevista is not None:
        liberada = _liberada_em(prevista["criada_em"])
        if liberada > datetime.now(BRASILIA).date():
            conferir += f" No seu caso, a partir de {liberada:%d/%m/%Y}."
        else:
            conferir += " Sua primeira análise já completou o prazo."

    def passo(numero, titulo, texto, botao, destino, feito, extras=()):
        return {"numero": numero, "titulo": titulo, "texto": texto, "botao": botao,
                "destino": destino, "feito": feito, "extras": extras}

    return [
        # Quem já tem análise preparou e verificou a planilha: a análise só sai sem erros.
        passo(1, "Prepare a planilha",
              "São dois arquivos: o histórico e os clientes atuais. Baixe os modelos ou use a sua "
              "própria planilha: o Estanque sugere a correspondência das colunas.",
              "Ver o que enviar", "/importar#modelos", tem_analise,
              (("/modelos/historico.xlsx", "Modelo do histórico (.xlsx)"),
               ("/modelos/atuais.xlsx", "Modelo dos clientes atuais (.xlsx)"))),
        passo(2, "Verifique os dados",
              "Escolha os arquivos e use Verificar arquivos. Você vê todos os problemas de uma vez, "
              "com a linha, a coluna e como corrigir.",
              "Verificar arquivos", "/importar#verificar", tem_analise),
        passo(3, "Gere a análise",
              "Com os dois arquivos sem erro, clique em Gerar análise. Para saber quem está em risco, "
              f"são precisos {MINIMO}. Com menos, você recebe só o diagnóstico.",
              "Gerar a análise", "/importar#verificar", tem_analise),
        passo(4, "Contate os primeiros clientes", contatar, botao_contato, destino_contato, contatou),
        passo(5, f"Depois de {JANELA_DIAS} dias, confira o acerto", conferir,
              "Abrir Resultados", "/resultados", _conferiu(con, empresa_id)),
    ]


def para_o_painel(con, usuario) -> dict:
    lista = passos(con, usuario["empresa_id"])
    faltam = [p for p in lista if not p["feito"]]
    return {
        "lista": lista, "faltam": faltam, "feitos": len(lista) - len(faltam),
        "dispensado": _existe(con, "SELECT 1 FROM passos_dispensados WHERE usuario_id = ?", usuario["id"]),
    }


@rotas.post("/dispensar", dependencies=[Depends(verificar_csrf)])
def dispensar(usuario=Depends(exigir_cliente), con=Depends(banco)):
    con.execute("INSERT INTO passos_dispensados (usuario_id) VALUES (?) "
                "ON CONFLICT (usuario_id) DO NOTHING", (usuario["id"],))
    return RedirectResponse("/painel", 303)


@rotas.post("/reabrir", dependencies=[Depends(verificar_csrf)])
def reabrir(usuario=Depends(exigir_cliente), con=Depends(banco)):
    con.execute("DELETE FROM passos_dispensados WHERE usuario_id = ?", (usuario["id"],))
    return RedirectResponse("/painel", 303)
