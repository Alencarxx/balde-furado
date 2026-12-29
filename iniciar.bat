@echo off
cd /d "%~dp0"
echo Abra http://localhost:8000 no navegador. Feche esta janela para parar.
.venv\Scripts\python -m uvicorn web.app:app --host 127.0.0.1 --port 8000
