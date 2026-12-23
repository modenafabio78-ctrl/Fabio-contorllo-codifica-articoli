@echo off
chcp 65001 >nul
set NO_PROXY=127.0.0.1,localhost
set no_proxy=127.0.0.1,localhost
echo ============================================================
echo   Controllo Codifica Articoli SAP - Avvio Locale (Windows)
echo ============================================================

if not exist ".venv\Scripts\python.exe" (
    echo [1/2] Creazione ambiente virtuale Python...
    python -m venv .venv
    if errorlevel 1 (
        echo ERRORE: Python 3.10+ non trovato. Installa Python da https://www.python.org
        pause
        exit /b 1
    )
    echo [2/2] Installazione librerie richieste...
    .venv\Scripts\pip.exe install -r requirements.txt
)

.venv\Scripts\python.exe run.py
pause
