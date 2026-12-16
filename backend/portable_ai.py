from __future__ import annotations

import asyncio
import atexit
import ctypes
import os
import platform
import shutil
import subprocess
import time
import zipfile
from pathlib import Path
from typing import Any, Optional

import httpx

PROJECT_ROOT = Path(__file__).resolve().parent.parent
AI_ROOT_DIR = PROJECT_ROOT / "ai_locale"
ENGINE_DIR = AI_ROOT_DIR / "engine"
MODELS_DIR = AI_ROOT_DIR / "models"

LLAMA_CPP_RELEASES_API = "https://api.github.com/repos/ggml-org/llama.cpp/releases/latest"

# Curated open-weights GGUF models optimized for Italian technical text (Apache 2.0)
CURATED_MODELS: list[dict[str, Any]] = [
    {
        "id": "qwen2.5-1.5b",
        "name": "Qwen 2.5 1.5B (Leggero)",
        "filename": "qwen2.5-1.5b-instruct-q4_k_m.gguf",
        "size_gb": 1.1,
        "min_ram_gb": 4,
        "description": "Molto veloce anche su PC datati con 4–8 GB di RAM (solo CPU).",
        "url": "https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf",
    },
    {
        "id": "qwen2.5-3b",
        "name": "Qwen 2.5 3B (Bilanciato — PC Ufficio)",
        "filename": "qwen2.5-3b-instruct-q4_k_m.gguf",
        "size_gb": 2.1,
        "min_ram_gb": 8,
        "description": "Ottimo equilibrio velocità/precisione su italiano tecnico per PC con 8–16 GB RAM (solo CPU).",
        "url": "https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF/resolve/main/qwen2.5-3b-instruct-q4_k_m.gguf",
    },
    {
        "id": "qwen2.5-7b",
        "name": "Qwen 2.5 7B (Massima Precisione)",
        "filename": "qwen2.5-7b-instruct-q4_k_m.gguf",
        "size_gb": 4.7,
        "min_ram_gb": 16,
        "description": "Massima accuratezza su sinonimi, abbreviazioni e unità di misura (consigliato 16+ GB RAM o GPU).",
        "url": "https://huggingface.co/Qwen/Qwen2.5-7B-Instruct-GGUF/resolve/main/qwen2.5-7b-instruct-q4_k_m.gguf",
    },
]


def _get_total_ram_gb() -> float:
    sys_name = platform.system()
    try:
        if sys_name == "Windows":
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
            return round(stat.ullTotalPhys / (1024 ** 3), 1)

        if Path("/proc/meminfo").exists():
            for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
                if line.startswith("MemTotal:"):
                    kb = int(line.split()[1])
                    return round(kb / (1024 ** 2), 1)

        if hasattr(os, "sysconf"):
            pages = os.sysconf("SC_PHYS_PAGES")
            page_size = os.sysconf("SC_PAGE_SIZE")
            return round((pages * page_size) / (1024 ** 3), 1)
    except Exception:
        pass
    return 8.0


def _detect_nvidia_gpu() -> Optional[dict[str, Any]]:
    try:
        res = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        if res.returncode == 0 and res.stdout.strip():
            first = res.stdout.strip().splitlines()[0]
            parts = [p.strip() for p in first.split(",")]
            name = parts[0]
            vram_gb = round(float(parts[1]) / 1024.0, 1) if len(parts) > 1 and parts[1].replace(".", "").isdigit() else None
            return {"name": name, "vram_gb": vram_gb}
    except Exception:
        pass
    return None


def detect_hardware() -> dict[str, Any]:
    ram_gb = _get_total_ram_gb()
    cpu_cores = os.cpu_count() or 4
    gpu = _detect_nvidia_gpu()
    os_name = platform.system()
    arch = platform.machine()

    if gpu and (gpu.get("vram_gb") or 0) >= 6.0:
        recommended_id = "qwen2.5-7b"
        reason = f"Rilevata GPU {gpu['name']} ({gpu['vram_gb']} GB VRAM) e {ram_gb} GB RAM: puoi usare il modello 7B alla massima precisione."
    elif ram_gb >= 15.0:
        recommended_id = "qwen2.5-7b"
        reason = f"Rilevati {ram_gb} GB di RAM e {cpu_cores} core CPU: consigliato Qwen 2.5 7B (massima precisione; oppure 3B per risposte più rapide)."
    elif ram_gb >= 7.5:
        recommended_id = "qwen2.5-3b"
        reason = f"Rilevati {ram_gb} GB di RAM (solo CPU): consigliato Qwen 2.5 3B, veloce e leggero per PC d'ufficio."
    else:
        recommended_id = "qwen2.5-1.5b"
        reason = f"Rilevati {ram_gb} GB di RAM: consigliato Qwen 2.5 1.5B per restare fluido senza saturare la memoria."

    return {
        "os": os_name,
        "arch": arch,
        "ram_gb": ram_gb,
        "cpu_cores": cpu_cores,
        "gpu": gpu,
        "recommended_model_id": recommended_id,
        "recommendation_reason": reason,
    }


def _select_engine_asset(assets: list[dict[str, Any]], os_name: str) -> Optional[dict[str, Any]]:
    """Sceglie lo ZIP ufficiale di llama.cpp più compatibile per il sistema operativo."""
    names_low = [(a, (a.get("name") or "").lower()) for a in assets]
    if os_name == "Windows":
        preferred_patterns = [
            ("bin-win-cpu-x64", ".zip"),
            ("bin-win-avx2-x64", ".zip"),
            ("bin-win-noavx-x64", ".zip"),
            ("bin-win-vulkan-x64", ".zip"),
        ]
    elif os_name == "Linux":
        preferred_patterns = [
            ("bin-ubuntu-x64", ".zip"),
            ("bin-ubuntu-x64", ".tar.gz"),
            ("bin-linux-x64", ".zip"),
        ]
    elif os_name == "Darwin":
        preferred_patterns = [
            ("bin-macos-arm64", ".zip"),
            ("bin-macos-x64", ".zip"),
        ]
    else:
        preferred_patterns = []

    for sub, ext in preferred_patterns:
        for asset, low in names_low:
            if sub in low and low.endswith(ext):
                return asset
    return None


class PortableAIManager:
    """
    Gestisce il motore IA 100% Portable (llama-server.exe + modelli .gguf in ai_locale/),
    i download con barra di avanzamento, l'import offline da chiavetta USB e l'avvio/arresto automatico.
    """

    def __init__(self, ai_root: Path | None = None, port: int = 1234) -> None:
        self.ai_root = ai_root or AI_ROOT_DIR
        self.engine_dir = self.ai_root / "engine"
        self.models_dir = self.ai_root / "models"
        self.port = port
        self.host = "127.0.0.1"
        self.base_url = f"http://{self.host}:{self.port}/v1"

        self.process: Optional[subprocess.Popen[Any]] = None
        self.active_model_filename: str = ""
        self.server_state: str = "stopped"  # stopped | starting | running | error
        self.server_error: str = ""

        self.download_state: dict[str, Any] = {
            "running": False,
            "stage": "idle",  # idle | engine | model | done | cancelled | error
            "message": "",
            "downloaded_mb": 0.0,
            "total_mb": 0.0,
            "percent": 0.0,
            "error": "",
        }
        self._cancel_download = False
        self._download_task: Optional[asyncio.Task[Any]] = None

        self.engine_dir.mkdir(parents=True, exist_ok=True)
        self.models_dir.mkdir(parents=True, exist_ok=True)
        atexit.register(self.stop_server)

    def find_engine_binary(self) -> Optional[Path]:
        exe_name = "llama-server.exe" if platform.system() == "Windows" else "llama-server"
        direct = self.engine_dir / exe_name
        if direct.exists():
            return direct
        for p in self.engine_dir.rglob(exe_name):
            if p.is_file():
                return p
        return None

    def list_local_models(self) -> list[dict[str, Any]]:
        models: list[dict[str, Any]] = []
        if not self.models_dir.exists():
            return models
        for p in sorted(self.models_dir.glob("*.gguf")):
            if p.is_file():
                size_gb = round(p.stat().st_size / (1024 ** 3), 2)
                models.append({
                    "filename": p.name,
                    "path": str(p),
                    "size_gb": size_gb,
                })
        return models

    def _is_process_alive(self) -> bool:
        return self.process is not None and self.process.poll() is None

    async def get_status(self) -> dict[str, Any]:
        engine_bin = self.find_engine_binary()
        local_models = self.list_local_models()
        alive = self._is_process_alive()

        # Check if llama-server is actually responsive
        healthy = False
        if alive:
            try:
                async with httpx.AsyncClient(timeout=1.5) as client:
                    r = await client.get(f"http://{self.host}:{self.port}/health")
                    if r.status_code == 200:
                        healthy = True
                        self.server_state = "running"
            except Exception:
                pass
        else:
            if self.server_state in ("running", "starting"):
                self.server_state = "stopped"

        # Quick non-blocking check if Ollama is already running on localhost:11434
        ollama_detected = False
        ollama_models: list[str] = []
        try:
            async with httpx.AsyncClient(timeout=1.0) as client:
                r = await client.get("http://localhost:11434/api/tags")
                if r.status_code == 200:
                    ollama_detected = True
                    ollama_models = [m.get("name", "") for m in r.json().get("models", []) if m.get("name")]
        except Exception:
            pass

        return {
            "ai_root": str(self.ai_root),
            "engine_dir": str(self.engine_dir),
            "models_dir": str(self.models_dir),
            "engine_installed": engine_bin is not None,
            "engine_path": str(engine_bin) if engine_bin else "",
            "local_models": local_models,
            "curated_models": CURATED_MODELS,
            "hardware": detect_hardware(),
            "server": {
                "state": self.server_state,
                "healthy": healthy,
                "base_url": self.base_url,
                "port": self.port,
                "active_model": self.active_model_filename,
                "error": self.server_error,
            },
            "ollama": {
                "detected": ollama_detected,
                "models": ollama_models,
            },
            "download": dict(self.download_state),
        }

    def cancel_download(self) -> None:
        self._cancel_download = True

    def start_portable_setup(self, model_id: str, download_engine: bool = True, download_model: bool = True) -> dict[str, Any]:
        if self.download_state.get("running"):
            return dict(self.download_state)

        model_info = next((m for m in CURATED_MODELS if m["id"] == model_id), None)
        if download_model and not model_info:
            raise ValueError(f"Modello '{model_id}' non trovato nel catalogo consigliato.")

        self._cancel_download = False
        self.download_state = {
            "running": True,
            "stage": "engine" if download_engine else "model",
            "message": "Preparazione download IA Portable...",
            "downloaded_mb": 0.0,
            "total_mb": 0.0,
            "percent": 0.0,
            "error": "",
        }
        self._download_task = asyncio.create_task(
            self._run_setup_job(model_info=model_info, download_engine=download_engine, download_model=download_model)
        )
        return dict(self.download_state)

    async def _stream_download(self, url: str, dest_path: Path, stage: str, label: str) -> None:
        part_path = dest_path.with_suffix(dest_path.suffix + ".part")
        self.download_state.update({
            "stage": stage,
            "message": f"Download {label} in corso...",
            "downloaded_mb": 0.0,
            "total_mb": 0.0,
            "percent": 0.0,
            "error": "",
        })
        try:
            async with httpx.AsyncClient(follow_redirects=True, timeout=httpx.Timeout(30.0, read=120.0)) as client:
                async with client.stream("GET", url, headers={"User-Agent": "ControlloCodificaArticoli/1.0"}) as resp:
                    resp.raise_for_status()
                    total_bytes = int(resp.headers.get("content-length") or 0)
                    downloaded = 0
                    with open(part_path, "wb") as f:
                        async for chunk in resp.aiter_bytes(chunk_size=1024 * 256):
                            if self._cancel_download:
                                raise asyncio.CancelledError("Download annullato dall'utente.")
                            f.write(chunk)
                            downloaded += len(chunk)
                            self.download_state["downloaded_mb"] = round(downloaded / (1024 ** 2), 1)
                            if total_bytes > 0:
                                self.download_state["total_mb"] = round(total_bytes / (1024 ** 2), 1)
                                self.download_state["percent"] = round((downloaded / total_bytes) * 100.0, 1)
            part_path.replace(dest_path)
        except Exception:
            if part_path.exists():
                try:
                    part_path.unlink()
                except Exception:
                    pass
            raise

    async def _run_setup_job(
        self,
        model_info: Optional[dict[str, Any]],
        download_engine: bool,
        download_model: bool,
    ) -> None:
        try:
            # 1. Download & extract llama-server binary if needed
            if download_engine and self.find_engine_binary() is None:
                self.download_state.update({
                    "stage": "engine",
                    "message": "Ricerca ultima versione ufficiale di llama.cpp...",
                    "percent": 0.0,
                })
                async with httpx.AsyncClient(follow_redirects=True, timeout=20.0) as client:
                    rel_resp = await client.get(
                        LLAMA_CPP_RELEASES_API,
                        headers={"User-Agent": "ControlloCodificaArticoli/1.0"},
                    )
                    rel_resp.raise_for_status()
                    assets = rel_resp.json().get("assets", [])

                asset = _select_engine_asset(assets, platform.system())
                if not asset:
                    raise RuntimeError(
                        f"Nessun pacchetto precompilato llama.cpp trovato per {platform.system()}. "
                        "Puoi importare manualmente llama-server.exe nella cartella ai_locale/engine."
                    )

                zip_dest = self.engine_dir / asset["name"]
                await self._stream_download(
                    url=asset["browser_download_url"],
                    dest_path=zip_dest,
                    stage="engine",
                    label=f"motore IA ({asset['name']})",
                )
                self.download_state["message"] = "Estrazione motore IA portable..."
                if zip_dest.suffix == ".zip":
                    with zipfile.ZipFile(zip_dest, "r") as zf:
                        zf.extractall(self.engine_dir)
                    zip_dest.unlink(missing_ok=True)
                engine_bin = self.find_engine_binary()
                if engine_bin and platform.system() != "Windows":
                    engine_bin.chmod(0o755)

            # 2. Download GGUF model if needed
            if download_model and model_info:
                target_model = self.models_dir / model_info["filename"]
                if not target_model.exists():
                    await self._stream_download(
                        url=model_info["url"],
                        dest_path=target_model,
                        stage="model",
                        label=f"modello {model_info['name']}",
                    )

            self.download_state.update({
                "running": False,
                "stage": "done",
                "message": "Setup IA Locale Portable completato! Ora puoi accendere il motore IA.",
                "percent": 100.0,
                "error": "",
            })
        except asyncio.CancelledError:
            self.download_state.update({
                "running": False,
                "stage": "cancelled",
                "message": "Download annullato.",
                "error": "",
            })
        except Exception as exc:
            self.download_state.update({
                "running": False,
                "stage": "error",
                "message": f"Errore durante il download: {exc}",
                "error": str(exc),
            })

    def import_local_file(self, source_path_str: str, kind: str = "model") -> dict[str, Any]:
        """
        Importa un file locale (es. da chiavetta USB) nella cartella portable ai_locale/models o ai_locale/engine.
        Supporta file .gguf (modelli) oppure .exe/.zip (motore llama-server).
        """
        src = Path(source_path_str.strip().strip('"').strip("'"))
        if not src.exists() or not src.is_file():
            raise ValueError(f"File non trovato al percorso indicato: '{src}'.")

        if kind == "model":
            if src.suffix.lower() != ".gguf":
                raise ValueError("Il file del modello deve avere estensione .gguf.")
            dest = self.models_dir / src.name
            if src.resolve() != dest.resolve():
                shutil.copy2(src, dest)
            return {"ok": True, "kind": "model", "filename": dest.name, "path": str(dest)}
        else:
            if src.suffix.lower() == ".zip":
                with zipfile.ZipFile(src, "r") as zf:
                    zf.extractall(self.engine_dir)
                engine_bin = self.find_engine_binary()
                if not engine_bin:
                    raise ValueError("Lo ZIP importato non contiene llama-server.exe / llama-server.")
                return {"ok": True, "kind": "engine", "filename": engine_bin.name, "path": str(engine_bin)}
            else:
                dest = self.engine_dir / src.name
                if src.resolve() != dest.resolve():
                    shutil.copy2(src, dest)
                if platform.system() != "Windows":
                    dest.chmod(0o755)
                return {"ok": True, "kind": "engine", "filename": dest.name, "path": str(dest)}

    async def start_server(self, model_filename: str = "") -> dict[str, Any]:
        engine_bin = self.find_engine_binary()
        if not engine_bin:
            raise ValueError(
                "Motore IA portable (llama-server) non trovato in ai_locale/engine. "
                "Esegui prima il Passo 2 del Wizard (download o importazione)."
            )

        local_models = self.list_local_models()
        if not local_models:
            raise ValueError(
                "Nessun modello .gguf trovato in ai_locale/models. "
                "Scarica un modello consigliato o importalo da chiavetta nel Passo 2."
            )

        chosen = None
        if model_filename:
            chosen = next((m for m in local_models if m["filename"] == model_filename), None)
        if not chosen:
            chosen = local_models[0]

        # Stop any previous instance cleanly
        if self._is_process_alive():
            if self.active_model_filename == chosen["filename"] and self.server_state == "running":
                return await self.get_status()
            self.stop_server()

        threads = max(2, min(8, (os.cpu_count() or 4) - 1))
        cmd = [
            str(engine_bin),
            "--model", chosen["path"],
            "--host", self.host,
            "--port", str(self.port),
            "--ctx-size", "4096",
            "--threads", str(threads),
        ]

        self.server_state = "starting"
        self.server_error = ""
        self.active_model_filename = chosen["filename"]

        creation_flags = 0
        if platform.system() == "Windows":
            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        try:
            self.process = subprocess.Popen(
                cmd,
                cwd=str(engine_bin.parent),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                creationflags=creation_flags,
            )
        except Exception as exc:
            self.server_state = "error"
            self.server_error = str(exc)
            raise ValueError(f"Impossibile avviare llama-server: {exc}") from exc

        # Wait up to 45s for model loading and /health == 200
        deadline = time.monotonic() + 45.0
        async with httpx.AsyncClient(timeout=2.0) as client:
            while time.monotonic() < deadline:
                if not self._is_process_alive():
                    err_out = ""
                    if self.process and self.process.stderr:
                        try:
                            err_out = self.process.stderr.read().decode("utf-8", errors="ignore")[-400:]
                        except Exception:
                            pass
                    self.server_state = "error"
                    self.server_error = err_out or "Il processo llama-server si è chiuso inaspettatamente."
                    raise ValueError(f"Avvio IA Portable fallito: {self.server_error}")

                try:
                    r = await client.get(f"http://{self.host}:{self.port}/health")
                    if r.status_code == 200:
                        self.server_state = "running"
                        return await self.get_status()
                except Exception:
                    pass
                await asyncio.sleep(0.8)

        self.server_state = "starting"
        return await self.get_status()

    def stop_server(self) -> None:
        if self.process is not None:
            try:
                if self.process.poll() is None:
                    self.process.terminate()
                    try:
                        self.process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        self.process.kill()
            except Exception:
                pass
            finally:
                self.process = None
        self.server_state = "stopped"
        self.active_model_filename = ""
