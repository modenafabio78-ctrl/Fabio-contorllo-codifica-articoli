from __future__ import annotations

from pathlib import Path
import pytest

from backend.deduplicator import DeduplicationEngine
from backend.domain_engine import DomainEngine
from backend.excel_parser import parse_company_pair
from backend.models import AnalysisConfig

UPLOAD_DIR = Path("/home/antigravity/upload/1c98d028-3134-4cc1-8b69-279e7ab758d4")
CARTEL1 = UPLOAD_DIR / "Cartel1.xlsx"
CARTEL2 = UPLOAD_DIR / "Cartel_2.xlsx"


@pytest.mark.skipif(not (CARTEL1.exists() and CARTEL2.exists()), reason="Sample uploaded Excel files not present")
@pytest.mark.anyio
async def test_parse_real_uploaded_sap_files_no_false_duplicates() -> None:
    eng = DomainEngine()
    summary, materials = parse_company_pair(
        company_id="comp-real",
        company_name="Azienda I (File Caricati)",
        company_prefix="",
        priority=3,
        anagrafica_bytes=CARTEL1.read_bytes(),
        anagrafica_filename=CARTEL1.name,
        info_bytes=CARTEL2.read_bytes(),
        info_filename=CARTEL2.name,
        known_prefixes=["A.", "11", "I", "W"],
        domain_engine=eng,
        include_orphans=True,
    )

    assert summary.prefix == "I"
    assert summary.materials_count == 3  # 2 from Cartel1 + 1 orphan from Cartel_2
    assert summary.info_records_count == 3
    assert summary.orphan_info_count == 1

    by_code = {m.materiale: m for m in materials}
    assert by_code["I1000550000002"].descr_materiale == "SERBATOIO VASO ESPANSIONE 8 LT"
    assert by_code["I1000550000002"].info_records[0].fornitore_code == "1061343"
    assert by_code["I1000550000002"].info_records[0].codice_mat_fornitore_norm == "550000037"

    assert by_code["I1000550000001"].has_anagrafica is False
    assert by_code["I1000550000001"].descr_materiale == "TANK GRUNDFOS 230 LT"
    assert by_code["I1000550000001"].info_records[0].fornitore_code == "1012938"

    # Run deduplicator on these 3 real items:
    # - 8 LT vs 5 LT must NOT merge!
    # - Grundfos (1012938 + 550000037) vs Va.Po.Ru.Sa (1061343 + 550000037) must NOT trigger math certainty!
    dedup = DeduplicationEngine(eng)
    clusters, stats = await dedup.analyze(materials, [summary], AnalysisConfig())
    assert stats["math_pairs"] == 0
    assert len(clusters) == 0
