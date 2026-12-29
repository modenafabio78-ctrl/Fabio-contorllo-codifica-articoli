from __future__ import annotations

import asyncio
import gzip
import json
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app import app, state as global_state
from backend.demo_data import generate_demo_company_pairs
from backend.excel_parser import parse_company_pair
from backend.models import AnalysisConfig
from backend.portable_ai import PortableAIManager
from backend.state import AppState


def test_auto_save_and_full_restart_restoration(tmp_path: Path) -> None:
    """Verifica che aziende, articoli, priorità, configurazione, cluster e decisioni sopravvivano al riavvio."""
    st1 = AppState(persistence_dir=tmp_path, auto_persist=True)
    assert st1.get_persistence_info()["has_saved_file"] is False

    # Carica 4 aziende demo
    for pair in generate_demo_company_pairs():
        cid = st1.new_company_id()
        summary, mats = parse_company_pair(
            company_id=cid,
            company_name=pair["name"],
            company_prefix=pair["prefix"],
            priority=pair["priority"],
            anagrafica_bytes=pair["anag_bytes"],
            anagrafica_filename=pair["anag_name"],
            info_bytes=pair["info_bytes"],
            info_filename=pair["info_name"],
            known_prefixes=st1.priority_order,
            domain_engine=st1.domain_engine,
            include_orphans=True,
        )
        st1.add_company(summary, mats, persist=False)

    st1.priority_order = ["11", "A.", "I", "W"]
    cfg = AnalysisConfig(
        priority_order=list(st1.priority_order),
        technical_threshold=74.0,
        supplier_code_mismatch_mode="block_any_diff_code",
    )
    st1.last_config = cfg

    clusters, stats = asyncio.run(
        st1.dedup_engine.analyze(
            materials=st1.all_materials(),
            companies=list(st1.companies.values()),
            config=cfg,
        )
    )
    assert len(clusters) >= 6
    # Modifica manuale di un cluster (approvazione + master override)
    clusters[0].status = "approved"
    clusters[0].manual_master_override = True
    chosen_cid = clusters[0].cluster_id
    chosen_master = clusters[0].master_uid

    st1.clusters = clusters
    st1.last_stats = stats
    assert st1.save_session() is True

    info1 = st1.get_persistence_info()
    assert info1["has_saved_file"] is True
    assert info1["saved_at"] is not None
    assert info1["file_size_kb"] > 0

    # Simula spegnimento completo + avvio da nuova cartella ZIP aggiornata (stessa persistence_dir)
    st2 = AppState(persistence_dir=tmp_path, auto_persist=True)
    info2 = st2.get_persistence_info()
    assert info2["restored_on_startup"] is True
    assert len(st2.companies) == 4
    assert len(st2.all_materials()) == len(st1.all_materials())
    assert st2.priority_order == ["11", "A.", "I", "W"]
    assert st2.last_config.technical_threshold == 74.0
    assert st2.last_config.supplier_code_mismatch_mode == "block_any_diff_code"
    assert len(st2.clusters) == len(clusters)

    restored_cl = next(c for c in st2.clusters if c.cluster_id == chosen_cid)
    assert restored_cl.status == "approved"
    assert restored_cl.manual_master_override is True
    assert restored_cl.master_uid == chosen_master

    # Reset cancella il file su disco
    st2.clear_all()
    assert st2.get_persistence_info()["has_saved_file"] is False
    st3 = AppState(persistence_dir=tmp_path, auto_persist=True)
    assert len(st3.companies) == 0
    assert len(st3.clusters) == 0


def test_custom_dictionary_persists_across_restarts(tmp_path: Path) -> None:
    """Verifica che le abbreviazioni personalizzate nel dizionario sopravvivano a riavvii e aggiornamenti."""
    st1 = AppState(persistence_dir=tmp_path, auto_persist=True)
    d = dict(st1.domain_engine.dictionary)
    d["abbreviations"] = dict(d.get("abbreviations", {}))
    d["abbreviations"]["racc_custom_fabio"] = "raccordo speciale"
    st1.domain_engine.save_dictionary(d)

    st2 = AppState(persistence_dir=tmp_path, auto_persist=True)
    assert st2.domain_engine.abbreviations.get("racc_custom_fabio") == "raccordo speciale"


def test_corrupt_session_file_recovers_gracefully(tmp_path: Path) -> None:
    """Se il file di sessione è corrotto, l'app si avvia comunque pulita senza andare in crash."""
    bad_file = tmp_path / "sessione_corrente.json.gz"
    bad_file.write_bytes(b"not valid gzip or json")

    st = AppState(persistence_dir=tmp_path, auto_persist=True)
    assert len(st.companies) == 0
    assert len(st.clusters) == 0
    assert st.get_persistence_info()["last_error"] != ""


def test_session_export_and_import_api_roundtrip(tmp_path: Path) -> None:
    """Verifica /api/session/export e /api/session/import sia con .json.gz sia con .json in chiaro."""
    client = TestClient(app)

    r_demo = client.post("/api/companies/load-demo")
    assert r_demo.status_code == 200
    r_an = client.post("/api/analyze", json={"priority_order": ["A.", "11", "I", "W"]})
    assert r_an.status_code == 200
    orig_clusters = len(r_an.json()["clusters"])
    assert orig_clusters >= 6

    # Export backup .codifica.json.gz
    r_exp = client.get("/api/session/export")
    assert r_exp.status_code == 200
    gz_bytes = r_exp.content
    assert gz_bytes[:2] == b"\x1f\x8b"

    # Reset completo
    assert client.post("/api/reset").status_code == 200
    assert len(client.get("/api/overview").json()["companies"]) == 0

    # Import backup .codifica.json.gz
    r_imp = client.post(
        "/api/session/import",
        files={"session_file": ("backup.codifica.json.gz", gz_bytes, "application/gzip")},
    )
    assert r_imp.status_code == 200
    ov = r_imp.json()["overview"]
    assert len(ov["companies"]) == 4
    assert ov["summary"]["clusters_total"] == orig_clusters

    # Verifica compatibilità anche con file .json non compresso
    plain_json = gzip.decompress(gz_bytes)
    assert isinstance(json.loads(plain_json.decode("utf-8")), dict)
    assert client.post("/api/reset").status_code == 200
    r_imp_plain = client.post(
        "/api/session/import",
        files={"session_file": ("backup.json", plain_json, "application/json")},
    )
    assert r_imp_plain.status_code == 200
    assert r_imp_plain.json()["overview"]["summary"]["clusters_total"] == orig_clusters

    # Verifica errore pulito su file non valido
    r_bad = client.post(
        "/api/session/import",
        files={"session_file": ("bad.json", b'{"foo":"bar"}', "application/json")},
    )
    assert r_bad.status_code == 400


def test_portable_ai_discovers_shared_models_dir(tmp_path: Path) -> None:
    """Verifica che i modelli .gguf messi nella cartella dati condivisa vengano rilevati anche dopo un aggiornamento ZIP."""
    ai_root = tmp_path / "zip_v2" / "ai_locale"
    shared_models = tmp_path / "appdata" / "models"
    shared_models.mkdir(parents=True, exist_ok=True)
    shared_gguf = shared_models / "qwen2.5-3b-instruct-q4_k_m.gguf"
    shared_gguf.write_bytes(b"GGUF-FAKE-SHARED-MODEL")

    mgr = PortableAIManager(ai_root=ai_root, extra_models_dirs=[shared_models])
    models = mgr.list_local_models()
    assert len(models) == 1
    assert models[0]["filename"] == "qwen2.5-3b-instruct-q4_k_m.gguf"
    assert Path(models[0]["path"]) == shared_gguf
