from __future__ import annotations

from pathlib import Path
import zipfile
from fastapi.testclient import TestClient

from backend.app import app, state
from backend.portable_ai import (
    PortableAIManager,
    _select_engine_asset,
    _select_engine_asset_from_releases,
    detect_hardware,
)

client = TestClient(app)


def test_hardware_detection_and_recommendation() -> None:
    hw = detect_hardware()
    assert hw["ram_gb"] > 0
    assert hw["cpu_cores"] >= 1
    assert hw["recommended_model_id"] in {"qwen2.5-1.5b", "qwen2.5-3b", "qwen2.5-7b"}
    assert hw["recommendation_reason"]


def test_select_windows_engine_asset_skips_empty_release() -> None:
    releases = [
        {"tag_name": "v1.2.0", "assets": []},
        {
            "tag_name": "b13665",
            "prerelease": True,
            "assets": [
                {"name": "cudart-llama-bin-win-cuda-12.4-x64.zip", "browser_download_url": "https://example/cudart.zip"},
                {"name": "llama-b13665-bin-macos-arm64.zip", "browser_download_url": "https://example/mac.zip"},
                {"name": "llama-b13665-bin-win-cpu-x64.zip", "browser_download_url": "https://example/win.zip"},
            ],
        },
    ]
    chosen = _select_engine_asset_from_releases(releases, "Windows")
    assert chosen is not None
    assert chosen["name"] == "llama-b13665-bin-win-cpu-x64.zip"


def test_import_engine_copies_companion_dlls_and_auto_extracts_zip(tmp_path: Path) -> None:
    import platform

    exe_name = "llama-server.exe" if platform.system() == "Windows" else "llama-server"
    mgr = PortableAIManager(ai_root=tmp_path / "ai_locale")

    # 1. Importing a single executable from Downloads copies companion .dll files too!
    dl_dir = tmp_path / "downloads_extracted"
    dl_dir.mkdir()
    exe_file = dl_dir / exe_name
    exe_file.write_bytes(b"FAKE_EXE")
    (dl_dir / "llama.dll").write_bytes(b"FAKE_DLL_1")
    (dl_dir / "ggml.dll").write_bytes(b"FAKE_DLL_2")

    res = mgr.import_local_file(str(exe_file), kind="engine")
    assert res["ok"] is True
    assert res["dlls_copied"] == 2
    assert (mgr.engine_dir / "llama.dll").exists()
    assert (mgr.engine_dir / "ggml.dll").exists()

    # 2. Dropping a llama*.zip directly into ai_locale/ auto-extracts on find_engine_binary()!
    mgr2 = PortableAIManager(ai_root=tmp_path / "ai_locale_2")
    zp = mgr2.ai_root / "llama-b13665-bin-cpu-x64.zip"
    with zipfile.ZipFile(zp, "w") as zf:
        zf.writestr(f"build/bin/{exe_name}", b"ZIP_EXE")
        zf.writestr("build/bin/llama.dll", b"ZIP_DLL")

    found = mgr2.find_engine_binary()
    assert found is not None
    assert found.name == exe_name
    assert (mgr2.engine_dir / "llama.dll").exists()


def test_portable_ai_status_import_and_self_test(tmp_path: Path, monkeypatch) -> None:
    # Isolate portable_ai directory to tmp_path during test
    mgr = PortableAIManager(ai_root=tmp_path / "ai_locale")
    monkeypatch.setattr(state, "portable_ai", mgr)

    r_st = client.get("/api/portable-ai/status")
    assert r_st.status_code == 200
    st = r_st.json()
    assert st["engine_installed"] is False
    assert st["local_models"] == []
    assert len(st["curated_models"]) == 3
    assert st["hardware"]["ram_gb"] > 0

    # Test offline USB import of a dummy .gguf model file
    usb_model = tmp_path / "qwen2.5-3b-test.gguf"
    usb_model.write_bytes(b"GGUF_TEST_BYTES")

    r_imp = client.post("/api/portable-ai/import-local", json={
        "source_path": str(usb_model),
        "kind": "model",
    })
    assert r_imp.status_code == 200
    assert r_imp.json()["ok"] is True
    assert len(r_imp.json()["status"]["local_models"]) == 1
    assert r_imp.json()["status"]["local_models"][0]["filename"] == "qwen2.5-3b-test.gguf"

    # Reject non-.gguf model import
    bad_file = tmp_path / "readme.txt"
    bad_file.write_text("not a model", encoding="utf-8")
    r_bad = client.post("/api/portable-ai/import-local", json={
        "source_path": str(bad_file),
        "kind": "model",
    })
    assert r_bad.status_code == 400

    # Test guided Clamp DN50 vs 2" self-test with mocked local LLM reply
    async def fake_eval(a, b, cfg):
        return {
            "is_duplicate": True,
            "confidence": 97,
            "reason": "Stesso raccordo portagomma Clamp: 2\" corrisponde a DN50 e 1.4404 a AISI 316L.",
            "differences": "Nessuna differenza sostanziale",
        }

    monkeypatch.setattr(state.ai_client, "evaluate_pair", fake_eval)
    r_test = client.post("/api/portable-ai/self-test", json={
        "provider": "openai_compatible",
        "base_url": "http://127.0.0.1:1234/v1",
        "model": "qwen2.5-3b-test.gguf",
        "strict_local_only": True,
    })
    assert r_test.status_code == 200
    body = r_test.json()
    assert body["ok"] is True
    assert body["verdict"]["is_duplicate"] is True
    assert body["verdict"]["confidence"] == 97
