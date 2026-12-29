"""Cria uma conta de administrador: python -m web.criar_admin"""
import sys
from getpass import getpass

from web.banco import auditar, conectar, criar_esquema
from web.rotas.admin import email_valido
from web.seguranca import gerar_hash_senha


def main() -> None:
    nome = input("Nome: ").strip()
    email = input("E-mail: ").strip().lower()
    if not nome or not email_valido(email):
        sys.exit("Informe o nome e um e-mail válido.")
    senha = getpass("Senha: ")
    if senha != getpass("Repita a senha: "):
        sys.exit("As senhas não são iguais.")
    try:
        senha_hash = gerar_hash_senha(senha)
    except ValueError as erro:
        sys.exit(str(erro))

    criar_esquema()
    con = conectar()
    try:
        usuario = con.execute(
            """INSERT INTO usuarios (nome, email, senha_hash, papel, trocar_senha)
               VALUES (?, ?, ?, 'admin', 0) ON CONFLICT (email) DO NOTHING RETURNING id""",
            (nome, email, senha_hash),
        ).fetchone()
        if usuario is None:
            sys.exit("Já existe uma conta com esse e-mail.")
        auditar(con, "administrador criado pelo terminal", usuario["id"])
    finally:
        con.close()
    print("Administrador criado.")


if __name__ == "__main__":
    main()
