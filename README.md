# Balde Furado

Mostra a empresas de software por assinatura quais clientes podem cancelar nos próximos 60 dias, por qual "furo" e quanta receita está em risco. Nome provisório.

## Rodar (Windows)

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -m streamlit run app.py
```

Testes: `.\.venv\Scripts\python -m pytest`

## Documentos

- [Plano revisado](docs/plano.md)
- [Casos reais publicados](docs/casos.md)
- [Roteiro do piloto](docs/piloto.md)

Dados de clientes ficam fora do Git: `.gitignore` bloqueia a pasta `dados/` e arquivos CSV, Excel e Parquet.
