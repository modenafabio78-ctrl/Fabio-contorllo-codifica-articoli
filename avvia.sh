#!/usr/bin/env bash
set -euo pipefail

if [ ! -d ".venv" ]; then
  echo "[1/2] Creazione ambiente virtuale Python..."
  python3 -m venv .venv
  echo "[2/2] Installazione librerie richieste..."
  .venv/bin/pip install -r requirements.txt
fi

exec .venv/bin/python run.py "$@"
