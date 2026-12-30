from __future__ import annotations

import io
import openpyxl
from fastapi.testclient import TestClient

from backend.app import app, state

client = TestClient(app)


def test_end_to_end_demo_priority_review_and_export() -> None:
    # 1. Load 4-company demo dataset (A., 11, I, W)
    r_demo = client.post("/api/companies/load-demo")
    assert r_demo.status_code == 200
    overview = r_demo.json()["overview"]
    assert len(overview["companies"]) == 4
    assert overview["priority_order"] == ["A.", "11", "I", "W"]

    # 2. Run deduplication analysis
    r_an = client.post("/api/analyze", json={
        "priority_order": ["A.", "11", "I", "W"],
        "enable_math_supplier": True,
        "enable_same_code_no_prefix": False,
        "enable_technical_matching": True,
        "technical_threshold": 72.0,
        "auto_approve_math": True,
        "include_within_same_company": True,
    })
    assert r_an.status_code == 200
    data = r_an.json()
    clusters = data["clusters"]
    assert len(clusters) >= 8

    # Helper to find cluster containing a specific Materiale code
    def find_cluster(code: str) -> dict:
        for c in clusters:
            if any(m["materiale"] == code for m in c["members"]):
                return c
        raise AssertionError(f"Cluster non trovato per {code}")

    # Check 4-company Clamp Portagomma DN50 / 2" cluster: A. MUST win!
    cl_clamp = find_cluster("A.100055000010")
    clamp_codes = {m["materiale"] for m in cl_clamp["members"]}
    assert {"A.100055000010", "11100055000088", "I1000550000310", "W1000550000901"} <= clamp_codes
    master_clamp = next(m for m in cl_clamp["members"] if m["is_master"])
    assert master_clamp["materiale"] == "A.100055000010"

    # Check DIN 11851 DN40 cluster (11, I, W — not in A.): 11 MUST win!
    cl_din = find_cluster("11100055000090")
    din_codes = {m["materiale"] for m in cl_din["members"]}
    assert {"11100055000090", "I1000550000320", "W1000550000905"} <= din_codes
    master_din = next(m for m in cl_din["members"] if m["is_master"])
    assert master_din["materiale"] == "11100055000090"

    # Check GAS Manicotto 3/4" cluster (I vs W): I MUST win!
    cl_gas = find_cluster("I1000550000330")
    gas_codes = {m["materiale"] for m in cl_gas["members"]}
    assert {"I1000550000330", "W1000550000902"} <= gas_codes
    master_gas = next(m for m in cl_gas["members"] if m["is_master"])
    assert master_gas["materiale"] == "I1000550000330"

    # Check Mathematical Certainty (100%) on Nipplo GAS 1/2" (11 vs W, same supplier+code)
    cl_nip = find_cluster("11100055000099")
    assert cl_nip["match_level"] == "math_certainty"
    assert cl_nip["status"] == "auto_approved"
    assert cl_nip["confidence"] == 100.0

    # Check FALSE POSITIVE TRAPS were NOT merged:
    # 1) 8 LT vs 5 LT
    cl_vaso = find_cluster("A.100055000002")
    vaso_codes = {m["materiale"] for m in cl_vaso["members"]}
    assert "I1000550000002" in vaso_codes  # 8 LT same supplier+code -> merged
    assert "W1000550000904" in vaso_codes  # 8 LITRI -> merged
    assert "I1000550000003" not in vaso_codes  # 5 LT -> NOT merged!
    assert "I1000550000001" not in vaso_codes  # Grundfos 230 LT -> NOT merged!

    # 2) Curva 90° 316L vs 304 vs 45°
    cl_curva = find_cluster("A.100055000030")
    curva_codes = {m["materiale"] for m in cl_curva["members"]}
    assert "I1000550000340" in curva_codes  # GOMITO 90° TC 1" 316L -> merged!
    assert "A.100055000031" not in curva_codes  # AISI 304 -> NOT merged!
    assert "W1000550000906" not in curva_codes  # 45° -> NOT merged!

    # 3) Guarnizione EPDM vs PTFE
    cl_epdm = find_cluster("A.100055000020")
    epdm_codes = {m["materiale"] for m in cl_epdm["members"]}
    assert "11100055000092" in epdm_codes  # GUARN. TC 2" EPDM -> merged!
    assert "A.100055000021" not in epdm_codes  # PTFE -> NOT merged!

    # 3. Test dynamic priority change (put W first -> W becomes Master!)
    r_prio = client.put("/api/priority-order", json={"priority_order": ["W", "I", "11", "A."]})
    assert r_prio.status_code == 200
    r_cl_after = client.get("/api/clusters").json()["clusters"]
    cl_gas_after = next(c for c in r_cl_after if any(m["materiale"] == "W1000550000902" for m in c["members"]))
    master_after = next(m for m in cl_gas_after["members"] if m["is_master"])
    assert master_after["materiale"] == "W1000550000902"

    # Restore default priority order A. > 11 > I > W
    client.put("/api/priority-order", json={"priority_order": ["A.", "11", "I", "W"]})

    # 4. Verify /api/unified-table BEFORE bulk approval (has Green, Orange AND Red rows!)
    r_uni = client.get("/api/unified-table")
    assert r_uni.status_code == 200
    uni = r_uni.json()
    assert uni["counts"]["green"] >= 3
    assert uni["counts"]["orange"] >= 2
    assert uni["counts"]["red"] >= 3
    assert uni["max_clones"] >= 3

    # Verify strict priority ordering (A. -> 11 -> I -> W)
    ranks = [row["priority_rank"] for row in uni["rows"]]
    assert ranks == sorted(ranks)

    # Check A.100055000010 is RED with 3 aligned clones in order 11, I, W
    row_clamp = next(r for r in uni["rows"] if r["materiale"] == "A.100055000010")
    assert row_clamp["traffic_light"] == "red"
    assert row_clamp["traffic_label"] == "CLONE SICURO"
    assert [c["prefix"] for c in row_clamp["clones"]] == ["11", "I", "W"]
    assert row_clamp["clones"][0]["status_color"] == "red"  # 11 is math certainty

    # Check A.100055000030 (Curva 90° 316L) is ORANGE (possible clone, not math certainty)
    row_curva = next(r for r in uni["rows"] if r["materiale"] == "A.100055000030")
    assert row_curva["traffic_light"] == "orange"
    assert row_curva["traffic_label"] == "POSSIBILE CLONE"
    assert [c["materiale"] for c in row_curva["clones"]] == ["I1000550000340"]

    # Check I1000550000003 (5 LT) is GREEN (no clone!)
    row_5lt = next(r for r in uni["rows"] if r["materiale"] == "I1000550000003")
    assert row_5lt["traffic_light"] == "green"
    assert row_5lt["traffic_label"] == "NESSUN CLONE"
    assert row_5lt["clones"] == []

    # Check multi-filters on /api/unified-table
    r_uni_filt = client.get("/api/unified-table?traffic_light=red&standard=CLAMP&prefix=A.")
    assert r_uni_filt.status_code == 200
    filt_rows = r_uni_filt.json()["rows"]
    assert len(filt_rows) >= 1
    assert all(r["traffic_light"] == "red" and r["prefix"] == "A." and "CLAMP" in r["standards"] for r in filt_rows)

    # 5. Export Excel BEFORE approving all so Green, Orange and Red rows all appear in Tabella_Unificata
    r_exp_mixed = client.get("/api/export/excel")
    assert r_exp_mixed.status_code == 200
    wb_mixed = openpyxl.load_workbook(io.BytesIO(r_exp_mixed.content))
    assert wb_mixed.sheetnames == [
        "Tabella_Unificata",
        "Riepilogo",
        "Anagrafica_Pulita",
        "Mappatura_Doppioni",
        "Record_Info_Unificati",
        "Da_Verificare",
    ]
    ws_uni = wb_mixed["Tabella_Unificata"]
    assert "TabellaUnificata" in ws_uni.tables
    headers = [ws_uni.cell(1, c).value for c in range(1, ws_uni.max_column + 1)]
    assert "Stato_Clone" in headers
    assert "Clone_1_Codice" in headers
    assert "Clone_2_Codice" in headers
    assert "Clone_3_Codice" in headers
    col_mat = headers.index("Materiale") + 1
    col_c1 = headers.index("Clone_1_Codice") + 1
    col_c2 = headers.index("Clone_2_Codice") + 1
    col_c3 = headers.index("Clone_3_Codice") + 1
    # Verify A.100055000010 row has red fill and all 3 clones aligned on the right
    found_clamp_row = None
    for r_i in range(2, ws_uni.max_row + 1):
        if ws_uni.cell(r_i, col_mat).value == "A.100055000010":
            found_clamp_row = r_i
            break
    assert found_clamp_row is not None
    assert ws_uni.cell(found_clamp_row, 1).value == "CLONE SICURO"
    assert ws_uni.cell(found_clamp_row, col_mat).fill.start_color.rgb.endswith("FEE2E2")
    assert ws_uni.cell(found_clamp_row, col_c1).value == "11100055000088"
    assert ws_uni.cell(found_clamp_row, col_c2).value == "I1000550000310"
    assert ws_uni.cell(found_clamp_row, col_c3).value == "W1000550000901"

    # 6. Bulk approve high confidence clusters & verify Mappatura_Doppioni export
    r_bulk = client.post("/api/clusters/bulk-decision", json={"action": "approve_high_confidence", "min_confidence": 80.0})
    assert r_bulk.status_code == 200

    r_exp = client.get("/api/export/excel")
    assert r_exp.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(r_exp.content))
    ws_map = wb["Mappatura_Doppioni"]
    assert ws_map.max_row >= 6  # Header + approved duplicate mappings


def test_category_filter_clamp_only() -> None:
    client.post("/api/companies/load-demo")
    r_an = client.post("/api/analyze", json={
        "priority_order": ["A.", "11", "I", "W"],
        "filter_categories": ["raccorderia_clamp"],
        "enable_math_supplier": True,
        "enable_technical_matching": True,
    })
    assert r_an.status_code == 200
    clusters = r_an.json()["clusters"]
    assert len(clusters) >= 2
    assert all(c["category_id"] == "raccorderia_clamp" for c in clusters)
    state.clear_all()


def test_single_cluster_local_ai_verification(monkeypatch) -> None:
    client.post("/api/companies/load-demo")
    r_an = client.post("/api/analyze", json={
        "priority_order": ["A.", "11", "I", "W"],
        "enable_math_supplier": True,
        "enable_technical_matching": True,
    })
    assert r_an.status_code == 200
    # Pick a non-math cluster (e.g. GAS Manicotto 3/4")
    clusters = r_an.json()["clusters"]
    target = next(c for c in clusters if c["match_level"] != "math_certainty")

    async def fake_eval(a, b, cfg):
        return {
            "is_duplicate": True,
            "confidence": 96,
            "reason": "Stesso raccordo: G3/4 BSP equivale a 3/4\" GAS e FEMM./FEMM. equivale a F/F.",
            "differences": "Nessuna differenza sostanziale",
        }

    monkeypatch.setattr(state.ai_client, "evaluate_pair", fake_eval)

    r_ai = client.post(f"/api/clusters/{target['cluster_id']}/verify-ai", json={
        "enabled": True,
        "provider": "ollama",
        "base_url": "http://localhost:11434",
        "model": "qwen2.5:7b",
        "strict_local_only": True,
    })
    assert r_ai.status_code == 200
    updated = r_ai.json()["cluster"]
    assert updated["ai_checked"] is True
    assert updated["match_level"] == "ai_confirmed"
    assert updated["confidence"] == 96.0
    assert "G3/4 BSP" in (updated["ai_summary"] or "")
    state.clear_all()


def test_step4_pagination_filtered_counts_and_filtered_excel_export() -> None:
    client.post("/api/companies/load-demo")
    client.post("/api/analyze", json={
        "priority_order": ["A.", "11", "I", "W"],
        "enable_math_supplier": True,
        "enable_technical_matching": True,
    })

    # Pagination check (limit=5, offset=0 then offset=5)
    p1 = client.get("/api/unified-table?limit=5&offset=0").json()
    p2 = client.get("/api/unified-table?limit=5&offset=5").json()
    assert len(p1["rows"]) == 5
    assert p1["has_more"] is True
    assert p1["rows"][0]["materiale"] != p2["rows"][0]["materiale"]

    # Filtered counts react to non-traffic-light filters (e.g. standard=CLAMP)
    cl_res = client.get("/api/unified-table?standard=CLAMP").json()
    assert cl_res["filtered_counts"]["all"] == cl_res["total_filtered"]
    assert cl_res["filtered_counts"]["all"] < cl_res["total_unfiltered"]

    # Filtered Excel export exports only filtered rows on Tabella_Unificata
    exp = client.get("/api/export/excel?traffic_light=red&standard=CLAMP")
    assert exp.status_code == 200
    assert "Filtrata" in exp.headers.get("content-disposition", "")
    wb = openpyxl.load_workbook(io.BytesIO(exp.content))
    ws_uni = wb["Tabella_Unificata"]
    assert ws_uni.max_row == 2  # Header + 1 matching row (A.100055000010)
    state.clear_all()


def test_level3_local_ai_preflight_and_stats_reporting(monkeypatch) -> None:
    client.post("/api/companies/load-demo")

    # 1. When AI server is unreachable -> fast pre-flight failure reported clearly in stats!
    async def fake_conn_fail(provider, base_url, strict_local_only=True):
        return {"ok": False, "models": [], "message": "Server IA spento su 127.0.0.1:1234"}

    monkeypatch.setattr(state.ai_client, "test_connection", fake_conn_fail)
    r_fail = client.post("/api/analyze", json={
        "priority_order": ["A.", "11", "I", "W"],
        "run_local_ai": True,
        "local_ai": {
            "enabled": True,
            "provider": "openai_compatible",
            "base_url": "http://127.0.0.1:1234/v1",
            "model": "qwen2.5-3b-instruct-q4_k_m.gguf",
        },
    })
    assert r_fail.status_code == 200
    st_fail = r_fail.json()["stats"]
    assert st_fail["ai_requested"] is True
    assert st_fail["ai_evaluated_pairs"] == 0
    assert st_fail["ai_errors"] == 1
    assert "Server IA spento" in st_fail["ai_error_sample"]

    # 2. When AI server is reachable -> evaluates pairs and reports confirmed count!
    async def fake_conn_ok(provider, base_url, strict_local_only=True):
        return {"ok": True, "models": ["qwen2.5-3b"], "message": "OK"}

    async def fake_eval_ok(a, b, cfg):
        return {
            "is_duplicate": True,
            "confidence": 94,
            "reason": "Confermato da IA locale",
            "differences": "Nessuna",
        }

    monkeypatch.setattr(state.ai_client, "test_connection", fake_conn_ok)
    monkeypatch.setattr(state.ai_client, "evaluate_pair", fake_eval_ok)

    r_ok = client.post("/api/analyze", json={
        "priority_order": ["A.", "11", "I", "W"],
        "run_local_ai": True,
        "local_ai": {
            "enabled": True,
            "provider": "openai_compatible",
            "base_url": "http://127.0.0.1:1234/v1",
            "model": "qwen2.5-3b",
            "max_pairs": 10,
        },
    })
    assert r_ok.status_code == 200
    st_ok = r_ok.json()["stats"]
    assert st_ok["ai_errors"] == 0
    assert st_ok["ai_evaluated_pairs"] >= 1
    assert st_ok["ai_confirmed_pairs"] >= 1
    state.clear_all()


def test_excel_export_sanitizes_illegal_chars_and_handles_clone_overflow_and_empty_filter() -> None:
    from backend.excel_exporter import MAX_HORIZONTAL_CLONE_SLOTS, build_export_workbook
    from backend.models import CompanyDatasetSummary, DuplicateCluster, ExtractedAttributes, MaterialRecord

    comp = CompanyDatasetSummary(id="c1", name="Az\x0bTest", prefix="A.", priority=1)
    mats = [
        MaterialRecord(
            uid=f"c1::A.{i}",
            company_id="c1",
            company_name="Az\x0bTest",
            company_prefix="A.",
            materiale=f"A.{i:04d}",
            descr_materiale=f"=RACCORDO\x0bCLAMP\x1fDN50\x00 N{i}",
            attributes=ExtractedAttributes(category_id="clamp", category_label="Clamp", standards=["CLAMP"]),
        )
        for i in range(MAX_HORIZONTAL_CLONE_SLOTS + 5)
    ]
    big_cluster = DuplicateCluster(
        cluster_id="CL-BIG",
        status="pending_review",
        match_level="technical_review",
        confidence=84.0,
        category_id="clamp",
        category_label="Clamp",
        master_uid="c1::A.0",
        member_uids=[m.uid for m in mats],
    )

    xlsx_bytes = build_export_workbook([comp], mats, [big_cluster], ["A."])
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
    ws = wb["Tabella_Unificata"]
    assert "TabellaUnificata" in ws.tables
    assert ws.cell(1, ws.max_column).value == "Altri_Cloni_Extra"
    assert str(ws["F2"].value).startswith("'=RACCORDOCLAMPDN50")
    overflow_val = str(ws.cell(2, ws.max_column).value)
    assert overflow_val.count("POSSIBILE CLONE") == 4
    assert "\x0b" not in overflow_val

    # Filtered export matching 0 rows must also succeed cleanly
    client.post("/api/companies/load-demo")
    r_zero = client.get("/api/export/excel?q=CODICE_INESISTENTE_XYZ_999")
    assert r_zero.status_code == 200
    wb_zero = openpyxl.load_workbook(io.BytesIO(r_zero.content))
    assert wb_zero["Tabella_Unificata"].max_row == 1
    state.clear_all()


def test_supplier_catalog_preview_and_excel_export() -> None:
    client.post("/api/companies/load-demo")
    client.post("/api/analyze", json={
        "priority_order": ["A.", "11", "I", "W"],
        "enable_math_supplier": True,
        "enable_technical_matching": True,
        "auto_approve_math": True,
    })

    # 1. Default preview preserves ALL variants and repeated occurrences (deduplicate=False)
    r_prev = client.get("/api/supplier-catalog")
    assert r_prev.status_code == 200
    prev = r_prev.json()
    assert prev["total_rows"] == 15  # all 15 info records across the 4 demo companies
    assert prev["unique_suppliers"] >= 5
    assert prev["with_supplier_code"] == 12
    assert prev["without_supplier_code"] == 3
    assert prev["duplicates_removed"] == 0
    first_row = prev["rows"][0]
    assert set(first_row.keys()) == {
        "nome_fornitore",
        "codice_materiale_fornitore",
        "nostra_descrizione",
    }

    # Repeated supplier material code keeps ALL variants (e.g. IXP-TC50-PG has 2 variants, 550000037 has 3 rows)
    r_rep_tc = client.get("/api/supplier-catalog?q=IXP-TC50-PG")
    assert r_rep_tc.status_code == 200
    assert len(r_rep_tc.json()["rows"]) == 2
    r_rep_550 = client.get("/api/supplier-catalog?q=550000037")
    assert r_rep_550.status_code == 200
    assert len(r_rep_550.json()["rows"]) == 3

    # 2. Only rows with supplier material code
    r_only = client.get("/api/supplier-catalog?only_with_supplier_code=true")
    assert r_only.status_code == 200
    only_data = r_only.json()
    assert only_data["without_supplier_code"] == 0
    assert all(r["codice_materiale_fornitore"] for r in only_data["rows"])

    # 3. Scope master_remapped with deduplicate=true collapses approved clones onto Master description
    # In demo data, 11100055000099 ('NIPPLO ESAGONALE 1/2" GAS M/M AISI 316') and
    # W1000550000903 ('NIP. ESAG. G1/2 BSPP M/M 316') form an auto_approved math cluster (IPF-NIP-G12-316).
    r_all_nip = client.get("/api/supplier-catalog?scope=all&q=IPF-NIP-G12-316")
    assert r_all_nip.status_code == 200
    assert len(r_all_nip.json()["rows"]) == 2

    r_master = client.get("/api/supplier-catalog?scope=master_remapped&deduplicate=true&q=IPF-NIP-G12-316")
    assert r_master.status_code == 200
    m_rows = r_master.json()["rows"]
    assert len(m_rows) == 1
    assert m_rows[0]["nome_fornitore"] == "INTERPUMP FITTINGS S.R.L."
    assert m_rows[0]["codice_materiale_fornitore"] == "IPF-NIP-G12-316"
    assert m_rows[0]["nostra_descrizione"] == 'NIPPLO ESAGONALE 1/2" GAS M/M AISI 316'

    # 4. Export full supplier catalog Excel (all variants preserved)
    r_xlsx = client.get("/api/export/supplier-catalog")
    assert r_xlsx.status_code == 200
    assert "Elenco_Fornitori_Codici_Descrizioni.xlsx" in r_xlsx.headers.get("content-disposition", "")
    wb = openpyxl.load_workbook(io.BytesIO(r_xlsx.content))
    assert wb.sheetnames == ["Elenco_Fornitori_Materiali"]
    ws = wb["Elenco_Fornitori_Materiali"]
    assert "ElencoFornitoriMateriali" in ws.tables
    headers = [ws.cell(1, c).value for c in range(1, ws.max_column + 1)]
    assert headers == [
        "Nome Fornitore",
        "Codice Materiale Fornitore",
        "Nostra Descrizione",
    ]
    assert ws.max_row == prev["total_rows"] + 1

    # 5. Export filtered supplier catalog Excel (default keeps both occurrences of 550000037 for VA.PO.RU.SA.)
    r_xlsx_f = client.get(
        "/api/export/supplier-catalog?only_with_supplier_code=true&supplier=VA.PO.RU.SA.+Spa"
    )
    assert r_xlsx_f.status_code == 200
    assert "Filtrato" in r_xlsx_f.headers.get("content-disposition", "")
    wb_f = openpyxl.load_workbook(io.BytesIO(r_xlsx_f.content))
    ws_f = wb_f["Elenco_Fornitori_Materiali"]
    assert ws_f.max_row == 3  # Header + 2 rows (A. and I)
    assert ws_f["A2"].value == "VA.PO.RU.SA. Spa"
    assert ws_f["B2"].value == "550000037"
    assert ws_f["C2"].value == "SERBATOIO VASO ESPANSIONE 8 LT"

    # Explicit deduplicate=true merges exact identical rows while preserving distinct variants
    r_xlsx_dedup = client.get(
        "/api/export/supplier-catalog?only_with_supplier_code=true&supplier=VA.PO.RU.SA.+Spa&deduplicate=true"
    )
    assert r_xlsx_dedup.status_code == 200
    wb_dedup = openpyxl.load_workbook(io.BytesIO(r_xlsx_dedup.content))
    assert wb_dedup["Elenco_Fornitori_Materiali"].max_row == 2

    # 6. Export with 0 matching rows succeeds cleanly with header only
    r_xlsx_zero = client.get("/api/export/supplier-catalog?q=FORNITORE_INESISTENTE_XYZ")
    assert r_xlsx_zero.status_code == 200
    wb_zero = openpyxl.load_workbook(io.BytesIO(r_xlsx_zero.content))
    assert wb_zero["Elenco_Fornitori_Materiali"].max_row == 1

    state.clear_all()


def test_reassociate_sap_codes_before_column_c_and_preserve_extra_columns() -> None:
    client.post("/api/companies/load-demo")

    # Build an enriched Excel workbook matching the user's real workflow:
    # Col A: Nome Fornitore, Col B: Codice Materiale Fornitore, Col C: Nostra Descrizione,
    # Col D: Descrizione Fornitore, Col E: % Combaciamento
    wb_in = openpyxl.Workbook()
    ws_in = wb_in.active
    ws_in.title = "Verifica_Fornitori"
    ws_in.append([
        "Nome Fornitore",
        "Codice Materiale Fornitore",
        "Nostra Descrizione",
        "Descrizione Fornitore",
        "% Combaciamento",
    ])
    sample_rows = [
        # 1. Exact 3-way match -> A.100055000010
        ("INOXPA ITALIA S.R.L.", "IXP-TC50-PG", "RACCORDO PORTAGOMMA CLAMP DN50 AISI 316L", "Portagomma Clamp DN50 316L", 0.98),
        # 2 & 3. Two rows with same supplier + code + description matching A.100055000002 & I1000550000002 -> smart 1-to-1!
        ("VA.PO.RU.SA. Spa", "550000037", "SERBATOIO VASO ESPANSIONE 8 LT", "Vaso espansione 8L", 0.95),
        ("VA.PO.RU.SA. Spa", "550000037", "SERBATOIO VASO ESPANSIONE 8 LT", "Vaso espansione 8L", 0.95),
        # 4. Description-only match (missing supplier & supplier code) -> A.100055000031
        ("", "", "CURVA 90 GRADI CLAMP DN25 AISI 304", "Curva 90 Clamp DN25 304", 0.915),
        # 5. Unmatched description
        ("ALTRO FORNITORE SRL", "XYZ-999", "ARTICOLO INESISTENTE NEL CATALOGO", "Descrizione esterna", 0.12),
    ]
    for r_idx, row_vals in enumerate(sample_rows, start=2):
        ws_in.append(list(row_vals))
        ws_in.cell(r_idx, 5).number_format = "0.0%"

    buf_in = io.BytesIO()
    wb_in.save(buf_in)

    # 1. Upload enriched Excel for preview
    r_up = client.post(
        "/api/supplier-catalog/reassociate/upload",
        files={
            "excel_file": (
                "Elenco_Verificato.xlsx",
                buf_in.getvalue(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
        data={"desc_col": "3", "multi_mode": "smart"},
    )
    assert r_up.status_code == 200
    up = r_up.json()
    assert up["insert_idx"] == 2  # Inserted right before Col C (index 2 -> new Col C!)
    assert up["output_headers"] == [
        "Nome Fornitore",
        "Codice Materiale Fornitore",
        "Codice Materiale SAP",
        "Nostra Descrizione",
        "Descrizione Fornitore",
        "% Combaciamento",
    ]
    assert up["counts"] == {"total": 5, "matched": 4, "multi": 0, "unmatched": 1}
    assert up["rows"][0]["sap_code"] == "A.100055000010"
    assert up["rows"][0]["cells"][5] == "98%"
    assert up["rows"][1]["sap_code"] == "A.100055000002"
    assert up["rows"][2]["sap_code"] == "I1000550000002"
    assert up["rows"][3]["sap_code"] == "A.100055000031"
    assert up["rows"][3]["cells"][5] == "91.5%"
    assert up["rows"][4]["match_status"] == "unmatched"
    assert up["rows"][4]["sap_code"] == ""

    # 2. Preview with multi_mode=all lists both SAP codes separated by ' | '
    r_all = client.get("/api/supplier-catalog/reassociate/preview?desc_col=3&multi_mode=all")
    assert r_all.status_code == 200
    all_data = r_all.json()
    assert all_data["counts"]["multi"] == 2
    assert all_data["rows"][1]["sap_code"] == "A.100055000002 | I1000550000002"

    # 3. Preview filtered to unmatched only
    r_unm = client.get("/api/supplier-catalog/reassociate/preview?status_filter=unmatched")
    assert r_unm.status_code == 200
    assert r_unm.json()["total_filtered"] == 1
    assert r_unm.json()["rows"][0]["cells"][3] == "ARTICOLO INESISTENTE NEL CATALOGO"

    # 4. Export final Excel with Codice Materiale SAP inserted in Col C (front of old Col C)
    r_exp = client.get("/api/export/supplier-catalog/reassociate?desc_col=3&multi_mode=smart")
    assert r_exp.status_code == 200
    assert "Elenco_Verificato_con_Codice_SAP.xlsx" in r_exp.headers.get("content-disposition", "")

    wb_out = openpyxl.load_workbook(io.BytesIO(r_exp.content))
    assert wb_out.sheetnames == ["Verifica_Fornitori"]
    ws_out = wb_out["Verifica_Fornitori"]
    assert "ElencoConCodiceSAP" in ws_out.tables
    out_headers = [ws_out.cell(1, c).value for c in range(1, ws_out.max_column + 1)]
    assert out_headers == [
        "Nome Fornitore",
        "Codice Materiale Fornitore",
        "Codice Materiale SAP",
        "Nostra Descrizione",
        "Descrizione Fornitore",
        "% Combaciamento",
    ]
    assert ws_out.max_row == 6  # Header + 5 rows
    assert ws_out["C2"].value == "A.100055000010"
    assert ws_out["D2"].value == "RACCORDO PORTAGOMMA CLAMP DN50 AISI 316L"
    assert ws_out["E2"].value == "Portagomma Clamp DN50 316L"
    assert ws_out["F2"].value == 0.98
    assert ws_out["F2"].number_format == "0.0%"
    assert ws_out["C3"].value == "A.100055000002"
    assert ws_out["C4"].value == "I1000550000002"
    assert ws_out["C5"].value == "A.100055000031"
    assert ws_out["C6"].value in ("", None)

    state.clear_all()





