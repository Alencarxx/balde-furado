"""Cria o administrador no banco da Vercel, lendo o endereço da área de transferência."""
import os
import re
import subprocess
import sys

from web import criar_admin


def endereco_do_texto(texto: str) -> str | None:
    """Aceita o valor puro ou a linha DATABASE_URL=..., com ou sem postgresql://."""
    valor = texto.strip().removeprefix("DATABASE_URL=").strip().strip("\"'")
    if not re.fullmatch(r"(postgres(ql)?://)?[^\s:/@]+:[^\s@]+@[^\s/]+/\S+", valor):
        return None
    return valor if "://" in valor else "postgresql://" + valor


def main() -> None:
    texto = subprocess.run(
        ["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
        capture_output=True, text=True, errors="replace",
    ).stdout
    endereco = endereco_do_texto(texto)
    if endereco is None:
        sys.exit(
            "Não achei o endereço do banco no que você copiou.\n"
            "Na Vercel, copie o valor de DATABASE_URL e abra este atalho de novo."
        )
    print("Endereço do banco lido. Agora os dados da sua conta.\n")
    os.environ["DATABASE_URL"] = endereco
    criar_admin.main()


if __name__ == "__main__":
    main()
