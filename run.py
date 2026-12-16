#!/usr/bin/env python3
"""Avvia il server locale Controllo Codifica Articoli SAP e apre il browser."""

from __future__ import annotations

import argparse
import threading
import time
import webbrowser

import uvicorn


def _open_browser_later(url: str) -> None:
    time.sleep(1.2)
    try:
        webbrowser.open(url)
    except Exception:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description="Controllo Codifica Articoli SAP (100% Locale)")
    parser.add_argument("--host", default="127.0.0.1", help="Host di ascolto (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Porta HTTP locale (default: 8000)")
    parser.add_argument("--no-browser", action="store_true", help="Non aprire automaticamente il browser")
    args = parser.parse_args()

    url = f"http://{args.host}:{args.port}"
    print("=" * 64)
    print("  CONTROLLO CODIFICA ARTICOLI SAP — 100% LOCALE & PRIVATO")
    print(f"  Interfaccia Web: {url}")
    print("  Premi CTRL+C per arrestare il programma.")
    print("=" * 64)

    if not args.no_browser:
        threading.Thread(target=_open_browser_later, args=(url,), daemon=True).start()

    uvicorn.run("backend.app:app", host=args.host, port=args.port, reload=False)


if __name__ == "__main__":
    main()
