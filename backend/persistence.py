from __future__ import annotations

import gzip
import json
import os
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from backend.models import (
    AnalysisConfig,
    CompanyDatasetSummary,
    DuplicateCluster,
    MaterialRecord,
)

APP_DIR_NAME = "ControlloCodificaArticoli"
SESSION_FILENAME = "sessione_corrente.json.gz"
CUSTOM_DICTIONARY_FILENAME = "domain_dictionary_custom.json"
SCHEMA_VERSION = 1


def get_default_data_dir() -> Path:
    """
    Restituisce la cartella dati locale persistente dell'utente.
    Su Windows usa %LOCALAPPDATA%\\ControlloCodificaArticoli così i dati salvati
    sopravvivono sia ai riavvii sia all'estrazione di nuovi pacchetti ZIP aggiornati.
    """
    env_override = os.environ.get("CODIFICA_DATA_DIR", "").strip()
    if env_override:
        return Path(env_override).expanduser()

    sys_name = platform.system()
    if sys_name == "Windows":
        local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app_data:
            return Path(local_app_data) / APP_DIR_NAME
        return Path.home() / "AppData" / "Local" / APP_DIR_NAME

    if sys_name == "Darwin":
        return Path.home() / "Library" / "Application Support" / APP_DIR_NAME

    xdg_data = os.environ.get("XDG_DATA_HOME", "").strip()
    if xdg_data:
        return Path(xdg_data) / APP_DIR_NAME
    return Path.home() / ".local" / "share" / APP_DIR_NAME


def is_running_under_pytest() -> bool:
    return "pytest" in sys.modules or bool(os.environ.get("PYTEST_CURRENT_TEST"))


class SessionStore:
    """Gestisce il salvataggio atomico locale e il backup/ripristino della sessione."""

    def __init__(self, data_dir: Optional[Path] = None, enabled: bool = True) -> None:
        self.enabled = enabled
        self.data_dir = Path(data_dir) if data_dir is not None else get_default_data_dir()
        self.session_path = self.data_dir / SESSION_FILENAME
        self.custom_dict_path = self.data_dir / CUSTOM_DICTIONARY_FILENAME
        self.shared_models_dir = self.data_dir / "models"
        self.last_saved_at: Optional[str] = None
        self.last_error: str = ""
        self.restored_on_startup: bool = False

        if self.enabled:
            try:
                self.data_dir.mkdir(parents=True, exist_ok=True)
            except Exception as exc:
                self.last_error = f"Impossibile creare la cartella dati locale: {exc}"

    def build_payload(
        self,
        companies: dict[str, CompanyDatasetSummary],
        company_materials: dict[str, list[MaterialRecord]],
        priority_order: list[str],
        last_config: AnalysisConfig,
        clusters: list[DuplicateCluster],
        last_stats: dict[str, Any],
    ) -> dict[str, Any]:
        now_iso = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
        total_materials = sum(len(v) for v in company_materials.values())
        return {
            "schema_version": SCHEMA_VERSION,
            "saved_at": now_iso,
            "meta": {
                "companies_count": len(companies),
                "materials_count": total_materials,
                "clusters_count": len(clusters),
            },
            "priority_order": list(priority_order),
            "last_config": last_config.model_dump(mode="json"),
            "companies": {
                cid: comp.model_dump(mode="json")
                for cid, comp in companies.items()
            },
            "company_materials": {
                cid: [m.model_dump(mode="json") for m in mats]
                for cid, mats in company_materials.items()
            },
            "clusters": [cl.model_dump(mode="json") for cl in clusters],
            "last_stats": last_stats or {},
        }

    def serialize_payload_gz(self, payload: dict[str, Any]) -> bytes:
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")
        return gzip.compress(raw, compresslevel=4)

    def parse_bytes(self, raw_bytes: bytes) -> dict[str, Any]:
        """Accetta sia file .json.gz compressi sia file .json in chiaro."""
        if not raw_bytes:
            raise ValueError("File sessione vuoto.")
        data_bytes = raw_bytes
        if raw_bytes[:2] == b"\x1f\x8b":
            try:
                data_bytes = gzip.decompress(raw_bytes)
            except Exception as exc:
                raise ValueError(f"File sessione compresso non valido o danneggiato: {exc}") from exc
        try:
            payload = json.loads(data_bytes.decode("utf-8"))
        except Exception as exc:
            raise ValueError(f"Formato JSON della sessione non valido: {exc}") from exc

        if not isinstance(payload, dict) or "companies" not in payload or "company_materials" not in payload:
            raise ValueError("Il file selezionato non è un backup valido di Controllo Codifica Articoli.")
        return self._validate_payload(payload)

    def _validate_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        companies_raw = payload.get("companies") or {}
        materials_raw = payload.get("company_materials") or {}
        clusters_raw = payload.get("clusters") or []
        priority_raw = payload.get("priority_order") or ["A.", "11", "I", "W"]
        config_raw = payload.get("last_config") or {}
        last_stats = payload.get("last_stats") or {}

        companies: dict[str, CompanyDatasetSummary] = {}
        for cid, cdata in companies_raw.items():
            companies[str(cid)] = CompanyDatasetSummary.model_validate(cdata)

        company_materials: dict[str, list[MaterialRecord]] = {}
        for cid, mlist in materials_raw.items():
            if str(cid) not in companies:
                continue
            company_materials[str(cid)] = [MaterialRecord.model_validate(m) for m in (mlist or [])]

        priority_order = [str(p).strip() for p in priority_raw if str(p).strip()]
        if not priority_order:
            priority_order = ["A.", "11", "I", "W"]

        try:
            last_config = AnalysisConfig.model_validate(config_raw)
        except Exception:
            last_config = AnalysisConfig(priority_order=list(priority_order))

        clusters: list[DuplicateCluster] = []
        for cl_data in clusters_raw:
            try:
                clusters.append(DuplicateCluster.model_validate(cl_data))
            except Exception:
                continue

        return {
            "saved_at": payload.get("saved_at"),
            "companies": companies,
            "company_materials": company_materials,
            "priority_order": priority_order,
            "last_config": last_config,
            "clusters": clusters,
            "last_stats": last_stats if isinstance(last_stats, dict) else {},
        }

    def save(
        self,
        companies: dict[str, CompanyDatasetSummary],
        company_materials: dict[str, list[MaterialRecord]],
        priority_order: list[str],
        last_config: AnalysisConfig,
        clusters: list[DuplicateCluster],
        last_stats: dict[str, Any],
    ) -> bool:
        if not self.enabled:
            return False
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            payload = self.build_payload(
                companies=companies,
                company_materials=company_materials,
                priority_order=priority_order,
                last_config=last_config,
                clusters=clusters,
                last_stats=last_stats,
            )
            gz_bytes = self.serialize_payload_gz(payload)
            tmp_path = self.session_path.with_suffix(".tmp")
            with open(tmp_path, "wb") as f:
                f.write(gz_bytes)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, self.session_path)
            self.last_saved_at = payload["saved_at"]
            self.last_error = ""
            return True
        except Exception as exc:
            self.last_error = f"Errore salvataggio automatico sessione: {exc}"
            return False

    def load(self) -> Optional[dict[str, Any]]:
        if not self.enabled or not self.session_path.exists():
            return None
        try:
            raw_bytes = self.session_path.read_bytes()
            restored = self.parse_bytes(raw_bytes)
            self.last_saved_at = restored.get("saved_at")
            self.last_error = ""
            return restored
        except Exception as exc:
            self.last_error = f"Sessione precedente non leggibile ({exc})"
            return None

    def clear(self) -> None:
        self.last_saved_at = None
        self.restored_on_startup = False
        if not self.enabled:
            return
        try:
            if self.session_path.exists():
                self.session_path.unlink()
            self.last_error = ""
        except Exception as exc:
            self.last_error = f"Impossibile rimuovere file sessione: {exc}"

    def get_info(self) -> dict[str, Any]:
        exists = self.enabled and self.session_path.exists()
        size_kb = round(self.session_path.stat().st_size / 1024.0, 1) if exists else 0.0
        return {
            "enabled": self.enabled,
            "has_saved_file": exists,
            "data_dir": str(self.data_dir),
            "session_file": str(self.session_path),
            "shared_models_dir": str(self.shared_models_dir),
            "saved_at": self.last_saved_at,
            "file_size_kb": size_kb,
            "restored_on_startup": self.restored_on_startup,
            "last_error": self.last_error,
        }
