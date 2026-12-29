# Estanque

**IA que prevê perdas de clientes com base em dados.**

Mostra a empresas de software por assinatura quais clientes podem cancelar nos próximos 60 dias, por qual "furo" e quanta receita está em risco.

## Rodar (Windows)

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements-dev.txt
.\iniciar.bat
```

Testes: `.\.venv\Scripts\python -m pytest`

## Demonstração na internet

No Streamlit Community Cloud, o arquivo principal é `app.py`. Lá só aparecem dados fictícios: o envio de arquivos existe apenas quando o app é aberto por `iniciar.bat`, que atende somente este computador. O app não tem login; não libere arquivos em um servidor.

## Documentos

- [Plano revisado](docs/plano.md)
- [Casos reais publicados](docs/casos.md)
- [Roteiro do piloto](docs/piloto.md)

Dados de clientes ficam fora do Git: `.gitignore` bloqueia a pasta `dados/` e arquivos CSV, Excel e Parquet.
