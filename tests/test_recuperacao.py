""""Esqueci minha senha". Nenhum teste envia e-mail de verdade."""
import base64
import hashlib
import logging
import re
import smtplib
import socket
import ssl
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from tests.conftest import SENHA
from web import correio
from web.app import CABECALHOS
from web.banco import conectar
from web.rotas import acesso
from web.seguranca import (COOKIE, JANELA_FALHAS, criar_recuperacao, encerrar_sessoes, gerar_hash_senha,
                           redefinir_senha, usuario_da_recuperacao)

NOVA = "outra-senha-bem-longa"
SITE = "https://estanque.exemplo.com.br"
SENHA_SMTP = "senha-de-app-secreta"
VARIAVEIS = {"SMTP_HOST": "smtp.exemplo.com", "SMTP_USUARIO": "conta@exemplo.com",
             "SMTP_SENHA": SENHA_SMTP, "SMTP_REMETENTE": "Estanque <conta@exemplo.com>",
             "ESTANQUE_URL": SITE + "/"}


class Caixa:
    """Guarda o que o SMTP falso recebeu."""

    def __init__(self):
        self.chamadas, self.mensagens, self.falha, self.demora = [], [], None, 0

    def token(self, numero=-1):
        texto = self.mensagens[numero][0].get_content()
        return re.search(re.escape(SITE) + r"/redefinir-senha#([\w-]+)\s", texto).group(1)


@pytest.fixture
def caixa(monkeypatch):
    caixa = Caixa()

    class SMTPFalso:
        def __init__(self, host, porta, timeout=None, context=None):
            caixa.chamadas.append(("conectar", type(self).__name__, host, porta, timeout, context))

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def starttls(self, context=None):
            caixa.chamadas.append(("starttls", context))

        def login(self, usuario, senha):
            caixa.chamadas.append(("login", usuario, senha))
            if caixa.falha:
                raise caixa.falha

        def send_message(self, mensagem, to_addrs):
            time.sleep(caixa.demora)
            caixa.mensagens.append((mensagem, to_addrs))

    class SMTP_SSLFalso(SMTPFalso):
        pass

    for nome, valor in VARIAVEIS.items():
        monkeypatch.setenv(nome, valor)
    monkeypatch.delenv("SMTP_PORT", raising=False)
    monkeypatch.setattr(correio.smtplib, "SMTP", SMTPFalso)
    monkeypatch.setattr(correio.smtplib, "SMTP_SSL", SMTP_SSLFalso)
    monkeypatch.setattr(acesso, "TEMPO_RESPOSTA", 0)
    return caixa


def _pedir(http, email, **cabecalhos):
    return http.post("/esqueci-senha", data={"email": email}, headers=cabecalhos)


def _salvar(http, token, nova=NOVA, confirmacao=None, **cabecalhos):
    dados = {"token": token, "nova_senha": nova, "confirmacao": nova if confirmacao is None else confirmacao}
    return http.post("/redefinir-senha", data=dados, headers=cabecalhos)


def _entrar(http, email, senha):
    http.cookies.clear()
    return http.post("/entrar", data={"email": email, "senha": senha}).status_code


def _quantos(con, tabela):
    return con.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0]


def _auditoria(con):
    return str([tuple(linha) for linha in con.execute("SELECT * FROM auditoria")])


def _empresa_de(con, usuario_id):
    return con.execute("SELECT empresa_id FROM usuarios WHERE id = ?", (usuario_id,)).fetchone()[0]


def test_link_na_tela_de_entrar(cliente_http, caixa):
    assert 'href="/esqueci-senha"' in cliente_http.get("/entrar").text
    assert 'name="email"' in cliente_http.get("/esqueci-senha").text


@pytest.mark.parametrize("variavel,valor", [
    *((nome, None) for nome in VARIAVEIS),
    ("ESTANQUE_URL", "http://estanque.exemplo.com.br"),  # o link iria sem cifra
    ("ESTANQUE_URL", "estanque.exemplo.com.br"),
    ("ESTANQUE_URL", "https://[quebrado"),
    ("SMTP_PORT", "quinhentos"),
])
def test_sem_configuracao_explica_e_nao_quebra(cliente_http, con, criar_usuario, caixa, monkeypatch,
                                              variavel, valor):
    criar_usuario("a@a.com", "Acme")
    if valor is None:
        monkeypatch.delenv(variavel)
    else:
        monkeypatch.setenv(variavel, valor)
    assert 'href="/esqueci-senha"' in cliente_http.get("/entrar").text
    for r in [cliente_http.get("/esqueci-senha"), _pedir(cliente_http, "a@a.com")]:
        assert r.status_code == 200 and "Peça uma senha nova ao administrador" in r.text
        assert 'name="email"' not in r.text
    assert not caixa.chamadas and _quantos(con, "recuperacoes") == 0


def test_fluxo_completo(cliente_http, con, conteudo_banco, criar_usuario, caixa, caplog):
    caplog.set_level(logging.DEBUG)
    usuario = criar_usuario("a@a.com", "Acme", trocar_senha=1)
    outro_navegador = TestClient(cliente_http.app, follow_redirects=False)
    assert _entrar(outro_navegador, "a@a.com", SENHA) == 303
    sessao_antiga = outro_navegador.cookies[COOKIE]

    # O Host forjado não muda o endereço do link.
    r = _pedir(cliente_http, "  A@A.com ", host="malicioso.example")
    assert r.status_code == 200 and "Se existir uma conta ativa" in r.text
    [(mensagem, destino)] = caixa.mensagens
    assert destino == ["a@a.com"] and mensagem["To"] == "a@a.com"
    assert mensagem["From"] == VARIAVEIS["SMTP_REMETENTE"]
    assert "malicioso" not in mensagem.get_content() and "30 minutos" in mensagem.get_content()
    token = caixa.token()

    assert len(token) >= 43
    assert token not in conteudo_banco()  # só o hash
    assert hashlib.sha256(token.encode()).hexdigest() in conteudo_banco()
    assert token not in r.text
    expira = con.execute("SELECT expira_em FROM recuperacoes").fetchone()[0]
    assert 29 * 60 < expira - time.time() <= 30 * 60

    r = _salvar(cliente_http, token)
    assert r.status_code == 303 and r.headers["location"] == "/entrar?redefinida=1"
    assert "set-cookie" not in r.headers
    assert "Senha alterada" in cliente_http.get(r.headers["location"]).text
    assert _quantos(con, "sessoes") == 0
    outro_navegador.cookies.set(COOKIE, sessao_antiga)
    assert outro_navegador.get("/").headers["location"] == "/entrar"
    assert con.execute("SELECT trocar_senha FROM usuarios WHERE id = ?", (usuario,)).fetchone()[0] == 0
    assert _entrar(cliente_http, "a@a.com", SENHA) == 401
    assert _entrar(cliente_http, "a@a.com", NOVA) == 303

    r = _salvar(cliente_http, token, "uma-terceira-senha")  # uso único
    assert r.status_code == 400 and "não vale mais" in r.text and token not in r.text
    assert _entrar(cliente_http, "a@a.com", NOVA) == 303

    auditoria = _auditoria(con)
    assert "recuperação de senha pedida" in auditoria and "senha redefinida por e-mail" in auditoria
    for segredo in [token, NOVA, SENHA, SENHA_SMTP]:
        assert segredo not in auditoria and segredo not in caplog.text


def test_resposta_identica(cliente_http, con, criar_usuario, caixa):
    criar_usuario("a@a.com", "Acme")
    inativo = criar_usuario("inativo@a.com", "Acme")
    parada = criar_usuario("parada@b.com", "Parada")
    con.execute("UPDATE usuarios SET ativo = 0 WHERE id = ?", (inativo,))
    con.execute("UPDATE empresas SET ativa = 0 WHERE id = ?", (_empresa_de(con, parada),))

    emails = ["a@a.com", "ninguem@a.com", "inativo@a.com", "parada@b.com", "", "x" * 5000]
    respostas = [_pedir(cliente_http, email) for email in emails]
    respostas += [_pedir(cliente_http, "a@a.com") for _ in range(3)]  # a última já é bloqueada
    assert len({(r.status_code, r.text) for r in respostas}) == 1
    assert len({tuple(sorted(r.headers.items())) for r in respostas}) == 1
    assert [destino for _, destino in caixa.mensagens] == [["a@a.com"]] * 3
    assert _quantos(con, "recuperacoes") == 1
    assert max(len(linha[0]) for linha in con.execute("SELECT chave FROM falhas_login")) < 300


def test_admin_tambem_recupera(cliente_http, criar_usuario, caixa):
    criar_usuario("adm@a.com")
    _pedir(cliente_http, "adm@a.com")
    assert _salvar(cliente_http, caixa.token()).status_code == 303
    assert _entrar(cliente_http, "adm@a.com", NOVA) == 303


def test_so_o_link_mais_novo_vale(cliente_http, criar_usuario, caixa):
    criar_usuario("a@a.com", "Acme")
    _pedir(cliente_http, "a@a.com")
    _pedir(cliente_http, "a@a.com")
    assert _salvar(cliente_http, caixa.token(0)).status_code == 400
    assert _salvar(cliente_http, caixa.token(1)).status_code == 303


@pytest.mark.parametrize("token", ["", "inventado", "x" * 10_000])
def test_token_invalido(cliente_http, con, criar_usuario, caixa, token):
    criar_usuario("a@a.com", "Acme")
    _pedir(cliente_http, "a@a.com")
    r = _salvar(cliente_http, token)
    assert r.status_code == 400 and "não vale mais" in r.text
    assert _entrar(cliente_http, "a@a.com", SENHA) == 303


def test_token_vencido(cliente_http, con, criar_usuario, caixa):
    criar_usuario("a@a.com", "Acme")
    _pedir(cliente_http, "a@a.com")
    con.execute("UPDATE recuperacoes SET expira_em = ?", (time.time() - 1,))
    assert _salvar(cliente_http, caixa.token()).status_code == 400
    assert _entrar(cliente_http, "a@a.com", SENHA) == 303


@pytest.mark.parametrize("desativar", [
    "UPDATE usuarios SET ativo = 0 WHERE id = ?",
    "UPDATE empresas SET ativa = 0 WHERE id = (SELECT empresa_id FROM usuarios WHERE id = ?)",
])
def test_desativado_depois_do_pedido_nao_redefine(cliente_http, con, criar_usuario, caixa, desativar):
    usuario = criar_usuario("a@a.com", "Acme")
    _pedir(cliente_http, "a@a.com")
    antes = con.execute("SELECT senha_hash FROM usuarios").fetchone()[0]
    con.execute(desativar, (usuario,))
    assert _salvar(cliente_http, caixa.token()).status_code == 400
    assert con.execute("SELECT senha_hash FROM usuarios").fetchone()[0] == antes


@pytest.mark.parametrize("acao,campos", [
    ("/usuarios/{u}/senha", {"confirmo": "sim"}),
    ("/usuarios/{u}/situacao", {"ativo": "0", "confirmo": "sim"}),
    ("/situacao", {"ativa": "0", "confirmo": "sim"}),
])
def test_acao_do_administrador_cancela_o_link(cliente_http, con, criar_usuario, entrar_como, caixa,
                                              acao, campos):
    usuario = criar_usuario("a@a.com", "Acme")
    _pedir(cliente_http, "a@a.com")
    csrf = entrar_como(criar_usuario("adm@a.com"))
    url = f"/admin/empresas/{_empresa_de(con, usuario)}" + acao.format(u=usuario)
    assert cliente_http.post(url, data={"csrf": csrf, **campos}).status_code in (200, 303)
    assert _quantos(con, "recuperacoes") == 0


def test_senha_recusada_nao_gasta_o_link(cliente_http, criar_usuario, caixa):
    criar_usuario("a@a.com", "Acme")
    _pedir(cliente_http, "a@a.com")
    token = caixa.token()
    for nova, confirmacao, mensagem in [("curta", "curta", "12 a 200"), ("x" * 201, "x" * 201, "12 a 200"),
                                        (NOVA, NOVA + "x", "confirmação")]:
        r = _salvar(cliente_http, token, nova, confirmacao)
        assert r.status_code == 400 and mensagem in r.text
        assert f'value="{token}"' in r.text  # o formulário continua utilizável
    assert _salvar(cliente_http, token).status_code == 303


def test_redefinir_libera_quem_errou_a_senha(cliente_http, criar_usuario, caixa):
    criar_usuario("a@a.com", "Acme")
    for _ in range(5):
        _entrar(cliente_http, "a@a.com", "errada")
    assert _entrar(cliente_http, "a@a.com", SENHA) == 401
    _pedir(cliente_http, "a@a.com")
    assert _salvar(cliente_http, caixa.token()).status_code == 303
    assert _entrar(cliente_http, "a@a.com", NOVA) == 303


def test_uso_unico_com_pedidos_simultaneos(con, criar_usuario):
    criar_usuario("a@a.com", "Acme")
    _, token = criar_recuperacao(con, "a@a.com")
    novo_hash = gerar_hash_senha(NOVA)
    juntos = threading.Barrier(4)

    def tentar(_):
        with closing(conectar()) as conexao:
            usuario = usuario_da_recuperacao(conexao, token)  # todos veem o link válido
            juntos.wait()
            return redefinir_senha(conexao, token, usuario, novo_hash, "10.0.0.1")

    with ThreadPoolExecutor(max_workers=4) as executor:
        assert sorted(executor.map(tentar, range(4))) == [False, False, False, True]


def test_encerrar_sessoes_cancela_o_link(con, criar_usuario):
    usuario = criar_usuario("a@a.com", "Acme")
    _, token = criar_recuperacao(con, "a@a.com")
    encerrar_sessoes(con, usuario)
    assert usuario_da_recuperacao(con, token) is None


def _como_visitante(numero):
    return {"x-forwarded-for": f"203.0.113.{numero}"}


def test_limite_por_email(cliente_http, con, criar_usuario, caixa, monkeypatch):
    monkeypatch.setattr(acesso, "NA_VERCEL", True)  # para variar o IP
    criar_usuario("a@a.com", "Acme")
    for numero in range(6):
        _pedir(cliente_http, "a@a.com", **_como_visitante(numero))
    assert len(caixa.mensagens) == 3
    con.execute("UPDATE falhas_login SET quando = quando - ?", (JANELA_FALHAS + 1,))
    _pedir(cliente_http, "a@a.com", **_como_visitante(1))
    assert len(caixa.mensagens) == 4


def test_limite_por_ip(cliente_http, con, criar_usuario, caixa, monkeypatch):
    monkeypatch.setattr(acesso, "NA_VERCEL", True)
    criar_usuario("a@a.com", "Acme")
    for numero in range(10):
        _pedir(cliente_http, f"ninguem{numero}@a.com", **_como_visitante(1))
    for _ in range(5):
        _pedir(cliente_http, "a@a.com", **_como_visitante(1))
    assert not caixa.mensagens
    # O IP bloqueado não gastou a cota do e-mail: de outro lugar o dono ainda pede.
    for _ in range(3):
        _pedir(cliente_http, "a@a.com", **_como_visitante(2))
    assert len(caixa.mensagens) == 3


def test_limite_nao_atrapalha_o_login(cliente_http, criar_usuario, caixa):
    criar_usuario("a@a.com", "Acme")
    for _ in range(40):
        _pedir(cliente_http, "a@a.com")
    assert _entrar(cliente_http, "a@a.com", SENHA) == 303


def test_tempo_de_resposta_parecido(cliente_http, criar_usuario, caixa, monkeypatch):
    piso = 0.8
    monkeypatch.setattr(acesso, "TEMPO_RESPOSTA", piso)
    caixa.demora = 0.4
    criar_usuario("a@a.com", "Acme")
    tempos = []
    for email in ["a@a.com", "ninguem@a.com"]:
        inicio = time.monotonic()
        _pedir(cliente_http, email)
        tempos.append(time.monotonic() - inicio)
    assert len(caixa.mensagens) == 1  # o envio acontece antes da resposta, sem thread solta
    assert all(piso - 0.05 <= tempo < piso + 0.35 for tempo in tempos), tempos


@pytest.mark.parametrize("falha", [
    smtplib.SMTPAuthenticationError(535, f"recusado {SENHA_SMTP}".encode()),
    TimeoutError("demorou"),
    ssl.SSLCertVerificationError("certificado"),
    ValueError("remetente"),
])
def test_falha_no_envio_nao_muda_a_resposta(cliente_http, con, criar_usuario, caixa, caplog, falha):
    criar_usuario("a@a.com", "Acme")
    sem_conta = _pedir(cliente_http, "ninguem@a.com")
    caixa.falha = falha
    caplog.set_level(logging.DEBUG)
    r = _pedir(cliente_http, "a@a.com")
    assert (r.status_code, r.text) == (sem_conta.status_code, sem_conta.text)
    assert type(falha).__name__ in caplog.text and type(falha).__name__ in _auditoria(con)
    token_hash = con.execute("SELECT token_hash FROM recuperacoes").fetchone()[0]
    for segredo in [SENHA_SMTP, "redefinir-senha#", token_hash]:
        assert segredo not in caplog.text and segredo not in _auditoria(con)


@pytest.mark.parametrize("porta,classe", [(None, "SMTPFalso"), ("2525", "SMTPFalso"),
                                          ("465", "SMTP_SSLFalso")])
def test_tls_antes_da_senha(caixa, monkeypatch, porta, classe):
    if porta:
        monkeypatch.setenv("SMTP_PORT", porta)
    correio.enviar(correio.configuracao(), "a@a.com", "Assunto", "Texto")
    conexao = caixa.chamadas[0]
    assert conexao[:4] == ("conectar", classe, "smtp.exemplo.com", int(porta or 587))
    assert conexao[4] == correio.PRAZO
    if porta == "465":
        contexto = conexao[5]
        assert [c[0] for c in caixa.chamadas] == ["conectar", "login"]
    else:
        contexto = caixa.chamadas[1][1]
        assert [c[0] for c in caixa.chamadas] == ["conectar", "starttls", "login"]
    assert contexto.verify_mode == ssl.CERT_REQUIRED and contexto.check_hostname


def test_servidor_sem_tls_nao_recebe_nada(monkeypatch):
    """Com o smtplib de verdade, contra um servidor local que não oferece STARTTLS."""
    recebido = []
    escuta = socket.create_server(("127.0.0.1", 0))
    escuta.settimeout(10)

    def servir():
        conexao, _ = escuta.accept()
        with conexao, conexao.makefile("rb") as linhas:
            conexao.sendall(b"220 falso\r\n")
            for linha in linhas:
                recebido.append(linha.split()[0].upper())
                conexao.sendall(b"221 tchau\r\n" if recebido[-1] == b"QUIT" else b"250 ok\r\n")
                if recebido[-1] == b"QUIT":
                    break

    servidor = threading.Thread(target=servir)
    servidor.start()
    try:
        dados = {"host": "127.0.0.1", "porta": escuta.getsockname()[1], "usuario": "u",
                 "senha": "s", "remetente": "a@a.com", "url": SITE}
        with pytest.raises(smtplib.SMTPNotSupportedError):
            correio.enviar(dados, "b@b.com", "Assunto", "link secreto")
    finally:
        servidor.join(10)
        escuta.close()
    assert recebido == [b"EHLO", b"QUIT"]


@pytest.mark.parametrize("url", ["/esqueci-senha", "/redefinir-senha"])
def test_recusa_outro_site(cliente_http, con, criar_usuario, caixa, url):
    criar_usuario("a@a.com", "Acme")
    _pedir(cliente_http, "a@a.com")
    dados = {"email": "a@a.com", "token": caixa.token(), "nova_senha": NOVA, "confirmacao": NOVA}
    for origem in ["https://malicioso.example", "null"]:
        assert cliente_http.post(url, data=dados, headers={"origin": origem}).status_code == 403
    assert len(caixa.mensagens) == 1 and _entrar(cliente_http, "a@a.com", SENHA) == 303
    assert cliente_http.post(url, data=dados, headers={"origin": "http://testserver"}).status_code in (200, 303)


def test_pagina_do_link(cliente_http, caixa):
    r = cliente_http.get("/redefinir-senha")
    assert r.status_code == 200 and 'name="token" id="token" value=""' in r.text
    [script] = re.findall(r"<script>(.*?)</script>", r.text, re.S)
    resumo = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    politica = r.headers["content-security-policy"]
    assert f"script-src 'sha256-{resumo}'" in politica and "unsafe" not in politica
    # Nada da proteção das outras páginas se perde.
    for diretiva in CABECALHOS["Content-Security-Policy"].split("; "):
        assert diretiva in politica
    assert r.headers["referrer-policy"] == "same-origin" and r.headers["cache-control"] == "no-store"
    assert "script-src" not in cliente_http.get("/entrar").headers["content-security-policy"]


def test_paginas_fora_do_openapi(cliente_http):
    caminhos = cliente_http.get("/api/openapi.json").json()["paths"]
    assert not [c for c in caminhos if "senha" in c]
