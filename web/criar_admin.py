"""Cria uma conta de administrador, ou dá senha nova a uma que já existe: python -m web.criar_admin"""
import sys
from getpass import getpass

from web.banco import auditar, conectar, criar_esquema
from web.rotas.admin import email_valido
from web.seguranca import encerrar_sessoes, gerar_hash_senha


def _pedir_senha() -> str:
    """Pede a senha duas vezes e devolve o resumo dela."""
    senha = getpass("Senha: ")
    if senha != getpass("Repita a senha: "):
        sys.exit("As senhas não são iguais.")
    try:
        return gerar_hash_senha(senha)
    except ValueError as erro:
        sys.exit(str(erro))


def _redefinir(con, usuario_id: int, email: str) -> None:
    if input("Já existe um administrador com esse e-mail. Definir uma senha nova e encerrar as "
             "sessões abertas? (s/N) ").strip().lower() not in ("s", "sim"):
        sys.exit("Nada foi alterado.")
    senha_hash = _pedir_senha()
    # O papel vai na condição: conta de cliente nunca é alterada por aqui.
    con.execute("UPDATE usuarios SET senha_hash = ?, trocar_senha = 0 WHERE id = ? AND papel = 'admin'",
                (senha_hash, usuario_id))
    encerrar_sessoes(con, usuario_id)
    con.execute("DELETE FROM falhas_login WHERE chave LIKE ?", (f"conta:{email}|%",))
    auditar(con, "senha de administrador redefinida pelo terminal", usuario_id)
    print("Senha alterada. Se você acha que alguém entrou na sua conta, entre, gere códigos de "
          "recuperação novos e confira o celular em Configurações.")


def main() -> None:
    nome = input("Nome: ").strip()
    email = input("E-mail: ").strip().lower()
    if not nome or not email_valido(email):
        sys.exit("Informe o nome e um e-mail válido.")

    criar_esquema()
    con = conectar()
    try:
        existente = con.execute("SELECT id, papel FROM usuarios WHERE email = ?", (email,)).fetchone()
        if existente is not None:
            if existente["papel"] != "admin":
                sys.exit("Já existe uma conta de cliente com esse e-mail. Nada foi alterado.")
            _redefinir(con, existente["id"], email)
            return
        usuario = con.execute(
            """INSERT INTO usuarios (nome, email, senha_hash, papel, trocar_senha)
               VALUES (?, ?, ?, 'admin', 0) ON CONFLICT (email) DO NOTHING RETURNING id""",
            (nome, email, _pedir_senha()),
        ).fetchone()
        if usuario is None:
            sys.exit("Já existe uma conta com esse e-mail.")
        auditar(con, "administrador criado pelo terminal", usuario["id"])
    finally:
        con.close()
    print("Administrador criado.")


if __name__ == "__main__":
    main()
