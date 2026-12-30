"""Central de ajuda: os manuais que acompanham o sistema e os artigos do administrador.

Os manuais são arquivos em web/artigos/<manual>/, na ordem do nome. O formato é o mesmo
dos artigos escritos na tela: texto simples, sem HTML. A tela escapa tudo.

    # Título                        (só nos arquivos)
    resumo: uma frase               (só nos arquivos)
    tela: /importar | Importar dados   (opcional, só nos arquivos)

    Parágrafos separados por linha em branco.
    ## Subtítulo
    - item de lista
    1. item numerado
"""
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

from estanque.relatorio import MAX_CORPO_MB, MAX_LINHAS
from web.formatos import inteiro

PASTA = Path(__file__).parent / "artigos"
MANUAIS = {"usuario": "Manual do usuário", "admin": "Manual do administrador"}
PUBLICOS = {"todos": "Todos", "admin": "Só administradores"}
MAX_TITULO = 120
MAX_TEXTO = 20_000
MAX_ARTIGOS = 200  # criados na tela
MAX_BUSCA = 100
_ITEM = re.compile(r"(-|\d{1,3}\.)\s+(.*)")


def blocos(texto: str) -> list[tuple[str, object]]:
    """[("titulo"|"paragrafo", texto) | ("lista"|"numerada", [itens])]."""
    saida, paragrafo = [], []

    def fechar():
        if paragrafo:
            saida.append(("paragrafo", " ".join(paragrafo)))
            paragrafo.clear()

    anterior_era_item = False
    for linha in texto.split("\n"):
        linha = linha.strip()
        item = _ITEM.fullmatch(linha)
        if not linha:
            fechar()
        elif linha.startswith("## "):
            fechar()
            saida.append(("titulo", linha[3:].strip()))
        elif item:
            fechar()
            tipo = "lista" if item[1] == "-" else "numerada"
            if anterior_era_item and saida[-1][0] == tipo:
                saida[-1][1].append(item[2])
            else:
                saida.append((tipo, [item[2]]))
        else:
            paragrafo.append(linha)
        anterior_era_item = bool(item)
    fechar()
    return saida


def _ler(caminho: Path) -> dict:
    texto = caminho.read_text(encoding="utf-8")
    texto = (texto.replace("{max_linhas}", inteiro(MAX_LINHAS))
             .replace("{max_mb}", str(MAX_CORPO_MB)))
    cabecalho, _, corpo = texto.partition("\n\n")
    linhas = cabecalho.split("\n")
    campos = dict(linha.split(": ", 1) for linha in linhas[1:])
    tela = None
    if "tela" in campos:
        destino, rotulo = campos["tela"].split(" | ", 1)
        tela = {"destino": destino, "rotulo": rotulo}
    slug = caminho.stem.split("-", 1)[1]  # "01-primeiros-passos" -> "primeiros-passos"
    return {
        "endereco": f"/ajuda/{caminho.parent.name}/{slug}", "slug": slug,
        "titulo": linhas[0].removeprefix("# ").strip(), "resumo": campos.get("resumo", ""),
        "tela": tela, "texto": corpo,
    }


@lru_cache(maxsize=None)
def manual(nome: str) -> tuple[dict, ...]:
    """`nome` é uma chave de MANUAIS."""
    return tuple(_ler(caminho) for caminho in sorted((PASTA / nome).glob("*.txt")))


def proprios(con, com_os_do_admin: bool) -> list[dict]:
    """Artigos escritos na tela que a pessoa pode ver."""
    filtro = "" if com_os_do_admin else "WHERE publico = 'todos'"
    linhas = con.execute(
        f"SELECT id, titulo, publico, texto, atualizado_em FROM artigos_ajuda {filtro} "
        "ORDER BY lower(titulo), id"
    ).fetchall()
    return [_proprio(linha) for linha in linhas]


def _proprio(linha) -> dict:
    return {**dict(linha), "endereco": f"/ajuda/artigos/{linha['id']}", "tela": None, "resumo": ""}


def proprio(con, artigo_id: int, com_os_do_admin: bool) -> dict | None:
    linha = con.execute(
        "SELECT id, titulo, publico, texto, atualizado_em FROM artigos_ajuda WHERE id = ?", (artigo_id,)
    ).fetchone()
    if linha is None or (linha["publico"] != "todos" and not com_os_do_admin):
        return None
    return _proprio(linha)


def _simples(texto: str) -> str:
    """Sem acentos e em minúsculas, para buscar "analise" e achar "Análise"."""
    decomposto = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in decomposto if not unicodedata.combining(c)).casefold()


def buscar(artigos, busca: str) -> list[dict]:
    """Os artigos com todas as palavras. Quem as tem no título vem primeiro."""
    palavras = _simples(busca).split()
    achados = []
    for artigo in artigos:
        titulo = _simples(artigo["titulo"])
        tudo = titulo + " " + _simples(artigo["resumo"]) + " " + _simples(artigo["texto"])
        if palavras and all(palavra in tudo for palavra in palavras):
            trecho = next(
                (b for tipo, b in blocos(artigo["texto"])
                 if tipo == "paragrafo" and any(p in _simples(b) for p in palavras)),
                artigo["resumo"],
            )
            achados.append((-sum(p in titulo for p in palavras), len(achados),
                            {**artigo, "trecho": trecho if len(trecho) <= 180 else trecho[:179] + "…"}))
    return [artigo for _, _, artigo in sorted(achados, key=lambda item: item[:2])]


def limpar(texto: str) -> str:
    return texto.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "").strip()


def total(con) -> int:
    return con.execute("SELECT COUNT(*) FROM artigos_ajuda").fetchone()[0]


def criar(con, titulo: str, publico: str, texto: str) -> int:
    return con.execute(
        "INSERT INTO artigos_ajuda (titulo, publico, texto) VALUES (?, ?, ?) RETURNING id",
        (titulo, publico, texto),
    ).fetchone()[0]


def salvar(con, artigo_id: int, titulo: str, publico: str, texto: str) -> None:
    con.execute(
        """UPDATE artigos_ajuda SET titulo = ?, publico = ?, texto = ?, atualizado_em = CURRENT_TIMESTAMP
           WHERE id = ?""",
        (titulo, publico, texto, artigo_id),
    )


def apagar(con, artigo_id: int) -> None:
    con.execute("DELETE FROM artigos_ajuda WHERE id = ?", (artigo_id,))
