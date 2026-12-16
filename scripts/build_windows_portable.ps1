param(
    [string]$PythonVersion = "3.12.8",
    [string]$OutputZip = "dist\Controllo-Codifica-Articoli-Windows-Portable.zip"
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$DistDir = Join-Path $RepoRoot "dist"
$StageDir = Join-Path $DistDir "Controllo-Codifica-Articoli-Portable"
$PyDir = Join-Path $StageDir "python_portable"

Write-Host "=== Build Pacchetto Windows Portable (Python Embeddable $PythonVersion) ==="

if (Test-Path $StageDir) { Remove-Item -Recurse -Force $StageDir }
New-Item -ItemType Directory -Force -Path $StageDir | Out-Null
New-Item -ItemType Directory -Force -Path $PyDir | Out-Null

# 1. Scarica Python Embeddable ufficiale (64-bit, firmato Python Software Foundation)
$PyZipUrl = "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-embed-amd64.zip"
$PyZipPath = Join-Path $DistDir "python-embed.zip"
Write-Host "[1/6] Download Python Embeddable ufficiale: $PyZipUrl"
Invoke-WebRequest -Uri $PyZipUrl -OutFile $PyZipPath -UseBasicParsing
Expand-Archive -Path $PyZipPath -DestinationPath $PyDir -Force
Remove-Item -Force $PyZipPath

# 2. Abilita 'import site' e aggiungi la cartella parent '..' nel file ._pth
Write-Host "[2/6] Configurazione python ._pth per pacchetto portable..."
$PthFile = Get-ChildItem -Path $PyDir -Filter "python*._pth" | Select-Object -First 1
if (-not $PthFile) { throw "File ._pth non trovato in $PyDir" }
$PthContent = Get-Content -Path $PthFile.FullName -Raw
$PthContent = $PthContent -replace "#import site", "import site"
if ($PthContent -notmatch "(?m)^\.\.$") {
    $PthContent = "..`r`n" + $PthContent
}
Set-Content -Path $PthFile.FullName -Value $PthContent -Encoding ASCII

# 3. Installa pip e tutte le dipendenze dentro python_portable (senza installare nulla su Windows)
Write-Host "[3/6] Installazione dipendenze applicative in python_portable..."
$GetPipPath = Join-Path $DistDir "get-pip.py"
Invoke-WebRequest -Uri "https://bootstrap.pypa.io/get-pip.py" -OutFile $GetPipPath -UseBasicParsing
$PyExe = Join-Path $PyDir "python.exe"
& $PyExe $GetPipPath --no-warn-script-location --no-cache-dir
if ($LASTEXITCODE -ne 0) { throw "Bootstrap pip fallito" }
Remove-Item -Force $GetPipPath

# Install runtime dependencies (skip pytest to keep package lighter)
$RuntimeReqs = Get-Content (Join-Path $RepoRoot "requirements.txt") | Where-Object { $_ -and ($_ -notmatch "^pytest") }
$TempReqsPath = Join-Path $DistDir "requirements-runtime.txt"
Set-Content -Path $TempReqsPath -Value $RuntimeReqs -Encoding UTF8

& $PyExe -m pip install -r $TempReqsPath --no-warn-script-location --no-cache-dir
if ($LASTEXITCODE -ne 0) { throw "Installazione dipendenze fallita" }
Remove-Item -Force $TempReqsPath

# 4. Copia codice applicazione, frontend, dizionario e cartelle ai_locale
Write-Host "[4/6] Copia applicazione e file di configurazione..."
Copy-Item -Recurse -Force (Join-Path $RepoRoot "backend") (Join-Path $StageDir "backend")
Copy-Item -Recurse -Force (Join-Path $RepoRoot "frontend") (Join-Path $StageDir "frontend")
Copy-Item -Recurse -Force (Join-Path $RepoRoot "config") (Join-Path $StageDir "config")
Copy-Item -Force (Join-Path $RepoRoot "run.py") (Join-Path $StageDir "run.py")
Copy-Item -Force (Join-Path $RepoRoot "README.md") (Join-Path $StageDir "README.md")

# Rimuovi eventuali __pycache__ per uno ZIP pulito
Get-ChildItem -Path $StageDir -Directory -Recurse -Filter "__pycache__" | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue

# Cartelle portable per l'IA Locale (gestite dal Wizard integrato)
New-Item -ItemType Directory -Force -Path (Join-Path $StageDir "ai_locale\engine") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $StageDir "ai_locale\models") | Out-Null

# Launcher doppio clic Windows 100% Portable
$BatContent = @"
@echo off
chcp 65001 >nul
title Controllo Codifica Articoli SAP — Portable
cd /d "%~dp0"
echo ====================================================================
echo   CONTROLLO CODIFICA ARTICOLI SAP — VERSIONE 100%% PORTABLE
echo   Nessuna installazione richiesta. I dati restano sul tuo PC.
echo ====================================================================
echo.
"%~dp0python_portable\python.exe" "%~dp0run.py"
if errorlevel 1 (
    echo.
    echo Si e' verificato un errore durante l'avvio.
    pause
)
"@
Set-Content -Path (Join-Path $StageDir "AVVIA_PORTABLE.bat") -Value $BatContent -Encoding ASCII

$ReadmeQuick = @"
====================================================================
  CONTROLLO CODIFICA ARTICOLI SAP — PACCHETTO WINDOWS PORTABLE
====================================================================

COME AVVIARE (ZERO INSTALLAZIONI):
1. Estrai l'intera cartella dello ZIP sul tuo PC (o su chiavetta USB).
2. Fai doppio clic su:  AVVIA_PORTABLE.bat
3. Si aprira' automaticamente il browser su http://127.0.0.1:8000

COME ATTIVARE L'IA LOCALE PORTABLE (OPZIONALE):
- Nella scheda "2. Motore & IA Locale" clicca sul pulsante:
  "Wizard IA Locale Portable"
- Il Wizard controlla RAM/CPU del tuo PC e ti permette di:
  a) Scaricare in 1 clic motore llama-server + modello Qwen2.5 dentro ai_locale\
  b) Oppure importare un file .gguf da chiavetta USB (modalita' 100% offline)
  c) Oppure collegarti a Ollama se gia' presente sul PC.

PRIVACY:
- Tutti i file Excel e l'IA girano solo sul tuo PC (127.0.0.1).
- Nessun dato aziendale viene mai inviato su internet.
"@
Set-Content -Path (Join-Path $StageDir "LEGGIMI_AVVIO.txt") -Value $ReadmeQuick -Encoding UTF8

# 5. Smoke test reale dell'eseguibile portable su Windows!
Write-Host "[5/6] Smoke test import applicazione con python_portable..."
Push-Location $StageDir
try {
    & $PyExe -c "import backend.app, openpyxl, rapidfuzz, httpx; print('PORTABLE_SMOKE_OK')"
    if ($LASTEXITCODE -ne 0) { throw "Smoke test fallito!" }
} finally {
    Pop-Location
}

# 6. Crea ZIP finale
$FullZipPath = if ([System.IO.Path]::IsPathRooted($OutputZip)) { $OutputZip } else { Join-Path $RepoRoot $OutputZip }
if (Test-Path $FullZipPath) { Remove-Item -Force $FullZipPath }
Write-Host "[6/6] Creazione archivio ZIP: $FullZipPath"
Compress-Archive -Path $StageDir -DestinationPath $FullZipPath -CompressionLevel Optimal

$SizeMB = [Math]::Round((Get-Item $FullZipPath).Length / 1MB, 1)
Write-Host "=== COMPLETATO: $FullZipPath ($SizeMB MB) ==="
