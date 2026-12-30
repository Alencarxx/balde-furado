"""Mostrar a senha, e-mail e SMS no admin, códigos de recuperação, SMS e terminal.

Nenhum teste envia e-mail ou SMS de verdade.
"""
import base64
import hashlib
import io
import json
import logging
import re
import smtplib
import threading
import time
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from urllib.parse import parse_qs

import pytest
from fastapi.testclient import TestClient

from tests.conftest import SENHA
from web import correio, criar_admin, recuperacao, sms
from web.banco import conectar
from web.paginas import PASTA
from web.rotas import acesso
from web.seguranca import COOKIE, criar_recuperacao, usuario_da_recuperacao

NOVA = "outra-senha-bem-longa"
ADM = "adm@a.com"
CELULAR = "+5511912345678"
SITE = "https://estanque.exemplo.com.br"
SENHA_SMTP = "senha-de-app-secreta"
TOKEN = "token-secreto-da-twilio"
EMAIL = {"SMTP_HOST": "smtp.exemplo.com", "SMTP_USUARIO": "conta@exemplo.com", "SMTP_SENHA": SENHA_SMTP,
         "SMTP_REMETENTE": "Estanque <conta@exemplo.com>", "ESTANQUE_URL": SITE}
TWILIO = {"TWILIO_ACCOUNT_SID": "AC" + "a" * 32, "TWILIO_AUTH_TOKEN": TOKEN,
          "TWILIO_REMETENTE": "+15550001111"}


@pytest.fixture
def emails(monkeypatch):
    """E-mail configurado, com o envio trocado por uma lista. `falha` faz o envio levantar."""
    class Caixa(list):
        falha = None

    caixa = Caixa()

    def enviar(dados, para, assunto, texto):
        if caixa.falha:
            raise caixa.falha
        caixa.append((para, assunto, texto))

    for nome, valor in EMAIL.items():
        monkeypatch.setenv(nome, valor)
    monkeypatch.delenv("SMTP_PORT", raising=False)
    monkeypatch.setattr(correio, "enviar", enviar)
    monkeypatch.setattr(acesso, "TEMPO_RESPOSTA", 0)
    return caixa


@pytest.fixture
def torpedos(monkeypatch):
    """SMS configurado, com a chamada à Twilio trocada por um dublê."""
    class Rede(list):
        falha = None

        def codigo(self, numero=-1):
            return re.search(r"\b\d{6}\b", self[numero]["Body"]).group(0)

    rede = Rede()

    class Resposta:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    def urlopen(pedido, timeout=None):
        campos = {nome: valores[0] for nome, valores in parse_qs(pedido.data.decode()).items()}
        campos["_url"], campos["_prazo"] = pedido.full_url, timeout
        campos["_autorizacao"] = pedido.unredirected_hdrs["Authorization"]
        if rede.falha:
            raise rede.falha
        rede.append(campos)
        return Resposta()

    for nome, valor in TWILIO.items():
        monkeypatch.setenv(nome, valor)
    monkeypatch.setattr(sms.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(acesso, "TEMPO_RESPOSTA", 0)
    return rede


@pytest.fixture
def chefe(criar_usuario):
    return criar_usuario(ADM)


def _entrar(http, email=ADM, senha=SENHA):
    http.cookies.clear()
    return http.post("/entrar", data={"email": email, "senha": senha}).status_code


def _csrf(http):
    return re.search(r'name="csrf" value="([^"]+)"', http.get("/configuracoes").text).group(1)


def _post(http, url, **campos):
    return http.post(url, data={"csrf": _csrf(http), **campos})


def _quantos(con, tabela):
    return con.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0]


def _auditoria(con):
    return str([tuple(linha) for linha in con.execute("SELECT * FROM auditoria")])


def _empresa_de(con, usuario_id):
    return con.execute("SELECT empresa_id FROM usuarios WHERE id = ?", (usuario_id,)).fetchone()[0]


def _gerar(http):
    r = _post(http, "/configuracoes/codigos", senha_atual=SENHA)
    assert r.status_code == 200
    return re.findall(r"<li><code>([0-9A-Z-]+)</code></li>", r.text)


def _usar_codigo(http, codigo, email=ADM, nova=NOVA, confirmacao=None, **cabecalhos):
    return http.post("/recuperar/codigo", headers=cabecalhos, data={
        "email": email, "codigo": codigo, "nova_senha": nova,
        "confirmacao": nova if confirmacao is None else confirmacao})


def _usar_sms(http, codigo, email=ADM, nova=NOVA, **cabecalhos):
    return http.post("/recuperar/sms/senha", headers=cabecalhos, data={
        "email": email, "codigo": codigo, "nova_senha": nova, "confirmacao": nova})


def _com_celular(con, usuario_id, numero=CELULAR):
    recuperacao.salvar_telefone(con, usuario_id, numero)


def _como_visitante(numero):
    return {"x-forwarded-for": f"203.0.113.{numero}"}


# Mostrar a senha

def test_todo_campo_de_senha_tem_o_botao(cliente_http, chefe, criar_usuario, torpedos):
    """O script entra em toda página do sistema; o botão não vem pronto no HTML."""
    paginas = ["/entrar", "/redefinir-senha", "/recuperar/codigo"]
    for url in paginas:
        assert 'src="/static/senha.js"' in cliente_http.get(url).text, url
    assert _entrar(cliente_http) == 303
    for url in ["/trocar-senha", "/configuracoes"]:
        texto = cliente_http.get(url).text
        assert 'src="/static/senha.js"' in texto and "ver-senha" not in texto, url
    r = cliente_http.get("/static/senha.js")
    assert r.status_code == 200 and 'botao.type = "button"' in r.text and "aria-pressed" in r.text
    # Nenhum modelo com campo de senha fica de fora de base.html.
    for arquivo in (PASTA / "templates").rglob("*.html"):
        texto = arquivo.read_text(encoding="utf-8")
        if 'type="password"' in texto:
            assert texto.startswith('{% extends "base.html" %}'), arquivo.name


def test_csp_da_tela_de_redefinir_aceita_o_script_do_site(cliente_http):
    r = cliente_http.get("/redefinir-senha")
    politica = r.headers["content-security-policy"]
    [inline] = re.findall(r"<script>(.*?)</script>", r.text, re.S)
    resumo = base64.b64encode(hashlib.sha256(inline.encode()).digest()).decode()
    assert f"script-src 'sha256-{resumo}' 'self';" in politica + ";" and "unsafe" not in politica


# E-mail no administrador

def test_admin_ve_so_os_nomes_do_que_falta(cliente_http, chefe, monkeypatch):
    assert _entrar(cliente_http) == 303
    monkeypatch.setenv("SMTP_HOST", "servidor-que-nao-aparece")
    monkeypatch.setenv("SMTP_SENHA", SENHA_SMTP)
    monkeypatch.setenv("SMTP_PORT", "porta-errada")
    r = cliente_http.get("/admin/email")
    assert r.status_code == 200 and "Não configurado" in r.text
    for nome in ["SMTP_USUARIO", "SMTP_REMETENTE", "ESTANQUE_URL", "SMTP_PORT", *TWILIO]:
        assert f"<code>{nome}</code>" in r.text, nome
    assert "<li><code>SMTP_HOST</code></li>" not in r.text
    for valor in ["servidor-que-nao-aparece", SENHA_SMTP, "porta-errada"]:
        assert valor not in r.text
    assert 'action="/admin/email/teste"' not in r.text
    assert cliente_http.post("/admin/email/teste", data={"csrf": _csrf(cliente_http)}).status_code == 400


def test_email_de_teste_vai_para_o_proprio_admin_com_limite(cliente_http, con, chefe, emails):
    assert _entrar(cliente_http) == 303
    assert "Enviar e-mail de teste" in cliente_http.get("/admin/email").text
    for _ in range(3):
        r = _post(cliente_http, "/admin/email/teste", para="outra@pessoa.com")
        assert r.status_code == 303 and r.headers["location"] == "/admin/email?ok=teste"
    assert [para for para, _, _ in emails] == [ADM] * 3 and SITE in emails[0][2]
    r = _post(cliente_http, "/admin/email/teste")
    assert r.status_code == 429 and "Aguarde 15 minutos" in r.text and len(emails) == 3


@pytest.mark.parametrize("falha,esperado", [
    (smtplib.SMTPAuthenticationError(535, f"ruim {SENHA_SMTP}".encode()), "senha de app"),
    (smtplib.SMTPSenderRefused(550, b"x", "y"), "SMTP_REMETENTE"),
    (smtplib.SMTPServerDisconnected(SENHA_SMTP), "Não consegui falar"),
    (TimeoutError(SENHA_SMTP), "SMTP_HOST"),
    (ValueError(SENHA_SMTP), "O envio falhou"),
])
def test_erro_do_teste_e_compreensivel_e_sem_segredo(cliente_http, con, chefe, emails, caplog, falha,
                                                     esperado):
    assert _entrar(cliente_http) == 303
    emails.falha = falha
    caplog.set_level(logging.DEBUG)
    r = _post(cliente_http, "/admin/email/teste")
    assert r.status_code == 502 and esperado in r.text and type(falha).__name__ in r.text
    assert SENHA_SMTP not in r.text + caplog.text + _auditoria(con)
    assert "falha no e-mail de teste" in _auditoria(con)


@pytest.mark.parametrize("de", ["empresa", "usuario"])
def test_admin_envia_link_de_senha(cliente_http, con, criar_usuario, chefe, emails, de):
    ana = criar_usuario("ana@acme.com", "Acme", trocar_senha=1)
    empresa = _empresa_de(con, ana)
    assert _entrar(cliente_http) == 303
    base = f"/admin/empresas/{empresa}"
    for url in [base, f"{base}/usuarios/{ana}"]:
        assert "Enviar link de nova senha" in cliente_http.get(url).text
    antes = con.execute("SELECT senha_hash FROM usuarios WHERE id = ?", (ana,)).fetchone()[0]
    r = _post(cliente_http, f"{base}/usuarios/{ana}/link", de=de)
    assert r.status_code == 303
    destino = base if de == "empresa" else f"{base}/usuarios/{ana}"
    assert r.headers["location"] == f"{destino}?ok=link"
    assert "link para criar uma senha nova" in cliente_http.get(r.headers["location"]).text
    [(para, _, texto)] = emails
    token = re.search(re.escape(SITE) + r"/redefinir-senha#([\w-]+)", texto).group(1)
    assert para == "ana@acme.com" and "administrador" in texto
    assert usuario_da_recuperacao(con, token)["id"] == ana
    assert token not in r.text + _auditoria(con)
    assert con.execute("SELECT senha_hash FROM usuarios WHERE id = ?", (ana,)).fetchone()[0] == antes


def test_link_do_admin_respeita_situacao_isolamento_e_configuracao(cliente_http, con, criar_usuario, chefe,
                                                                   emails, monkeypatch):
    ana = criar_usuario("ana@acme.com", "Acme")
    bia = criar_usuario("bia@beta.com", "Beta")
    acme = _empresa_de(con, ana)
    assert _entrar(cliente_http) == 303
    url = f"/admin/empresas/{acme}/usuarios/{ana}/link"
    # Usuário de outra empresa ou administrador: não existe.
    for outro in [bia, chefe]:
        assert _post(cliente_http, f"/admin/empresas/{acme}/usuarios/{outro}/link").status_code == 404
    con.execute("UPDATE usuarios SET ativo = 0 WHERE id = ?", (ana,))
    assert "Enviar link de nova senha" not in cliente_http.get(f"/admin/empresas/{acme}").text
    r = _post(cliente_http, url)
    assert r.status_code == 400 and "Ative o usuário" in r.text
    con.execute("UPDATE usuarios SET ativo = 1 WHERE id = ?", (ana,))
    monkeypatch.delenv("SMTP_HOST")
    assert "Enviar link de nova senha" not in cliente_http.get(f"/admin/empresas/{acme}").text
    assert _post(cliente_http, url).status_code == 400
    assert not emails and _quantos(con, "recuperacoes") == 0
    # Cliente não envia link para ninguém.
    assert _entrar(cliente_http, "bia@beta.com") == 303
    assert _post(cliente_http, url).status_code == 403


def test_esqueci_sem_email_diz_o_que_fazer(cliente_http):
    texto = cliente_http.get("/esqueci-senha").text
    for trecho in ["Se você é cliente", "Peça uma senha nova ao administrador", "Se você é o administrador",
                   'href="/recuperar/codigo"', "terminal"]:
        assert trecho in texto, trecho
    assert "SMS" not in texto


# Códigos de recuperação

def test_gerar_exige_a_senha_e_mostra_uma_vez(cliente_http, con, conteudo_banco, chefe, caplog):
    caplog.set_level(logging.DEBUG)
    assert _entrar(cliente_http) == 303
    assert "ainda não tem códigos" in cliente_http.get("/configuracoes").text
    r = _post(cliente_http, "/configuracoes/codigos", senha_atual="errada")
    assert r.status_code == 400 and _quantos(con, "codigos_recuperacao") == 0
    codigos = _gerar(cliente_http)
    assert len(codigos) == len(set(codigos)) == 10
    assert all(re.fullmatch(r"([2-9A-HJKMNPQRSTVWXYZ]{4}-){3}[2-9A-HJKMNPQRSTVWXYZ]{4}", c) for c in codigos)
    tela = cliente_http.get("/configuracoes").text
    for codigo in codigos:
        for texto in [codigo, codigo.replace("-", "")]:
            assert texto not in tela + conteudo_banco() + caplog.text
    assert "10 códigos sem uso" in tela and "códigos de recuperação gerados" in _auditoria(con)


def test_codigo_troca_a_senha_uma_unica_vez(cliente_http, con, chefe):
    assert _entrar(cliente_http) == 303
    primeiro, segundo = _gerar(cliente_http)[:2]
    antiga = cliente_http.cookies[COOKIE]
    _, link = criar_recuperacao(con, ADM)
    for _ in range(5):
        _entrar(TestClient(cliente_http.app, follow_redirects=False), ADM, "errada")
    cliente_http.cookies.clear()

    # Senha recusada não gasta o código.
    assert _usar_codigo(cliente_http, primeiro, nova="curta").status_code == 400
    assert _usar_codigo(cliente_http, primeiro, confirmacao=NOVA + "x").status_code == 400
    # Digitado em minúsculas e sem traços também vale.
    r = _usar_codigo(cliente_http, primeiro.replace("-", " ").lower(), email="  ADM@A.com ")
    assert r.status_code == 303 and r.headers["location"] == "/entrar?redefinida=1"
    assert "set-cookie" not in r.headers
    assert _quantos(con, "sessoes") == 0 and usuario_da_recuperacao(con, link) is None
    cliente_http.cookies.set(COOKIE, antiga)
    assert cliente_http.get("/configuracoes").headers["location"] == "/entrar"
    assert _usar_codigo(cliente_http, primeiro, nova="mais-uma-senha-longa").status_code == 400
    assert _entrar(cliente_http, senha=NOVA) == 303
    assert _usar_codigo(cliente_http, segundo, nova="mais-uma-senha-longa").status_code == 303
    assert "senha redefinida por código de recuperação" in _auditoria(con)


def test_gerar_de_novo_invalida_os_anteriores(cliente_http, chefe):
    assert _entrar(cliente_http) == 303
    antigos = _gerar(cliente_http)
    novos = _gerar(cliente_http)
    cliente_http.cookies.clear()
    assert _usar_codigo(cliente_http, antigos[0]).status_code == 400
    assert _usar_codigo(cliente_http, novos[0]).status_code == 303


def test_codigos_so_para_admin_ativo_e_resposta_igual(cliente_http, con, criar_usuario, chefe):
    ana = criar_usuario("ana@acme.com", "Acme")
    outro = criar_usuario("outro@a.com")
    codigo_da_ana = recuperacao.gerar_codigos(con, ana)[0]  # nunca acontece pela tela
    codigos = recuperacao.gerar_codigos(con, chefe)
    assert _entrar(cliente_http, "ana@acme.com") == 303
    assert "Códigos de recuperação" not in cliente_http.get("/configuracoes").text
    assert _post(cliente_http, "/configuracoes/codigos", senha_atual=SENHA).status_code == 403
    cliente_http.cookies.clear()
    con.execute("UPDATE usuarios SET ativo = 0 WHERE id = ?", (chefe,))
    respostas = [_usar_codigo(cliente_http, codigo, email=email) for codigo, email in [
        (codigo_da_ana, "ana@acme.com"), (codigos[0], ADM), (codigos[1], "ninguem@a.com"),
        (codigos[2], "outro@a.com"), ("ERRADO", "ninguem@a.com")]]
    assert {r.status_code for r in respostas} == {400}
    assert len({r.text.replace(e, "") for r, e in zip(
        respostas, ["ana@acme.com", ADM, "ninguem@a.com", "outro@a.com", "ninguem@a.com"])}) == 1
    assert _quantos(con, "codigos_recuperacao") == 20 and outro  # nenhum foi gasto


def test_limite_de_tentativas_de_codigo(cliente_http, con, chefe, monkeypatch):
    monkeypatch.setattr(acesso, "NA_VERCEL", True)
    codigo = recuperacao.gerar_codigos(con, chefe)[0]
    for numero in range(10):  # por e-mail, de vários lugares
        _usar_codigo(cliente_http, "ERRADO", **_como_visitante(numero))
    assert _usar_codigo(cliente_http, codigo, **_como_visitante(50)).status_code == 400
    con.execute("DELETE FROM falhas_login")
    for numero in range(15):  # por IP, com vários e-mails
        _usar_codigo(cliente_http, "ERRADO", email=f"x{numero}@a.com", **_como_visitante(1))
    assert _usar_codigo(cliente_http, codigo, **_como_visitante(1)).status_code == 400
    assert _usar_codigo(cliente_http, codigo, **_como_visitante(2)).status_code == 303


def test_codigo_com_pedidos_simultaneos(con, chefe):
    codigo = recuperacao.gerar_codigos(con, chefe)[0]
    juntos = threading.Barrier(4)

    def tentar(_):
        with closing(conectar()) as conexao:
            juntos.wait()
            return recuperacao.usar_codigo(conexao, chefe, codigo)

    with ThreadPoolExecutor(max_workers=4) as executor:
        assert sorted(executor.map(tentar, range(4))) == [False, False, False, True]


# SMS

@pytest.mark.parametrize("variavel", [None, *TWILIO])
def test_sem_twilio_nada_de_sms(cliente_http, con, chefe, torpedos, monkeypatch, variavel):
    _com_celular(con, chefe)
    for nome in ([variavel] if variavel else TWILIO):
        monkeypatch.delenv(nome)
    for url in ["/esqueci-senha", "/recuperar/codigo"]:
        r = cliente_http.get(url)
        assert r.status_code == 200 and "SMS" not in r.text and "/recuperar/sms" not in r.text
    assert cliente_http.get("/recuperar/sms").status_code == 404
    assert cliente_http.post("/recuperar/sms", data={"email": ADM}).status_code == 404
    assert _usar_sms(cliente_http, "123456").status_code == 404
    assert _entrar(cliente_http) == 303
    assert "Celular" not in cliente_http.get("/configuracoes").text
    for url in ["/configuracoes/celular", "/configuracoes/celular/confirmar"]:
        assert _post(cliente_http, url, numero=CELULAR, senha_atual=SENHA).status_code == 404
    assert not torpedos


@pytest.mark.parametrize("digitado,esperado", [
    ("11 91234-5678", CELULAR), ("(11) 91234.5678", CELULAR), (CELULAR, CELULAR),
    ("+1 (415) 555-0100", "+14155550100"),
    ("91234-5678", None), ("11 3123-4567", None), ("+55 11 1234", None), ("", None), ("abc", None),
    ("+0123456789", None), ("011 91234-5678", None), ("5511912345678", None),
])
def test_formato_do_numero(digitado, esperado):
    assert recuperacao.normalizar_numero(digitado) == esperado


def test_cadastrar_e_confirmar_celular(cliente_http, con, conteudo_banco, chefe, torpedos, caplog):
    caplog.set_level(logging.DEBUG)
    assert _entrar(cliente_http) == 303
    r = _post(cliente_http, "/configuracoes/celular", numero="11 91234-5678", senha_atual="errada")
    assert r.status_code == 400 and not torpedos
    assert _post(cliente_http, "/configuracoes/celular", numero="123", senha_atual=SENHA).status_code == 400

    r = _post(cliente_http, "/configuracoes/celular", numero="11 91234-5678", senha_atual=SENHA)
    assert r.status_code == 303 and _quantos(con, "telefones") == 0
    [pedido] = torpedos
    assert pedido["To"] == CELULAR and pedido["From"] == TWILIO["TWILIO_REMETENTE"]
    assert pedido["_url"] == f"https://api.twilio.com/2010-04-01/Accounts/{TWILIO['TWILIO_ACCOUNT_SID']}/Messages.json"
    assert pedido["_prazo"] == sms.PRAZO and pedido["ValidityPeriod"] == "600"
    usuario_e_senha = base64.b64decode(pedido["_autorizacao"].removeprefix("Basic ")).decode()
    assert usuario_e_senha == f"{TWILIO['TWILIO_ACCOUNT_SID']}:{TOKEN}"
    codigo = torpedos.codigo()
    guardado = con.execute("SELECT codigo_hash FROM codigos_sms").fetchone()[0]
    assert guardado != hashlib.sha256(codigo.encode()).hexdigest() and codigo != guardado
    tela = cliente_http.get("/configuracoes").text
    assert "+55 ••••• 5678" in tela and CELULAR not in tela

    errado = "000000" if codigo != "000000" else "111111"
    assert _post(cliente_http, "/configuracoes/celular/confirmar", codigo=errado).status_code == 400
    r = _post(cliente_http, "/configuracoes/celular/confirmar", codigo=codigo)
    assert r.status_code == 303 and recuperacao.telefone_de(con, chefe) == CELULAR
    assert _quantos(con, "codigos_sms") == 0
    for segredo in [codigo, CELULAR, "91234-5678", TOKEN]:
        assert segredo not in _auditoria(con) + caplog.text

    r = _post(cliente_http, "/configuracoes/celular/remover", senha_atual="errada")
    assert r.status_code == 400 and recuperacao.telefone_de(con, chefe)
    assert _post(cliente_http, "/configuracoes/celular/remover", senha_atual=SENHA).status_code == 303
    assert recuperacao.telefone_de(con, chefe) is None


def test_recuperacao_por_sms(cliente_http, con, conteudo_banco, chefe, torpedos, caplog):
    caplog.set_level(logging.DEBUG)
    _com_celular(con, chefe)
    assert _entrar(cliente_http) == 303
    antiga = cliente_http.cookies[COOKIE]
    _, link = criar_recuperacao(con, ADM)
    cliente_http.cookies.clear()
    assert "/recuperar/sms" in cliente_http.get("/esqueci-senha").text

    r = cliente_http.post("/recuperar/sms", data={"email": " ADM@a.com "})
    assert r.status_code == 200 and "Se houver uma conta" in r.text and CELULAR[-4:] not in r.text
    codigo = torpedos.codigo()
    assert torpedos[0]["To"] == CELULAR and codigo not in r.text
    expira = con.execute("SELECT expira_em FROM codigos_sms").fetchone()[0]
    assert 9 * 60 < expira - time.time() <= 10 * 60

    r = _usar_sms(cliente_http, codigo)
    assert r.status_code == 303 and r.headers["location"] == "/entrar?redefinida=1"
    assert _quantos(con, "sessoes") == 0 and usuario_da_recuperacao(con, link) is None
    cliente_http.cookies.set(COOKIE, antiga)
    assert cliente_http.get("/configuracoes").headers["location"] == "/entrar"
    assert _usar_sms(cliente_http, codigo, nova="mais-uma-senha-longa").status_code == 400  # uso único
    assert _entrar(cliente_http, senha=NOVA) == 303
    auditoria = _auditoria(con)
    assert "recuperação por SMS pedida" in auditoria and "senha redefinida por SMS" in auditoria
    for segredo in [codigo, CELULAR, TOKEN, NOVA]:
        assert segredo not in auditoria and segredo not in caplog.text


def test_resposta_identica_por_sms(cliente_http, con, criar_usuario, torpedos, monkeypatch):
    monkeypatch.setattr(acesso, "NA_VERCEL", True)
    com = criar_usuario("com@a.com")
    criar_usuario("sem@a.com")  # administrador sem celular
    ana = criar_usuario("ana@acme.com", "Acme")
    inativo = criar_usuario("inativo@a.com")
    for usuario in [com, ana, inativo]:
        _com_celular(con, usuario)
    con.execute("UPDATE usuarios SET ativo = 0 WHERE id = ?", (inativo,))
    emails = ["com@a.com", "sem@a.com", "ana@acme.com", "inativo@a.com", "ninguem@a.com"]
    respostas = [cliente_http.post("/recuperar/sms", data={"email": e}, headers=_como_visitante(n))
                 for n, e in enumerate(emails)]
    assert len({(r.status_code, r.text.replace(e, "")) for r, e in zip(respostas, emails)}) == 1
    assert len({tuple(sorted(r.headers)) for r in respostas}) == 1
    assert len(torpedos) == 1
    codigo = torpedos.codigo()
    falhas = [_usar_sms(cliente_http, "999999" if codigo != "999999" else "888888", email=e) for e in emails]
    assert len({(r.status_code, r.text.replace(e, "")) for r, e in zip(falhas, emails)}) == 1


def test_no_maximo_cinco_tentativas_e_validade(cliente_http, con, chefe, torpedos):
    _com_celular(con, chefe)
    cliente_http.post("/recuperar/sms", data={"email": ADM})
    codigo = torpedos.codigo()
    errado = "000000" if codigo != "000000" else "111111"
    for _ in range(5):
        assert _usar_sms(cliente_http, errado).status_code == 400
    assert _usar_sms(cliente_http, codigo).status_code == 400  # o certo já não vale
    cliente_http.post("/recuperar/sms", data={"email": ADM})
    con.execute("UPDATE codigos_sms SET expira_em = ?", (time.time() - 1,))
    assert _usar_sms(cliente_http, torpedos.codigo()).status_code == 400
    assert _entrar(cliente_http) == 303


def test_limites_de_sms(cliente_http, con, criar_usuario, chefe, torpedos, monkeypatch):
    monkeypatch.setattr(acesso, "NA_VERCEL", True)
    _com_celular(con, chefe)

    def pedir(email, visitante):
        return cliente_http.post("/recuperar/sms", data={"email": email}, headers=_como_visitante(visitante))

    respostas = [pedir(ADM, n) for n in range(6)]  # por conta
    assert len(torpedos) == 3 and len({r.text for r in respostas}) == 1
    for n in range(5):  # por IP
        pedir(f"ninguem{n}@a.com", 99)
    outro = criar_usuario("outro@a.com")
    _com_celular(con, outro, "+5521987654321")
    pedir("outro@a.com", 99)
    assert len(torpedos) == 3
    pedir("outro@a.com", 98)
    assert len(torpedos) == 4

    # Total do dia: já saíram 4; o teto conta só o que foi mesmo enviado.
    monkeypatch.setattr(recuperacao, "MAX_SMS_DIA", 5)
    pedir("outro@a.com", 97)
    r = pedir("outro@a.com", 96)
    assert len(torpedos) == 5 and r.status_code == 200
    con.execute("UPDATE envios_sms SET quando = quando - ?", (3601,))
    pedir(ADM, 1)  # a hora passou, o dia não
    assert len(torpedos) == 5 and "limite diário de SMS atingido" in _auditoria(con)
    con.execute("UPDATE envios_sms SET quando = quando - ?", (24 * 3600,))
    pedir(ADM, 1)
    assert len(torpedos) == 6


def test_limite_no_cadastro_do_celular(cliente_http, chefe, torpedos):
    assert _entrar(cliente_http) == 303
    estados = [_post(cliente_http, "/configuracoes/celular", numero=CELULAR, senha_atual=SENHA).status_code
               for _ in range(4)]
    assert estados == [303, 303, 303, 429] and len(torpedos) == 3


def _erro_http(status, codigo):
    corpo = json.dumps({"code": codigo, "message": f"número {CELULAR} recusado {TOKEN}"}).encode()
    return urllib.error.HTTPError("https://api.twilio.com", status, "erro", {}, io.BytesIO(corpo))


@pytest.mark.parametrize("falha,esperado", [
    ((401, 20003), "TWILIO_AUTH_TOKEN"),
    ((400, 21608), "conta paga"),
    ((400, 21408), "Geo Permissions"),
    (None, "Não consegui falar"),
])
def test_falha_da_twilio_nao_vaza_nem_quebra(cliente_http, con, chefe, torpedos, caplog, falha, esperado):
    def nova_falha():  # o corpo de um HTTPError só pode ser lido uma vez
        return _erro_http(*falha) if falha else urllib.error.URLError("sem rede")

    caplog.set_level(logging.DEBUG)
    ninguem = cliente_http.post("/recuperar/sms", data={"email": "ninguem@a.com"})
    _com_celular(con, chefe)
    torpedos.falha = nova_falha()
    r = cliente_http.post("/recuperar/sms", data={"email": ADM})
    assert (r.status_code, r.text.replace(ADM, "")) == (200, ninguem.text.replace("ninguem@a.com", ""))
    assert _quantos(con, "codigos_sms") == 0 and "falha no SMS de recuperação" in _auditoria(con)

    assert _entrar(cliente_http) == 303
    torpedos.falha = nova_falha()
    r = _post(cliente_http, "/configuracoes/celular", numero=CELULAR, senha_atual=SENHA)
    assert r.status_code == 502 and esperado in r.text and _quantos(con, "codigos_sms") == 0
    for segredo in [TOKEN, CELULAR]:
        assert segredo not in _auditoria(con) + caplog.text
    assert TOKEN not in r.text


def test_messaging_service_vai_no_campo_proprio(torpedos, monkeypatch):
    servico = "MG" + "0" * 32
    monkeypatch.setenv("TWILIO_REMETENTE", servico)
    sms.enviar(sms.configuracao(), CELULAR, "oi")
    assert torpedos[0]["MessagingServiceSid"] == servico and "From" not in torpedos[0]


def test_sid_invalido_desliga_o_sms(torpedos, monkeypatch):
    monkeypatch.setenv("TWILIO_ACCOUNT_SID", "AC123/../outro")
    assert sms.configuracao() is None and sms.faltando() == ["TWILIO_ACCOUNT_SID"]


# CSRF e origem

def test_csrf_nas_rotas_do_admin(cliente_http, con, chefe, torpedos):
    assert _entrar(cliente_http) == 303
    for url in ["/configuracoes/codigos", "/configuracoes/celular", "/configuracoes/celular/confirmar",
                "/configuracoes/celular/remover", "/admin/email/teste"]:
        for csrf in [{}, {"csrf": "errado"}]:
            dados = {"senha_atual": SENHA, "numero": CELULAR, **csrf}
            assert cliente_http.post(url, data=dados).status_code == 403, url
    assert not torpedos and _quantos(con, "codigos_recuperacao") == 0


@pytest.mark.parametrize("url", ["/recuperar/codigo", "/recuperar/sms", "/recuperar/sms/senha"])
def test_recusa_outro_site(cliente_http, con, chefe, torpedos, url):
    _com_celular(con, chefe)
    codigo = recuperacao.gerar_codigos(con, chefe)[0]
    dados = {"email": ADM, "codigo": codigo, "nova_senha": NOVA, "confirmacao": NOVA}
    for origem in ["https://malicioso.example", "null"]:
        assert cliente_http.post(url, data=dados, headers={"origin": origem}).status_code == 403
    assert not torpedos and _quantos(con, "codigos_recuperacao") == 10


def test_paginas_fora_do_openapi(cliente_http):
    caminhos = cliente_http.get("/api/openapi.json").json()["paths"]
    assert not [c for c in caminhos if c.startswith(("/recuperar", "/configuracoes", "/admin"))]


# Terminal

def _terminal(monkeypatch, respostas, senhas=()):
    respostas, senhas = iter(respostas), iter(senhas)
    monkeypatch.setattr("builtins.input", lambda _: next(respostas))
    monkeypatch.setattr(criar_admin, "getpass", lambda _: next(senhas))
    criar_admin.main()


def test_terminal_redefine_admin(cliente_http, con, chefe, monkeypatch, capsys):
    assert _entrar(cliente_http) == 303
    antiga = cliente_http.cookies[COOKIE]
    for _ in range(5):
        _entrar(TestClient(cliente_http.app, follow_redirects=False), ADM, "errada")
    con.execute("UPDATE usuarios SET trocar_senha = 1")
    with pytest.raises(SystemExit, match="Nada foi alterado"):
        _terminal(monkeypatch, ["Outro nome", ADM, ""])
    _terminal(monkeypatch, ["Outro nome", " ADM@a.com ", "s"], [NOVA, NOVA])
    assert "Senha alterada" in capsys.readouterr().out
    assert _quantos(con, "sessoes") == 0 and _quantos(con, "usuarios") == 1
    assert con.execute("SELECT nome, trocar_senha FROM usuarios").fetchone()[0] == "Teste"
    cliente_http.cookies.clear()
    cliente_http.cookies.set(COOKIE, antiga)
    assert cliente_http.get("/configuracoes").headers["location"] == "/entrar"
    assert _entrar(cliente_http, senha=NOVA) == 303
    assert "redefinida pelo terminal" in _auditoria(con) and NOVA not in _auditoria(con)


def test_terminal_nunca_altera_cliente(cliente_http, con, criar_usuario, monkeypatch):
    criar_usuario("ana@acme.com", "Acme")
    antes = tuple(con.execute("SELECT * FROM usuarios").fetchone())
    with pytest.raises(SystemExit, match="conta de cliente"):
        _terminal(monkeypatch, ["Ana", "ana@acme.com", "s"], [NOVA, NOVA])
    assert tuple(con.execute("SELECT * FROM usuarios").fetchone()) == antes
