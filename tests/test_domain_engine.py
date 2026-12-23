from __future__ import annotations

import pytest

from backend.domain_engine import DomainEngine
from backend.local_ai import parse_ai_json_response, validate_local_url
from backend.models import MaterialRecord


def _mat(uid: str, desc: str, gm: str = "") -> MaterialRecord:
    eng = DomainEngine()
    m = MaterialRecord(
        uid=uid,
        company_id="c1",
        company_name="Test",
        company_prefix="A.",
        materiale=uid,
        descr_materiale=desc,
        gruppo_merci=gm,
    )
    m.attributes = eng.extract_attributes(desc, gm)
    return m


def test_clamp_abbreviations_and_inch_to_dn_match() -> None:
    eng = DomainEngine()
    a = _mat("A.1", "RACCORDO PORTAGOMMA CLAMP DN50 AISI 316L", "R010")
    b = _mat("11.1", 'PORTAG. TRI-CLAMP 2" 1.4404', "R010")

    assert a.attributes.category_id == "raccorderia_clamp"
    assert b.attributes.category_id == "raccorderia_clamp"
    assert a.attributes.dn_sizes == [50]
    assert b.attributes.dn_sizes == [50]
    assert a.attributes.alloy == "AISI316L"
    assert b.attributes.alloy == "AISI316L"

    score, reasons, conflicts = eng.compare_materials(a, b)
    assert score >= 80.0
    assert not conflicts
    assert any("DN50" in r for r in reasons)


def test_gas_synonyms_and_thread_matching() -> None:
    eng = DomainEngine()
    a = _mat("I1", 'MANICOTTO F/F 3/4" GAS AISI 316', "R030")
    b = _mat("W1", "MANIC. FEMM./FEMM. G3/4 BSP 316", "R030")

    assert a.attributes.category_id == "raccorderia_gas"
    assert b.attributes.category_id == "raccorderia_gas"
    assert a.attributes.dn_sizes == [20]
    assert b.attributes.dn_sizes == [20]
    assert a.attributes.gender == "F/F"
    assert b.attributes.gender == "F/F"

    score, _, conflicts = eng.compare_materials(a, b)
    assert score >= 80.0
    assert not conflicts


def test_din_11851_vs_clamp_is_blocked() -> None:
    eng = DomainEngine()
    a = _mat("A.1", "RACCORDO CLAMP DN40 AISI 316L")
    b = _mat("11.1", "RACCORDO DIN 11851 DN40 AISI 316L")

    score, _, conflicts = eng.compare_materials(a, b)
    assert score < 65.0
    assert any("Standard incompatibili" in c for c in conflicts)


def test_volume_conflict_8lt_vs_5lt_not_duplicate() -> None:
    """Caso reale dai file Cartel1.xlsx caricati: 8 LT ≠ 5 LT!"""
    eng = DomainEngine()
    a = _mat("I1000550000002", "SERBATOIO VASO ESPANSIONE 8 LT", "L002")
    b = _mat("I1000550000003", "SERBATOIO VASO ESPANSIONE 5 LT", "L002")

    score, _, conflicts = eng.compare_materials(a, b)
    assert score < 65.0
    assert any("volume" in c.lower() for c in conflicts)


def test_elastomer_conflict_epdm_vs_ptfe() -> None:
    eng = DomainEngine()
    a = _mat("A.20", "GUARNIZIONE CLAMP DN50 EPDM")
    b = _mat("A.21", "GUARNIZIONE CLAMP DN50 PTFE")
    c = _mat("I.35", "GUARNIZIONE CLAMP DN50 TEFLON")

    s_ab, _, conf_ab = eng.compare_materials(a, b)
    assert s_ab < 65.0
    assert any("Elastomero diverso" in x for x in conf_ab)

    s_bc, _, conf_bc = eng.compare_materials(b, c)
    assert s_bc >= 88.0
    assert not conf_bc


def test_alloy_and_angle_conflicts() -> None:
    eng = DomainEngine()
    c90_316 = _mat("A.30", "CURVA 90 GRADI CLAMP DN25 AISI 316L")
    c90_304 = _mat("A.31", "CURVA 90 GRADI CLAMP DN25 AISI 304")
    c45_316 = _mat("W.90", "CURVA 45 GRADI CLAMP DN25 AISI 316L")

    s_alloy, _, conf_alloy = eng.compare_materials(c90_316, c90_304)
    assert s_alloy < 70.0
    assert any("lega" in x.lower() for x in conf_alloy)

    s_angle, _, conf_angle = eng.compare_materials(c90_316, c45_316)
    assert s_angle < 70.0
    assert any("Angolo diverso" in x for x in conf_angle)


def test_local_ai_privacy_guard() -> None:
    assert validate_local_url("http://localhost:11434", True) == "http://localhost:11434"
    assert validate_local_url("http://127.0.0.1:1234/v1", True) == "http://127.0.0.1:1234/v1"
    assert validate_local_url("http://192.168.1.50:11434", True) == "http://192.168.1.50:11434"

    with pytest.raises(ValueError, match="Blocco Privacy Locale"):
        validate_local_url("https://api.openai.com/v1", True)


def test_parse_ai_json_response_resilient() -> None:
    wrapped = '```json\n{"is_duplicate": true, "confidence": 94, "reason": "Stesso raccordo TC 2\\" = DN50", "differences": "Nessuna"}\n```'
    parsed = parse_ai_json_response(wrapped)
    assert parsed["is_duplicate"] is True
    assert parsed["confidence"] == 94
    assert "DN50" in parsed["reason"]


def test_residual_numbers_prevent_false_duplicates() -> None:
    eng = DomainEngine()
    or1 = _mat("A.100", "GUARNIZIONE ORING 2037 EPDM")
    or2 = _mat("I.100", "GUARNIZIONE ORING 2050 EPDM")
    score_or, _, conf_or = eng.compare_materials(or1, or2)
    assert score_or <= 55.0
    assert any("numeriche diverse" in c for c in conf_or)

    v1 = _mat("A.200", "VITE TE M8X30 AISI 316")
    v2 = _mat("W.200", "VITE TE M8X50 AISI 316")
    score_v, _, conf_v = eng.compare_materials(v1, v2)
    assert score_v <= 55.0
    assert any("numeriche diverse" in c for c in conf_v)


def test_supplier_material_code_mismatch_rules() -> None:
    from backend.models import InfoRecord

    eng = DomainEngine()
    a = _mat("A.500", "RACCORDO PORTAGOMMA CLAMP DN50 AISI 316L", "R010")
    b = _mat("I.500", "RACCORDO PORTAGOMMA CLAMP DN50 AISI 316L", "R010")

    # Case 1: SAME supplier, DIFFERENT supplier material code -> BLOCKED by default!
    a.info_records = [InfoRecord(fornitore_code="1020450", codice_mat_fornitore_norm="IXP100", codice_mat_fornitore_raw="IXP-100")]
    b.info_records = [InfoRecord(fornitore_code="1020450", codice_mat_fornitore_norm="IXP200", codice_mat_fornitore_raw="IXP-200")]

    score_same_sup, _, conf_same_sup = eng.compare_materials(a, b, supplier_code_mismatch_mode="block_same_supplier")
    assert score_same_sup <= 55.0
    assert any("Stesso Fornitore" in c for c in conf_same_sup)

    # Case 2: DIFFERENT suppliers, DIFFERENT supplier material codes:
    b.info_records = [InfoRecord(fornitore_code="1099999", codice_mat_fornitore_norm="ALTRO999", codice_mat_fornitore_raw="ALTRO-999")]

    # In strict mode -> BLOCKED!
    score_strict, _, conf_strict = eng.compare_materials(a, b, supplier_code_mismatch_mode="block_any_diff_code")
    assert score_strict <= 55.0
    assert any("Codici mat. fornitore diversi" in c for c in conf_strict)

    # In default mode -> penalized (-22) with visible warning
    score_def, _, conf_def = eng.compare_materials(a, b, supplier_code_mismatch_mode="block_same_supplier")
    assert score_def < 95.0
    assert any("Codici mat. fornitore diversi" in c for c in conf_def)

