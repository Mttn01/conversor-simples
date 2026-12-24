@echo off
chcp 65001 >nul
setlocal

set "PYTHONW=%~dp0.venv\Scripts\pythonw.exe"
set "RUNNER=%~dp0run.py"

if not exist "%PYTHONW%" (
    echo [Erro] Ambiente virtual nao encontrado em:
    echo   "%~dp0.venv"
    echo.
    echo Crie o ambiente e instale as dependencias conforme o README.md.
    pause
    exit /b 1
)

start "" /D "%~dp0" "%PYTHONW%" "%RUNNER%"
exit /b 0
