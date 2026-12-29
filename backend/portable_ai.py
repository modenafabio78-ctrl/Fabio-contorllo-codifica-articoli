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

# NOTE: ggml-org/llama.cpp publishes prebuilt Windows binaries on recent prereleases (bXXXX),
# while /releases/latest may point to a source-only tag without Windows binaries!
LLAMA_CPP_RELEASES_LIST_API = "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=15"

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
            if sub in low and low.endswith(ext) and not low.startswith("cudart-"):
                return asset
    return None


def _select_engine_asset_from_releases(releases: list[dict[str, Any]], os_name: str) -> Optional[dict[str, Any]]:
    """Cerca il primo pacchetto binario compatibile scorrendo le release più recenti (incluse le build bXXXX)."""
    for rel in releases:
        assets = rel.get("assets") or []
        if not assets:
            continue
        asset = _select_engine_asset(assets, os_name)
        if asset:
            return asset
    return None


def _extract_server_and_dlls(zip_path: Path, dest_dir: Path) -> Optional[Path]:
    """Estrae llama-server(.exe) e tutte le librerie .dll/.so/.dylib dallo ZIP nella cartella engine."""
    exe_name = "llama-server.exe" if platform.system() == "Windows" else "llama-server"
    dest_dir.mkdir(parents=True, exist_ok=True)
    extracted_exe: Optional[Path] = None

    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            if member.is_dir():
                continue
            fname = Path(member.filename).name
            low = fname.lower()
            if low == exe_name or low.endswith(".dll") or low.endswith(".so") or ".so." in low or low.endswith(".dylib"):
                target = dest_dir / fname
                with zf.open(member, "r") as src_f, open(target, "wb") as dst_f:
                    shutil.copyfileobj(src_f, dst_f)
                if low == exe_name:
                    extracted_exe = target
                    if platform.system() != "Windows":
                        target.chmod(0o755)

    # Fallback: if the ZIP had an unusual structure, extract all and locate binary
    if extracted_exe is None:
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(dest_dir)
        for p in dest_dir.rglob(exe_name):
            if p.is_file():
                extracted_exe = p
                if platform.system() != "Windows":
                    p.chmod(0o755)
                break
    return extracted_exe


class PortableAIManager:
    """
    Gestisce il motore IA 100% Portable (llama-server.exe + modelli .gguf in ai_locale/),
    i download con barra di avanzamento, l'import offline da chiavetta USB, il selettore file Windows
    e l'avvio/arresto automatico.
    """

    def __init__(
        self,
        ai_root: Path | None = None,
        port: int = 1234,
        extra_models_dirs: Optional[list[Path]] = None,
    ) -> None:
        self.ai_root = ai_root or AI_ROOT_DIR
        self.engine_dir = self.ai_root / "engine"
        self.models_dir = self.ai_root / "models"
        self.extra_models_dirs: list[Path] = [Path(d) for d in (extra_models_dirs or [])]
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

    def _auto_extract_dropped_engine_zips(self) -> None:
        """Se l'utente ha copiato a mano uno ZIP di llama.cpp dentro ai_locale/ o ai_locale/engine/, lo estrae."""
        for search_dir in (self.engine_dir, self.ai_root):
            if not search_dir.exists():
                continue
            for zp in sorted(search_dir.glob("*.zip")):
                if "llama" in zp.name.lower() or search_dir == self.engine_dir:
                    try:
                        found = _extract_server_and_dlls(zp, self.engine_dir)
                        if found is not None:
                            return
                    except Exception:
                        continue

    def find_engine_binary(self) -> Optional[Path]:
        exe_name = "llama-server.exe" if platform.system() == "Windows" else "llama-server"
        direct = self.engine_dir / exe_name
        if direct.exists():
            return direct
        for search_root in (self.engine_dir, self.ai_root):
            if not search_root.exists():
                continue
            for p in search_root.rglob(exe_name):
                if p.is_file():
                    return p
        # Try auto-extracting any dropped llama*.zip in ai_locale/
        self._auto_extract_dropped_engine_zips()
        if direct.exists():
            return direct
        for p in self.engine_dir.rglob(exe_name):
            if p.is_file():
                return p
        return None

    def list_local_models(self) -> list[dict[str, Any]]:
        models: list[dict[str, Any]] = []
        seen: set[str] = set()
        search_dirs = [self.models_dir, self.ai_root, *self.extra_models_dirs]
        for search_dir in search_dirs:
            if not search_dir.exists():
                continue
            for p in sorted(search_dir.glob("*.gguf")):
                if p.is_file() and p.name not in seen:
                    seen.add(p.name)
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

        healthy = False
        if alive:
            try:
                async with httpx.AsyncClient(timeout=1.5, trust_env=False) as client:
                    r = await client.get(f"http://{self.host}:{self.port}/health")
                    if r.status_code == 200:
                        healthy = True
                        self.server_state = "running"
            except Exception:
                pass
        else:
            if self.server_state in ("running", "starting"):
                self.server_state = "stopped"

        ollama_detected = False
        ollama_models: list[str] = []
        try:
            async with httpx.AsyncClient(timeout=1.0, trust_env=False) as client:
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
            "can_native_picker": platform.system() == "Windows",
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
                    "message": "Ricerca ultima build ufficiale Windows di llama.cpp...",
                    "percent": 0.0,
                })
                async with httpx.AsyncClient(follow_redirects=True, timeout=20.0) as client:
                    rel_resp = await client.get(
                        LLAMA_CPP_RELEASES_LIST_API,
                        headers={"User-Agent": "ControlloCodificaArticoli/1.0"},
                    )
                    rel_resp.raise_for_status()
                    releases = rel_resp.json()

                asset = _select_engine_asset_from_releases(releases, platform.system())
                if not asset:
                    raise RuntimeError(
                        f"Nessun pacchetto precompilato llama.cpp trovato per {platform.system()}. "
                        "Puoi importare manualmente lo ZIP con Opzione B (Sfoglia file)."
                    )

                zip_dest = self.engine_dir / asset["name"]
                await self._stream_download(
                    url=asset["browser_download_url"],
                    dest_path=zip_dest,
                    stage="engine",
                    label=f"motore IA ({asset['name']})",
                )
                self.download_state["message"] = "Estrazione llama-server e librerie DLL..."
                if zip_dest.suffix == ".zip":
                    _extract_server_and_dlls(zip_dest, self.engine_dir)
                    zip_dest.unlink(missing_ok=True)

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

    def pick_local_file_windows(self, kind: str = "model") -> Optional[str]:
        """Apre il selettore file nativo di Windows (OpenFileDialog) e restituisce il percorso scelto."""
        if platform.system() != "Windows":
            raise ValueError("Il selettore file nativo è disponibile su Windows; inserisci il percorso a mano.")
        if kind == "model":
            flt = "Modelli IA GGUF (*.gguf)|*.gguf|Tutti i file (*.*)|*.*"
            title = "Seleziona file modello IA (.gguf)"
        else:
            flt = "Motore llama-server (*.zip;*.exe)|*.zip;*.exe|Tutti i file (*.*)|*.*"
            title = "Seleziona archivio ZIP o llama-server.exe"

        ps_script = (
            "Add-Type -AssemblyName System.Windows.Forms; "
            "$dlg = New-Object System.Windows.Forms.OpenFileDialog; "
            f"$dlg.Title = '{title}'; "
            f"$dlg.Filter = '{flt}'; "
            "$dlg.RestoreDirectory = $true; "
            "if ($dlg.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) { Write-Output $dlg.FileName }"
        )
        res = subprocess.run(
            ["powershell", "-NoProfile", "-STA", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=180,
        )
        chosen = (res.stdout or "").strip()
        return chosen or None

    def open_ai_folder(self, subfolder: str = "root") -> str:
        target = self.ai_root
        if subfolder == "models":
            target = self.models_dir
        elif subfolder == "engine":
            target = self.engine_dir
        target.mkdir(parents=True, exist_ok=True)
        if platform.system() == "Windows":
            os.startfile(str(target))  # type: ignore[attr-defined]
        elif platform.system() == "Darwin":
            subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])
        return str(target)

    def import_local_file(self, source_path_str: str, kind: str = "model") -> dict[str, Any]:
        """
        Importa un file locale (es. da Download o chiavetta USB) nella cartella portable ai_locale/.
        Se si importa llama-server.exe da una cartella già estratta, copia anche TUTTE le DLL affiancate!
        """
        src = Path(source_path_str.strip().strip('"').strip("'"))
        if not src.exists():
            raise ValueError(f"Percorso non trovato: '{src}'.")

        if kind == "model":
            if not src.is_file() or src.suffix.lower() != ".gguf":
                raise ValueError("Il file del modello deve avere estensione .gguf.")
            dest = self.models_dir / src.name
            if src.resolve() != dest.resolve():
                shutil.copy2(src, dest)
            return {"ok": True, "kind": "model", "filename": dest.name, "path": str(dest)}

        # Engine import: supports folder, .zip, or llama-server.exe (with companion DLLs!)
        exe_name = "llama-server.exe" if platform.system() == "Windows" else "llama-server"
        if src.is_dir():
            copied = 0
            found_exe: Optional[Path] = None
            for item in src.iterdir():
                if not item.is_file():
                    continue
                low = item.name.lower()
                if low == exe_name or low.endswith(".dll") or low.endswith(".so") or ".so." in low or low.endswith(".dylib"):
                    dst = self.engine_dir / item.name
                    if item.resolve() != dst.resolve():
                        shutil.copy2(item, dst)
                    copied += 1
                    if low == exe_name:
                        found_exe = dst
            if not found_exe:
                raise ValueError(f"La cartella '{src}' non contiene {exe_name}.")
            return {"ok": True, "kind": "engine", "filename": found_exe.name, "path": str(found_exe), "files_copied": copied}

        if src.suffix.lower() == ".zip":
            engine_bin = _extract_server_and_dlls(src, self.engine_dir)
            if not engine_bin:
                raise ValueError(f"Lo ZIP importato non contiene {exe_name}.")
            return {"ok": True, "kind": "engine", "filename": engine_bin.name, "path": str(engine_bin)}

        # Single executable selected: copy executable + ALL companion DLLs from the same directory!
        dest = self.engine_dir / src.name
        if src.resolve() != dest.resolve():
            shutil.copy2(src, dest)
        if platform.system() != "Windows":
            dest.chmod(0o755)

        dll_count = 0
        for sibling in src.parent.iterdir():
            if sibling.is_file():
                low = sibling.name.lower()
                if low.endswith(".dll") or low.endswith(".so") or ".so." in low or low.endswith(".dylib"):
                    dst_dll = self.engine_dir / sibling.name
                    if sibling.resolve() != dst_dll.resolve():
                        shutil.copy2(sibling, dst_dll)
                    dll_count += 1

        return {
            "ok": True,
            "kind": "engine",
            "filename": dest.name,
            "path": str(dest),
            "dlls_copied": dll_count,
        }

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
                "Scarica un modello consigliato o importalo da chiavetta/Download nel Passo 2."
            )

        chosen = None
        if model_filename:
            chosen = next((m for m in local_models if m["filename"] == model_filename), None)
        if not chosen:
            chosen = local_models[0]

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
            "--ctx-size", "2048",
            "--threads", str(threads),
        ]

        self.server_state = "starting"
        self.server_error = ""
        self.active_model_filename = chosen["filename"]

        creation_flags = 0
        if platform.system() == "Windows":
            creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        # IMPORTANT: Never use stderr=subprocess.PIPE without continuously draining it!
        # On Windows, llama-server writes >4 KB of startup logs to stderr, filling the OS pipe
        # buffer and permanently deadlocking the process. Always redirect to a log file instead.
        log_path = self.ai_root / "llama_server.log"
        self.ai_root.mkdir(parents=True, exist_ok=True)
        self._log_file_handle = open(log_path, "wb")

        try:
            self.process = subprocess.Popen(
                cmd,
                cwd=str(engine_bin.parent),
                stdout=self._log_file_handle,
                stderr=subprocess.STDOUT,
                creationflags=creation_flags,
            )
        except Exception as exc:
            try:
                self._log_file_handle.close()
            except Exception:
                pass
            self.server_state = "error"
            self.server_error = str(exc)
            raise ValueError(f"Impossibile avviare llama-server: {exc}") from exc

        # Wait up to 90s for large 7B models to load into RAM on slower office disks
        deadline = time.monotonic() + 90.0
        async with httpx.AsyncClient(timeout=2.0, trust_env=False) as client:
            while time.monotonic() < deadline:
                if not self._is_process_alive():
                    err_out = ""
                    try:
                        if log_path.exists():
                            err_out = log_path.read_text(encoding="utf-8", errors="ignore")[-500:].strip()
                    except Exception:
                        pass
                    self.server_state = "error"
                    self.server_error = err_out or (
                        "Il processo llama-server si è chiuso inaspettatamente "
                        "(verifica che tutte le .dll di llama.cpp siano presenti in ai_locale/engine)."
                    )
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
        fh = getattr(self, "_log_file_handle", None)
        if fh is not None:
            try:
                fh.close()
            except Exception:
                pass
            self._log_file_handle = None
        self.server_state = "stopped"
        self.active_model_filename = ""
