@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Monitor de Ativos - Windows (teste local)

echo ============================================
echo  Monitor de Ativos - teste local no Windows
echo ============================================
echo.

rem Python: prefere o launcher "py", senao usa "python" do PATH
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (
    where python >nul 2>nul && set "PY=python"
)
if not defined PY (
    echo [ERRO] Python nao encontrado.
    echo Instale em https://www.python.org/downloads/ marcando
    echo "Add python.exe to PATH" e rode este arquivo de novo.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo Criando ambiente virtual .venv ...
    %PY% -m venv .venv
    if errorlevel 1 (
        echo [ERRO] Nao consegui criar o .venv.
        pause
        exit /b 1
    )
)

echo Instalando/conferindo dependencias ...
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ERRO] Falha ao instalar dependencias.
    pause
    exit /b 1
)

echo.
echo Subindo o sistema em http://127.0.0.1:5000/offline
echo Aguarde o primeiro ciclo de ping terminar nos logs abaixo.
echo Para parar: Ctrl + C
echo.

set "MONITOR_HOST=127.0.0.1"
.venv\Scripts\python.exe python\api.py

echo.
echo Sistema encerrado.
pause
