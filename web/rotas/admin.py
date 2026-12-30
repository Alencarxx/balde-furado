"""Área administrativa: empresas, usuários, chaves de API e auditoria.

O administrador vê quantas análises cada empresa tem, nunca o conteúdo delas.
"""
import logging
import re
import sqlite3

import psycopg
from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import RedirectResponse

from web import correio, sms
from web.banco import auditar, banco
from web.paginas import pagina
from web.recuperacao import contar_codigos
from web.rotas.acesso import enviar_link
from web.seguranca import (TEMAS, contar_sessoes, criar_chave_api, criar_recuperacao, dentro_do_limite,
                           encerrar_sessoes, exigir_admin, gerar_hash_senha, gerar_senha_provisoria,
                           salvar_tema, trocar_email, verificar_csrf)

MAX_NOME = 120
SEM_CONFIRMACAO = "Marque a caixa “Confirmo” para continuar."
EMAIL_INVALIDO = "O e-mail precisa ter @ e não pode ter espaços, como em nome@empresa.com.br."
LINK_ENVIADO = "Enviamos ao e-mail do usuário um link para criar uma senha nova. Ele vale por 30 minutos."
MAX_ENVIOS = 3  # por usuário, ou por teste, a cada 15 minutos
MUITOS_ENVIOS = "Muitos envios em pouco tempo. Aguarde 15 minutos e tente de novo."
MENSAGEM_DO_ADMINISTRADOR = """Olá!

O administrador do Estanque enviou este link para você criar uma senha nova:

{link}

O link vale por 30 minutos e só funciona uma vez.
Se você não esperava este e-mail, ignore-o: a sua senha continua a mesma.
"""
TESTE_ASSUNTO = "Teste de e-mail do Estanque"
TESTE_TEXTO = """Se você está lendo isto, o envio de e-mail está funcionando.

Os links de senha nova vão apontar para {url}
Confira se esse é o endereço do seu site.
"""
AVISOS_EMPRESA = {"nome": "Nome da empresa atualizado.", "link": LINK_ENVIADO}
AVISOS_USUARIO = {
    "dados": "Dados salvos.",
    "email": "Dados salvos. Como o e-mail mudou, as sessões e os links de senha do usuário foram cancelados.",
    "sessoes": "Sessões encerradas e links de senha cancelados.",
    "link": LINK_ENVIADO,
}

_log = logging.getLogger(__name__)

rotas = APIRouter(prefix="/admin", include_in_schema=False, dependencies=[Depends(exigir_admin)])
CSRF = [Depends(verificar_csrf)]


def email_valido(email: str) -> bool:
    return len(email) <= 254 and re.fullmatch(r"[^@\s]+@[^@\s]+", email) is not None


def _buscar(con, sql: str, *parametros):
    """A linha pedida, ou 404."""
    linha = None
    if all(1 <= numero < 2**63 for numero in parametros):
        linha = con.execute(sql, parametros).fetchone()
    if linha is None:
        raise HTTPException(404, "Registro não encontrado.")
    return linha


def _empresa(con, empresa_id: int):
    return _buscar(con, "SELECT * FROM empresas WHERE id = ?", empresa_id)


def _usuario_cliente(con, empresa_id: int, usuario_id: int):
    """Só usuários da própria empresa: contas admin não têm empresa e ficam de fora."""
    return _buscar(
        con, """SELECT u.id, u.nome, u.email, u.ativo, u.trocar_senha, u.criado_em,
                       COALESCE(p.tema, 'sistema') AS tema
                FROM usuarios u LEFT JOIN preferencias p ON p.usuario_id = u.id
                WHERE u.id = ? AND u.empresa_id = ? AND u.papel = 'cliente'""",
        usuario_id, empresa_id)


def _pagina_empresas(request, con, admin, status=200, erro=None):
    empresas = con.execute(
        """SELECT e.id, e.nome, e.ativa, e.criada_em,
                  (SELECT COUNT(*) FROM usuarios u WHERE u.empresa_id = e.id) AS usuarios,
                  (SELECT COUNT(*) FROM analises a WHERE a.empresa_id = e.id) AS analises
           FROM empresas e ORDER BY lower(e.nome)"""
    ).fetchall()
    return pagina(request, "admin/empresas.html", usuario=admin, status=status,
                  empresas=empresas, erro=erro)


def _pagina_empresa(request, con, admin, empresa_id: int, status=200, erro=None, segredo=None, ok=""):
    empresa = _empresa(con, empresa_id)
    usuarios = con.execute(
        """SELECT id, nome, email, ativo, trocar_senha, criado_em FROM usuarios
           WHERE empresa_id = ? AND papel = 'cliente' ORDER BY lower(nome)""",
        (empresa_id,),
    ).fetchall()
    chaves = con.execute(
        """SELECT id, nome, prefixo, criada_em, ultimo_uso, revogada_em FROM chaves_api
           WHERE empresa_id = ? ORDER BY id DESC""",
        (empresa_id,),
    ).fetchall()
    return pagina(request, "admin/empresa.html", usuario=admin, status=status, empresa=empresa,
                  usuarios=usuarios, chaves=chaves, erro=erro, segredo=segredo,
                  aviso=AVISOS_EMPRESA.get(ok), email_ligado=correio.configuracao() is not None)


def _pagina_usuario(request, con, admin, empresa_id: int, usuario_id: int, status=200, erro=None,
                    segredo=None, ok=""):
    empresa = _empresa(con, empresa_id)
    alvo = _usuario_cliente(con, empresa_id, usuario_id)
    return pagina(request, "admin/usuario.html", usuario=admin, status=status, empresa=empresa,
                  alvo=alvo, temas=TEMAS, sessoes=contar_sessoes(con, usuario_id), erro=erro,
                  segredo=segredo, aviso=AVISOS_USUARIO.get(ok),
                  email_ligado=correio.configuracao() is not None)


def _voltar(empresa_id: int, ok: str = ""):
    return RedirectResponse(f"/admin/empresas/{empresa_id}" + (f"?ok={ok}" if ok else ""), 303)


def _voltar_ao_usuario(empresa_id: int, usuario_id: int, ok: str = ""):
    return RedirectResponse(f"/admin/empresas/{empresa_id}/usuarios/{usuario_id}"
                            + (f"?ok={ok}" if ok else ""), 303)


@rotas.get("")
def empresas(request: Request, admin=Depends(exigir_admin), con=Depends(banco)):
    return _pagina_empresas(request, con, admin)


@rotas.post("/empresas", dependencies=CSRF)
def criar_empresa(request: Request, nome: str = Form(""), admin=Depends(exigir_admin),
                  con=Depends(banco)):
    nome = nome.strip()
    if not nome or len(nome) > MAX_NOME:
        return _pagina_empresas(request, con, admin, 400,
                                f"Informe o nome da empresa, com até {MAX_NOME} caracteres.")
    empresa = con.execute(
        "INSERT INTO empresas (nome) VALUES (?) ON CONFLICT (nome) DO NOTHING RETURNING id", (nome,)
    ).fetchone()
    if empresa is None:
        return _pagina_empresas(request, con, admin, 409, "Já existe uma empresa com esse nome.")
    empresa_id = empresa["id"]
    auditar(con, "empresa criada", admin["id"], empresa_id, nome)
    return _voltar(empresa_id)


@rotas.get("/empresas/{empresa_id}")
def empresa(request: Request, empresa_id: int, ok: str = "", admin=Depends(exigir_admin),
            con=Depends(banco)):
    return _pagina_empresa(request, con, admin, empresa_id, ok=ok)


@rotas.post("/empresas/{empresa_id}/nome", dependencies=CSRF)
def renomear_empresa(request: Request, empresa_id: int, nome: str = Form(""),
                     admin=Depends(exigir_admin), con=Depends(banco)):
    antes = _empresa(con, empresa_id)["nome"]
    nome = nome.strip()
    if not nome or len(nome) > MAX_NOME:
        return _pagina_empresa(request, con, admin, empresa_id, 400,
                               f"Informe o nome da empresa, com até {MAX_NOME} caracteres.")
    if nome != antes:
        try:
            con.execute("UPDATE empresas SET nome = ? WHERE id = ?", (nome, empresa_id))
        except (sqlite3.IntegrityError, psycopg.IntegrityError):
            return _pagina_empresa(request, con, admin, empresa_id, 409,
                                   "Já existe uma empresa com esse nome.")
        auditar(con, "empresa renomeada", admin["id"], empresa_id, f"{antes} -> {nome}")
    return _voltar(empresa_id, "nome")


@rotas.post("/empresas/{empresa_id}/situacao", dependencies=CSRF)
def situacao_empresa(request: Request, empresa_id: int, ativa: str = Form(""),
                     confirmo: str = Form(""), admin=Depends(exigir_admin), con=Depends(banco)):
    _empresa(con, empresa_id)
    if ativa not in ("0", "1"):
        raise HTTPException(400, "Situação inválida.")
    if ativa == "0" and confirmo != "sim":
        return _pagina_empresa(request, con, admin, empresa_id, 400, SEM_CONFIRMACAO)
    con.execute("UPDATE empresas SET ativa = ? WHERE id = ?", (int(ativa), empresa_id))
    if ativa == "0":  # sem isto, as sessões antigas voltariam a valer na reativação
        for linha in con.execute("SELECT id FROM usuarios WHERE empresa_id = ?", (empresa_id,)).fetchall():
            encerrar_sessoes(con, linha["id"])
    auditar(con, "empresa ativada" if ativa == "1" else "empresa desativada", admin["id"], empresa_id)
    return _voltar(empresa_id)


@rotas.post("/empresas/{empresa_id}/usuarios", dependencies=CSRF)
def criar_usuario(request: Request, empresa_id: int, nome: str = Form(""), email: str = Form(""),
                  admin=Depends(exigir_admin), con=Depends(banco)):
    _empresa(con, empresa_id)
    nome, email = nome.strip(), email.strip().lower()
    erro = None
    if not nome:
        erro = "Informe o nome do usuário."
    elif len(nome) > MAX_NOME:
        erro = f"O nome do usuário deve ter até {MAX_NOME} caracteres."
    elif not email_valido(email):
        erro = EMAIL_INVALIDO
    if erro:
        return _pagina_empresa(request, con, admin, empresa_id, 400, erro)
    senha = gerar_senha_provisoria()
    usuario = con.execute(
        """INSERT INTO usuarios (empresa_id, nome, email, senha_hash, papel, trocar_senha)
           VALUES (?, ?, ?, ?, 'cliente', 1) ON CONFLICT (email) DO NOTHING RETURNING id""",
        (empresa_id, nome, email, gerar_hash_senha(senha)),
    ).fetchone()
    if usuario is None:
        return _pagina_empresa(request, con, admin, empresa_id, 409,
                               "Já existe um usuário com esse e-mail, talvez em outra empresa. "
                               "Use outro e-mail.")
    usuario_id = usuario["id"]
    auditar(con, "usuário criado", admin["id"], empresa_id, f"usuário {usuario_id} ({email})")
    return _pagina_empresa(request, con, admin, empresa_id,
                           segredo={"titulo": f"Senha provisória de {email}", "valor": senha})


@rotas.get("/empresas/{empresa_id}/usuarios/{usuario_id}")
def usuario_da_empresa(request: Request, empresa_id: int, usuario_id: int, ok: str = "",
                       admin=Depends(exigir_admin), con=Depends(banco)):
    return _pagina_usuario(request, con, admin, empresa_id, usuario_id, ok=ok)


@rotas.post("/empresas/{empresa_id}/usuarios/{usuario_id}/dados", dependencies=CSRF)
def atualizar_usuario(request: Request, empresa_id: int, usuario_id: int, nome: str = Form(""),
                      email: str = Form(""), tema: str = Form(""), admin=Depends(exigir_admin),
                      con=Depends(banco)):
    alvo = _usuario_cliente(con, empresa_id, usuario_id)
    nome, email = nome.strip(), email.strip().lower()

    def recusar(mensagem, status=400):
        return _pagina_usuario(request, con, admin, empresa_id, usuario_id, status, mensagem)

    if not nome or len(nome) > MAX_NOME:
        return recusar(f"Informe o nome do usuário, com até {MAX_NOME} caracteres.")
    if tema not in TEMAS:
        return recusar("Escolha uma aparência da lista.")
    mudou_email = email != alvo["email"]
    # O e-mail vai primeiro: se já for de outra conta, nada muda.
    if mudou_email:
        if not email_valido(email):
            return recusar(EMAIL_INVALIDO)
        if not trocar_email(con, usuario_id, email):
            return recusar("Já existe um usuário com esse e-mail, talvez em outra empresa.", 409)
        encerrar_sessoes(con, usuario_id)
        auditar(con, "e-mail do usuário alterado", admin["id"], empresa_id,
                f"usuário {usuario_id}: {alvo['email']} -> {email}")
    if nome != alvo["nome"]:
        con.execute("UPDATE usuarios SET nome = ? WHERE id = ?", (nome, usuario_id))
        auditar(con, "nome do usuário alterado", admin["id"], empresa_id,
                f"usuário {usuario_id}: {alvo['nome']} -> {nome}")
    if tema != alvo["tema"]:
        salvar_tema(con, usuario_id, tema)
        auditar(con, "tema do usuário alterado", admin["id"], empresa_id,
                f"usuário {usuario_id}: {alvo['tema']} -> {tema}")
    return _voltar_ao_usuario(empresa_id, usuario_id, "email" if mudou_email else "dados")


@rotas.post("/empresas/{empresa_id}/usuarios/{usuario_id}/sessoes", dependencies=CSRF)
def encerrar_sessoes_do_usuario(empresa_id: int, usuario_id: int, admin=Depends(exigir_admin),
                                con=Depends(banco)):
    alvo = _usuario_cliente(con, empresa_id, usuario_id)
    encerrar_sessoes(con, usuario_id)
    auditar(con, "sessões do usuário encerradas", admin["id"], empresa_id,
            f"usuário {usuario_id} ({alvo['email']})")
    return _voltar_ao_usuario(empresa_id, usuario_id, "sessoes")


@rotas.post("/empresas/{empresa_id}/usuarios/{usuario_id}/senha", dependencies=CSRF)
def redefinir_senha(request: Request, empresa_id: int, usuario_id: int, confirmo: str = Form(""),
                    admin=Depends(exigir_admin), con=Depends(banco)):
    alvo = _usuario_cliente(con, empresa_id, usuario_id)
    if confirmo != "sim":
        return _pagina_usuario(request, con, admin, empresa_id, usuario_id, 400, SEM_CONFIRMACAO)
    senha = gerar_senha_provisoria()
    con.execute("UPDATE usuarios SET senha_hash = ?, trocar_senha = 1 WHERE id = ?",
                (gerar_hash_senha(senha), usuario_id))
    encerrar_sessoes(con, usuario_id)
    auditar(con, "senha redefinida", admin["id"], empresa_id, f"usuário {usuario_id} ({alvo['email']})")
    return _pagina_usuario(request, con, admin, empresa_id, usuario_id,
                           segredo={"titulo": f"Senha provisória de {alvo['email']}", "valor": senha})


def _mandar_email(con, admin, para: str, assunto_do_erro: str, enviar) -> str | None:
    """Executa `enviar()`. Devolve o que dizer ao administrador, ou None se o e-mail saiu."""
    try:
        enviar()
    except Exception as erro:
        motivo = correio.motivo(erro)
        _log.error("Falha ao enviar %s: %s", assunto_do_erro, motivo)
        auditar(con, f"falha no {assunto_do_erro}", admin["id"], detalhe=f"para {para}: {motivo}")
        return correio.explicar(erro)
    return None


# `def`: o envio bloqueia e roda no pool de threads.
@rotas.post("/empresas/{empresa_id}/usuarios/{usuario_id}/link", dependencies=CSRF)
def enviar_link_de_senha(request: Request, empresa_id: int, usuario_id: int, de: str = Form(""),
                         admin=Depends(exigir_admin), con=Depends(banco)):
    alvo = _usuario_cliente(con, empresa_id, usuario_id)

    def recusar(mensagem, status=400):
        if de == "empresa":
            return _pagina_empresa(request, con, admin, empresa_id, status, mensagem)
        return _pagina_usuario(request, con, admin, empresa_id, usuario_id, status, mensagem)

    dados = correio.configuracao()
    if dados is None:
        return recusar("O envio de e-mail não está configurado. Veja E-mail e SMS, no menu.")
    if not dentro_do_limite(con, (f"link:{usuario_id}", MAX_ENVIOS)):
        return recusar(MUITOS_ENVIOS, 429)
    criado = criar_recuperacao(con, alvo["email"])
    if criado is None:
        return recusar("Ative o usuário e a empresa antes de enviar o link.")
    erro = _mandar_email(con, admin, alvo["email"], "envio do link de senha",
                         lambda: enviar_link(dados, alvo["email"], criado[1], MENSAGEM_DO_ADMINISTRADOR))
    if erro:
        return recusar(erro, 502)
    auditar(con, "link de nova senha enviado", admin["id"], empresa_id,
            f"usuário {usuario_id} ({alvo['email']})")
    if de == "empresa":
        return _voltar(empresa_id, "link")
    return _voltar_ao_usuario(empresa_id, usuario_id, "link")


def _pagina_email(request, con, admin, status=200, erro=None, ok=""):
    faltam = correio.faltando()
    aviso = f"E-mail de teste enviado para {admin['email']}. Olhe também a caixa de spam."
    return pagina(request, "admin/email.html", usuario=admin, status=status, erro=erro,
                  aviso=aviso if ok == "teste" else None, faltam=faltam,
                  faltam_sms=sms.faltando(), codigos=contar_codigos(con, admin["id"]))


@rotas.get("/email")
def email_e_sms(request: Request, ok: str = "", admin=Depends(exigir_admin), con=Depends(banco)):
    return _pagina_email(request, con, admin, ok=ok)


@rotas.post("/email/teste", dependencies=CSRF)
def testar_email(request: Request, admin=Depends(exigir_admin), con=Depends(banco)):
    dados = correio.configuracao()
    if dados is None:
        return _pagina_email(request, con, admin, 400, "Ainda falta configurar o envio de e-mail.")
    if not dentro_do_limite(con, (f"teste-email:{admin['id']}", MAX_ENVIOS)):
        return _pagina_email(request, con, admin, 429, MUITOS_ENVIOS)
    erro = _mandar_email(con, admin, admin["email"], "e-mail de teste", lambda: correio.enviar(
        dados, admin["email"], TESTE_ASSUNTO, TESTE_TEXTO.format(url=dados["url"])))
    if erro:
        return _pagina_email(request, con, admin, 502, erro)
    auditar(con, "e-mail de teste enviado", admin["id"])
    return RedirectResponse("/admin/email?ok=teste", 303)


@rotas.post("/empresas/{empresa_id}/usuarios/{usuario_id}/situacao", dependencies=CSRF)
def situacao_usuario(request: Request, empresa_id: int, usuario_id: int, ativo: str = Form(""),
                     confirmo: str = Form(""), admin=Depends(exigir_admin), con=Depends(banco)):
    alvo = _usuario_cliente(con, empresa_id, usuario_id)
    if ativo not in ("0", "1"):
        raise HTTPException(400, "Situação inválida.")
    if ativo == "0" and confirmo != "sim":
        return _pagina_usuario(request, con, admin, empresa_id, usuario_id, 400, SEM_CONFIRMACAO)
    con.execute("UPDATE usuarios SET ativo = ? WHERE id = ?", (int(ativo), usuario_id))
    if ativo == "0":
        encerrar_sessoes(con, usuario_id)
    auditar(con, "usuário ativado" if ativo == "1" else "usuário desativado", admin["id"], empresa_id,
            f"usuário {usuario_id} ({alvo['email']})")
    return _voltar_ao_usuario(empresa_id, usuario_id)


@rotas.post("/empresas/{empresa_id}/chaves", dependencies=CSRF)
def criar_chave(request: Request, empresa_id: int, nome: str = Form(""),
                admin=Depends(exigir_admin), con=Depends(banco)):
    _empresa(con, empresa_id)
    nome = nome.strip()
    if not nome or len(nome) > MAX_NOME:
        return _pagina_empresa(request, con, admin, empresa_id, 400,
                               f"Informe o nome da chave, com até {MAX_NOME} caracteres.")
    chave = criar_chave_api(con, empresa_id, nome)
    auditar(con, "chave de API criada", admin["id"], empresa_id, nome)
    return _pagina_empresa(request, con, admin, empresa_id,
                           segredo={"titulo": f"Chave de API “{nome}”", "valor": chave})


@rotas.post("/empresas/{empresa_id}/chaves/{chave_id}/revogar", dependencies=CSRF)
def revogar_chave(request: Request, empresa_id: int, chave_id: int, confirmo: str = Form(""),
                  admin=Depends(exigir_admin), con=Depends(banco)):
    chave = _buscar(con, "SELECT nome FROM chaves_api WHERE id = ? AND empresa_id = ?",
                    chave_id, empresa_id)
    if confirmo != "sim":
        return _pagina_empresa(request, con, admin, empresa_id, 400, SEM_CONFIRMACAO)
    revogou = con.execute(
        "UPDATE chaves_api SET revogada_em = CURRENT_TIMESTAMP WHERE id = ? AND revogada_em IS NULL",
        (chave_id,),
    ).rowcount
    if revogou:
        auditar(con, "chave de API revogada", admin["id"], empresa_id,
                f"chave {chave_id} ({chave['nome']})")
    return _voltar(empresa_id)


@rotas.get("/auditoria")
def auditoria(request: Request, admin=Depends(exigir_admin), con=Depends(banco)):
    registros = con.execute(
        """SELECT a.quando, a.acao, a.detalhe, u.email AS autor, e.nome AS empresa
           FROM auditoria a LEFT JOIN usuarios u ON u.id = a.usuario_id
           LEFT JOIN empresas e ON e.id = a.empresa_id
           ORDER BY a.id DESC LIMIT 200"""
    ).fetchall()
    return pagina(request, "admin/auditoria.html", usuario=admin, registros=registros)
