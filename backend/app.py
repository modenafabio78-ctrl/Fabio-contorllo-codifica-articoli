from __future__ import annotations

import asyncio
import os
import platform
import re
import subprocess
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from backend.demo_data import generate_demo_company_pairs
from backend.excel_exporter import (
    build_export_workbook,
    build_reassociated_workbook,
    build_supplier_catalog_rows,
    build_supplier_catalog_workbook,
    reassociate_sap_codes_in_excel,
)
from backend.excel_parser import parse_company_pair
from backend.unified_table import build_unified_table
from backend.models import (
    AITestRequest,
    AnalysisConfig,
    BulkDecisionRequest,
    ClusterDecisionRequest,
    CompanyUpdateRequest,
    LocalAIConfig,
    MaterialRecord,
    PortableImportRequest,
    PortableSelfTestRequest,
    PortableSetupRequest,
    PortableStartRequest,
    PriorityOrderRequest,
)
from backend.state import AppState

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

app = FastAPI(
    title="Controllo Codifica Articoli SAP",
    description="Software 100% locale per deduplicazione anagrafiche articoli SAP multi-azienda con IA locale.",
    version="1.0.0",
)

state = AppState()


@app.middleware("http")
async def disable_static_cache(request: Request, call_next: Any) -> Any:
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
    return response


@app.get("/")
async def serve_index() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "index.html")


if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


# =============================================================================
# STATUS & OVERVIEW
# =============================================================================
@app.get("/api/overview")
async def get_overview() -> dict[str, Any]:
    return {
        "companies": sorted(state.companies.values(), key=lambda c: c.priority),
        "summary": state.get_dashboard_summary(),
        "facets": state.get_catalog_facets(),
        "priority_order": state.priority_order,
        "last_config": state.last_config.model_dump(),
        "progress": state.progress,
        "persistence": state.get_persistence_info(),
    }


@app.get("/api/progress")
async def get_progress() -> dict[str, Any]:
    return dict(state.progress)


# =============================================================================
# COMPANIES & EXCEL UPLOAD
# =============================================================================
@app.post("/api/companies")
async def upload_company_pair(
    name: str = Form(...),
    prefix: str = Form(""),
    priority: Optional[int] = Form(None),
    include_orphans: bool = Form(True),
    anagrafica_file: Optional[UploadFile] = File(None),
    info_file: Optional[UploadFile] = File(None),
) -> dict[str, Any]:
    if anagrafica_file is None and info_file is None:
        raise HTTPException(status_code=400, detail="Carica almeno il file Anagrafica Materiali (o Record Info Acquisti).")

    anag_bytes = await anagrafica_file.read() if anagrafica_file else None
    info_bytes = await info_file.read() if info_file else None
    anag_name = anagrafica_file.filename if anagrafica_file else ""
    info_name = info_file.filename if info_file else ""

    comp_id = state.new_company_id()
    next_prio = priority if priority is not None else (len(state.companies) + 1)

    try:
        summary, materials = parse_company_pair(
            company_id=comp_id,
            company_name=name.strip(),
            company_prefix=prefix.strip(),
            priority=next_prio,
            anagrafica_bytes=anag_bytes,
            anagrafica_filename=anag_name or "",
            info_bytes=info_bytes,
            info_filename=info_name or "",
            known_prefixes=state.priority_order,
            domain_engine=state.domain_engine,
            include_orphans=include_orphans,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Errore lettura file Excel: {exc}") from exc

    state.add_company(summary, materials)
    return {
        "company": summary.model_dump(),
        "overview": await get_overview(),
    }


@app.patch("/api/companies/{company_id}")
async def update_company(company_id: str, req: CompanyUpdateRequest) -> dict[str, Any]:
    comp = state.companies.get(company_id)
    if not comp:
        raise HTTPException(status_code=404, detail="Azienda non trovata.")
    if req.name is not None and req.name.strip():
        comp.name = req.name.strip()
        for m in state.company_materials.get(company_id, []):
            m.company_name = comp.name
    if req.prefix is not None:
        comp.prefix = req.prefix.strip()
        for m in state.company_materials.get(company_id, []):
            m.company_prefix = comp.prefix
        if comp.prefix and comp.prefix.upper() not in [p.upper() for p in state.priority_order]:
            state.priority_order.append(comp.prefix)
    if req.priority is not None:
        comp.priority = req.priority
    state.re_elect_all_masters(respect_manual=True)
    state.save_session()
    return {"company": comp.model_dump(), "overview": await get_overview()}


@app.delete("/api/companies/{company_id}")
async def delete_company(company_id: str) -> dict[str, Any]:
    if not state.remove_company(company_id):
        raise HTTPException(status_code=404, detail="Azienda non trovata.")
    return {"ok": True, "overview": await get_overview()}


@app.post("/api/companies/load-demo")
async def load_demo_dataset() -> dict[str, Any]:
    state.clear_all(persist=False)
    demo_pairs = generate_demo_company_pairs()
    for pair in demo_pairs:
        comp_id = state.new_company_id()
        summary, materials = parse_company_pair(
            company_id=comp_id,
            company_name=pair["name"],
            company_prefix=pair["prefix"],
            priority=pair["priority"],
            anagrafica_bytes=pair["anag_bytes"],
            anagrafica_filename=pair["anag_name"],
            info_bytes=pair["info_bytes"],
            info_filename=pair["info_name"],
            known_prefixes=state.priority_order,
            domain_engine=state.domain_engine,
            include_orphans=True,
        )
        state.add_company(summary, materials, persist=False)
    state.save_session()
    return {"ok": True, "overview": await get_overview()}


@app.post("/api/reset")
async def reset_session() -> dict[str, Any]:
    state.clear_all()
    return {"ok": True, "overview": await get_overview()}


@app.put("/api/priority-order")
async def set_priority_order(req: PriorityOrderRequest) -> dict[str, Any]:
    cleaned = [p.strip() for p in req.priority_order if p and p.strip()]
    if not cleaned:
        raise HTTPException(status_code=400, detail="Inserisci almeno un prefisso nell'ordine di priorità.")
    state.priority_order = cleaned
    state.last_config.priority_order = list(cleaned)
    state.re_elect_all_masters(respect_manual=True)
    state.save_session()
    return {"priority_order": state.priority_order, "overview": await get_overview()}


# =============================================================================
# MATERIALS EXPLORER
# =============================================================================
@app.get("/api/materials")
async def list_materials(
    company_id: Optional[str] = None,
    category_id: Optional[str] = None,
    gruppo_merci: Optional[str] = None,
    standard: Optional[str] = None,
    q: Optional[str] = None,
    limit: int = 200,
    offset: int = 0,
) -> dict[str, Any]:
    mats = state.all_materials()
    if company_id:
        mats = [m for m in mats if m.company_id == company_id]
    if category_id:
        mats = [m for m in mats if m.attributes.category_id == category_id]
    if gruppo_merci:
        mats = [m for m in mats if m.gruppo_merci.upper() == gruppo_merci.upper()]
    if standard:
        mats = [m for m in mats if standard.upper() in m.attributes.standards]
    if q:
        ql = q.strip().lower()
        mats = [
            m for m in mats
            if ql in m.materiale.lower()
            or ql in m.descr_materiale.lower()
            or any(ql in r.codice_mat_fornitore_raw.lower() or ql in r.fornitore_name.lower() for r in m.info_records)
        ]

    total = len(mats)
    page = mats[offset : offset + limit]
    return {
        "total": total,
        "items": [
            {
                "uid": m.uid,
                "company_id": m.company_id,
                "company_name": m.company_name,
                "prefix": m.company_prefix or m.detected_prefix,
                "materiale": m.materiale,
                "descr_materiale": m.descr_materiale,
                "gruppo_merci": m.gruppo_merci,
                "um_base": m.um_base,
                "prezzo": m.prezzo,
                "divisa": m.divisa,
                "has_anagrafica": m.has_anagrafica,
                "attributes": m.attributes.model_dump(),
                "info_records": [
                    {
                        "fornitore_code": r.fornitore_code,
                        "fornitore_name": r.fornitore_name,
                        "codice_mat_fornitore_raw": r.codice_mat_fornitore_raw,
                        "prezzo_netto_ordine": r.prezzo_netto_ordine,
                        "divisa": r.divisa,
                    }
                    for r in m.info_records
                ],
            }
            for m in page
        ],
    }


# =============================================================================
# ANALYSIS & LOCAL AI
# =============================================================================
@app.post("/api/ai/test")
async def test_local_ai(req: AITestRequest) -> dict[str, Any]:
    try:
        return await state.ai_client.test_connection(
            provider=req.provider,
            base_url=req.base_url,
            strict_local_only=req.strict_local_only,
        )
    except ValueError as exc:
        return {"ok": False, "models": [], "message": str(exc)}


@app.post("/api/analyze")
async def run_analysis(config: AnalysisConfig) -> dict[str, Any]:
    mats = state.all_materials()
    if not mats:
        raise HTTPException(status_code=400, detail="Nessun articolo caricato. Carica almeno un'azienda o il dataset demo.")

    if config.priority_order:
        state.priority_order = [p.strip() for p in config.priority_order if p and p.strip()]
    else:
        config.priority_order = list(state.priority_order)

    state.last_config = config
    state.progress = {"running": True, "message": "Avvio analisi...", "current": 0, "total": 100}

    def on_progress(msg: str, cur: int, tot: int) -> None:
        state.progress = {"running": True, "message": msg, "current": cur, "total": tot}

    try:
        clusters, stats = await state.dedup_engine.analyze(
            materials=mats,
            companies=list(state.companies.values()),
            config=config,
            progress_cb=on_progress,
        )
        state.clusters = clusters
        state.last_stats = stats
        state.save_session()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        state.progress = {"running": False, "message": "Completato", "current": 100, "total": 100}

    return {
        "summary": state.get_dashboard_summary(),
        "stats": stats,
        "clusters": _serialize_clusters(state.clusters),
        "persistence": state.get_persistence_info(),
    }


def _serialize_clusters(clusters: list[DuplicateCluster]) -> list[dict[str, Any]]:
    mats = state.materials_by_uid()
    out: list[dict[str, Any]] = []
    for cl in clusters:
        members_data = []
        for uid in cl.member_uids:
            m = mats.get(uid)
            if not m:
                continue
            members_data.append({
                "uid": m.uid,
                "is_master": m.uid == cl.master_uid,
                "company_id": m.company_id,
                "company_name": m.company_name,
                "prefix": m.company_prefix or m.detected_prefix,
                "materiale": m.materiale,
                "descr_materiale": m.descr_materiale,
                "gruppo_merci": m.gruppo_merci,
                "um_base": m.um_base,
                "prezzo": m.prezzo,
                "divisa": m.divisa,
                "has_anagrafica": m.has_anagrafica,
                "attributes": m.attributes.model_dump(),
                "info_records": [
                    {
                        "fornitore_code": r.fornitore_code,
                        "fornitore_name": r.fornitore_name,
                        "codice_mat_fornitore_raw": r.codice_mat_fornitore_raw,
                        "prezzo_netto_ordine": r.prezzo_netto_ordine,
                        "divisa": r.divisa,
                    }
                    for r in m.info_records
                ],
            })
        out.append({
            **cl.model_dump(),
            "members": members_data,
        })
    return out


@app.get("/api/clusters")
async def get_clusters(
    status: Optional[str] = None,
    match_level: Optional[str] = None,
    category_id: Optional[str] = None,
    q: Optional[str] = None,
) -> dict[str, Any]:
    filtered = list(state.clusters)
    if status and status != "all":
        if status == "approved_all":
            filtered = [c for c in filtered if c.status in ("approved", "auto_approved")]
        else:
            filtered = [c for c in filtered if c.status == status]
    if match_level and match_level != "all":
        filtered = [c for c in filtered if c.match_level == match_level]
    if category_id and category_id != "all":
        filtered = [c for c in filtered if c.category_id == category_id]

    serialized = _serialize_clusters(filtered)
    if q and q.strip():
        ql = q.strip().lower()
        serialized = [
            c for c in serialized
            if ql in c["cluster_id"].lower()
            or ql in c["summary_reason"].lower()
            or any(
                ql in m["materiale"].lower()
                or ql in m["descr_materiale"].lower()
                or ql in m["company_name"].lower()
                for m in c["members"]
            )
        ]

    return {
        "total": len(serialized),
        "summary": state.get_dashboard_summary(),
        "clusters": serialized,
    }


@app.patch("/api/clusters/{cluster_id}")
async def update_cluster_decision(cluster_id: str, req: ClusterDecisionRequest) -> dict[str, Any]:
    cl = next((c for c in state.clusters if c.cluster_id == cluster_id), None)
    if not cl:
        raise HTTPException(status_code=404, detail="Cluster non trovato.")

    if req.remove_member_uid:
        if req.remove_member_uid in cl.member_uids:
            cl.member_uids = [u for u in cl.member_uids if u != req.remove_member_uid]
            if len(cl.member_uids) < 2:
                state.clusters = [c for c in state.clusters if c.cluster_id != cluster_id]
                state.save_session()
                return {"removed": True, "summary": state.get_dashboard_summary(), "persistence": state.get_persistence_info()}
            if cl.master_uid == req.remove_member_uid:
                cl.manual_master_override = False
                state.re_elect_all_masters(respect_manual=True)

    if req.master_uid:
        if req.master_uid not in cl.member_uids:
            raise HTTPException(status_code=400, detail="Il codice Master selezionato non appartiene al cluster.")
        cl.master_uid = req.master_uid
        cl.manual_master_override = True

    if req.status:
        cl.status = req.status

    state.save_session()
    return {
        "cluster": _serialize_clusters([cl])[0],
        "summary": state.get_dashboard_summary(),
        "persistence": state.get_persistence_info(),
    }


@app.post("/api/clusters/{cluster_id}/verify-ai")
async def verify_single_cluster_ai(cluster_id: str, ai_config: LocalAIConfig) -> dict[str, Any]:
    cl = next((c for c in state.clusters if c.cluster_id == cluster_id), None)
    if not cl:
        raise HTTPException(status_code=404, detail="Cluster non trovato.")
    try:
        updated = await state.dedup_engine.verify_cluster_with_ai(
            cluster=cl,
            materials_by_uid=state.materials_by_uid(),
            ai_config=ai_config,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Errore verifica IA Locale: {exc}") from exc
    state.save_session()
    return {
        "cluster": _serialize_clusters([updated])[0],
        "summary": state.get_dashboard_summary(),
        "persistence": state.get_persistence_info(),
    }


@app.post("/api/clusters/bulk-decision")
async def bulk_decision(req: BulkDecisionRequest) -> dict[str, Any]:
    changed = 0
    for cl in state.clusters:
        if req.action == "approve_math":
            if cl.match_level == "math_certainty" and cl.status == "pending_review":
                cl.status = "approved"
                changed += 1
        elif req.action == "approve_high_confidence":
            if cl.status == "pending_review" and cl.confidence >= req.min_confidence:
                cl.status = "approved"
                changed += 1
        elif req.action == "approve_ai_confirmed":
            if cl.status == "pending_review" and cl.match_level == "ai_confirmed":
                cl.status = "approved"
                changed += 1
        elif req.action == "reset_pending":
            if cl.status in ("approved", "rejected"):
                cl.status = "pending_review"
                changed += 1
    if changed > 0:
        state.save_session()
    return {
        "changed": changed,
        "summary": state.get_dashboard_summary(),
        "persistence": state.get_persistence_info(),
    }


# =============================================================================
# DICTIONARY MANAGEMENT
# =============================================================================
@app.get("/api/dictionary")
async def get_dictionary() -> dict[str, Any]:
    return state.domain_engine.dictionary


@app.put("/api/dictionary")
async def update_dictionary(payload: dict[str, Any]) -> dict[str, Any]:
    if "abbreviations" not in payload or not isinstance(payload["abbreviations"], dict):
        raise HTTPException(status_code=400, detail="Campo 'abbreviations' non valido.")
    saved = state.domain_engine.save_dictionary(payload)
    state.re_extract_all_attributes()
    state.save_session()
    return {"ok": True, "dictionary": saved, "facets": state.get_catalog_facets(), "persistence": state.get_persistence_info()}


# =============================================================================
# UNIFIED TABLE (STEP 4 — SEMAFORO VERDE/ARANCIO/ROSSO + CLONI AFFIANCATI)
# =============================================================================
def _filter_unified_rows(
    rows: list[dict[str, Any]],
    traffic_light: Optional[str] = None,
    prefix: Optional[str] = None,
    category_id: Optional[str] = None,
    standard: Optional[str] = None,
    gruppo_merci: Optional[str] = None,
    q: Optional[str] = None,
) -> list[dict[str, Any]]:
    out = rows
    if traffic_light and traffic_light != "all":
        tl_l = traffic_light.strip().lower()
        out = [r for r in out if r["traffic_light"] == tl_l]
    if prefix and prefix != "all":
        p_u = prefix.strip().upper()
        if p_u == "__NONE__":
            out = [r for r in out if not (r["prefix"] or "").strip()]
        else:
            out = [r for r in out if (r["prefix"] or "").strip().upper() == p_u]
    if category_id and category_id != "all":
        c_l = category_id.strip().lower()
        out = [r for r in out if (r["category_id"] or "").strip().lower() == c_l]
    if standard and standard != "all":
        st_u = standard.strip().upper()
        out = [
            r for r in out
            if st_u in [s.strip().upper() for s in (r["standards"] or "").split(",") if s.strip()]
        ]
    if gruppo_merci and gruppo_merci != "all":
        gm_u = gruppo_merci.strip().upper()
        out = [r for r in out if (r["gruppo_merci"] or "").strip().upper() == gm_u]
    if q and q.strip():
        ql = q.strip().lower()
        out = [
            r for r in out
            if ql in (r["materiale"] or "").lower()
            or ql in (r["descr_materiale"] or "").lower()
            or ql in (r["company_name"] or "").lower()
            or ql in (r["fornitori"] or "").lower()
            or ql in (r["codici_mat_fornitore"] or "").lower()
            or any(
                ql in (cl["materiale"] or "").lower()
                or ql in (cl["descr_materiale"] or "").lower()
                or ql in (cl["company_name"] or "").lower()
                or ql in (cl.get("codici_mat_fornitore") or "").lower()
                for cl in r["clones"]
            )
        ]
    return out


@app.get("/api/unified-table")
async def get_unified_table(
    traffic_light: Optional[str] = None,
    prefix: Optional[str] = None,
    category_id: Optional[str] = None,
    standard: Optional[str] = None,
    gruppo_merci: Optional[str] = None,
    q: Optional[str] = None,
    limit: int = 200,
    offset: int = 0,
) -> dict[str, Any]:
    mats = state.all_materials()
    unified = build_unified_table(
        companies=list(state.companies.values()),
        materials=mats,
        clusters=state.clusters,
        priority_order=state.priority_order,
    )
    all_rows = unified["rows"]

    # Build facets directly from the unified rows so every dropdown option is guaranteed to match
    cat_counts = Counter((r["category_id"], r["category_label"]) for r in all_rows)
    gm_counts = Counter(r["gruppo_merci"].strip() for r in all_rows if (r["gruppo_merci"] or "").strip())
    std_counts = Counter(
        s.strip().upper()
        for r in all_rows
        for s in (r["standards"] or "").split(",")
        if s.strip()
    )
    prefixes = list(dict.fromkeys((r["prefix"] or "").strip() for r in all_rows if (r["prefix"] or "").strip()))

    # Counts after non-traffic-light filters (so the Green/Orange/Red pills reflect active filters!)
    non_tl_rows = _filter_unified_rows(
        all_rows,
        traffic_light=None,
        prefix=prefix,
        category_id=category_id,
        standard=standard,
        gruppo_merci=gruppo_merci,
        q=q,
    )
    filtered_counts = {
        "all": len(non_tl_rows),
        "green": sum(1 for r in non_tl_rows if r["traffic_light"] == "green"),
        "orange": sum(1 for r in non_tl_rows if r["traffic_light"] == "orange"),
        "red": sum(1 for r in non_tl_rows if r["traffic_light"] == "red"),
    }

    rows = _filter_unified_rows(
        non_tl_rows,
        traffic_light=traffic_light,
    )

    safe_offset = max(0, offset)
    if limit and limit > 0:
        safe_limit = min(limit, 2000)
        page_rows = rows[safe_offset : safe_offset + safe_limit]
    else:
        safe_limit = len(rows)
        page_rows = rows[safe_offset:]

    return {
        "priority_order": unified["priority_order"],
        "counts": unified["counts"],
        "filtered_counts": filtered_counts,
        "total_unfiltered": unified["total_rows"],
        "total_filtered": len(rows),
        "limit": safe_limit,
        "offset": safe_offset,
        "has_more": (safe_offset + len(page_rows)) < len(rows),
        "max_clones": max((len(r["clones"]) for r in page_rows), default=0),
        "rows": page_rows,
        "facets": {
            "categories": [
                {"id": cid, "label": label, "count": cnt}
                for (cid, label), cnt in cat_counts.most_common()
            ],
            "gruppi_merci": [
                {"code": code, "count": cnt}
                for code, cnt in gm_counts.most_common()
            ],
            "standards": [
                {"code": code, "count": cnt}
                for code, cnt in std_counts.most_common()
            ],
        },
        "prefixes": prefixes,
    }


# =============================================================================
# EXCEL EXPORT
# =============================================================================
@app.get("/api/export/excel")
async def export_excel(
    traffic_light: Optional[str] = None,
    prefix: Optional[str] = None,
    category_id: Optional[str] = None,
    standard: Optional[str] = None,
    gruppo_merci: Optional[str] = None,
    q: Optional[str] = None,
) -> Response:
    mats = state.all_materials()
    if not mats:
        raise HTTPException(status_code=400, detail="Nessun dato da esportare.")

    has_filters = any(
        v and v != "all"
        for v in (traffic_light, prefix, category_id, standard, gruppo_merci, q)
    )
    filtered_rows_override: Optional[list[dict[str, Any]]] = None
    if has_filters:
        unified = build_unified_table(
            companies=list(state.companies.values()),
            materials=mats,
            clusters=state.clusters,
            priority_order=state.priority_order,
        )
        filtered_rows_override = _filter_unified_rows(
            unified["rows"],
            traffic_light=traffic_light,
            prefix=prefix,
            category_id=category_id,
            standard=standard,
            gruppo_merci=gruppo_merci,
            q=q,
        )

    t0 = time.monotonic()
    mode_lbl = (
        f"FILTRATO ({len(filtered_rows_override)} righe)"
        if filtered_rows_override is not None
        else f"COMPLETO ({len(mats)} articoli)"
    )
    print(f"[EXPORT EXCEL] Avvio generazione {mode_lbl}...", flush=True)
    try:
        xlsx_bytes = await asyncio.to_thread(
            build_export_workbook,
            companies=list(state.companies.values()),
            materials=mats,
            clusters=list(state.clusters),
            priority_order=list(state.priority_order),
            unified_rows_override=filtered_rows_override,
        )
    except Exception as exc:
        print(f"[EXPORT EXCEL] ERRORE: {exc}", flush=True)
        raise HTTPException(
            status_code=500,
            detail=f"Errore durante la generazione del file Excel: {exc}",
        ) from exc

    elapsed = time.monotonic() - t0
    print(
        f"[EXPORT EXCEL] Completato {mode_lbl} in {elapsed:.2f}s ({len(xlsx_bytes) // 1024} KB)",
        flush=True,
    )

    filename = (
        "Bonifica_Codifica_Articoli_SAP_Filtrata.xlsx"
        if has_filters
        else "Bonifica_Codifica_Articoli_SAP.xlsx"
    )
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@app.get("/api/supplier-catalog")
async def get_supplier_catalog(
    scope: str = "all",
    only_with_supplier_code: bool = False,
    deduplicate: bool = False,
    company_id: Optional[str] = None,
    supplier: Optional[str] = None,
    q: Optional[str] = None,
    sort_by: str = "supplier",
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    mats = state.all_materials()
    prepared = build_supplier_catalog_rows(
        materials=mats,
        clusters=list(state.clusters),
        scope=scope,
        only_with_supplier_code=only_with_supplier_code,
        deduplicate=deduplicate,
        company_id=company_id,
        supplier=supplier,
        q=q,
        sort_by=sort_by,
    )
    all_rows = prepared["rows"]
    safe_offset = max(0, offset)
    if limit and limit > 0:
        safe_limit = min(limit, 1000)
        page_rows = all_rows[safe_offset : safe_offset + safe_limit]
    else:
        safe_limit = len(all_rows)
        page_rows = all_rows[safe_offset:]

    approved_clusters_count = sum(
        1 for c in state.clusters if c.status in ("auto_approved", "approved")
    )

    return {
        "total_rows": prepared["total_rows"],
        "unique_suppliers": prepared["unique_suppliers"],
        "with_supplier_code": prepared["with_supplier_code"],
        "without_supplier_code": prepared["without_supplier_code"],
        "duplicates_removed": prepared["duplicates_removed"],
        "approved_clusters_count": approved_clusters_count,
        "limit": safe_limit,
        "offset": safe_offset,
        "has_more": (safe_offset + len(page_rows)) < len(all_rows),
        "rows": page_rows,
        "suppliers": prepared["suppliers"],
        "companies": [
            {"id": c.id, "name": c.name, "prefix": c.prefix}
            for c in sorted(state.companies.values(), key=lambda x: x.priority)
        ],
    }


@app.get("/api/export/supplier-catalog")
async def export_supplier_catalog_excel(
    scope: str = "all",
    only_with_supplier_code: bool = False,
    deduplicate: bool = False,
    company_id: Optional[str] = None,
    supplier: Optional[str] = None,
    q: Optional[str] = None,
    sort_by: str = "supplier",
) -> Response:
    mats = state.all_materials()
    if not mats:
        raise HTTPException(status_code=400, detail="Nessun dato da esportare.")

    prepared = build_supplier_catalog_rows(
        materials=mats,
        clusters=list(state.clusters),
        scope=scope,
        only_with_supplier_code=only_with_supplier_code,
        deduplicate=deduplicate,
        company_id=company_id,
        supplier=supplier,
        q=q,
        sort_by=sort_by,
    )
    rows = prepared["rows"]

    t0 = time.monotonic()
    print(f"[EXPORT FORNITORI] Avvio generazione ({len(rows)} righe)...", flush=True)
    try:
        xlsx_bytes = await asyncio.to_thread(build_supplier_catalog_workbook, rows)
    except Exception as exc:
        print(f"[EXPORT FORNITORI] ERRORE: {exc}", flush=True)
        raise HTTPException(
            status_code=500,
            detail=f"Errore durante la generazione dell'elenco fornitori Excel: {exc}",
        ) from exc

    elapsed = time.monotonic() - t0
    print(
        f"[EXPORT FORNITORI] Completato ({len(rows)} righe) in {elapsed:.2f}s ({len(xlsx_bytes) // 1024} KB)",
        flush=True,
    )

    is_filtered = any(
        v and v != "all" for v in (company_id, supplier, q)
    ) or only_with_supplier_code
    filename = (
        "Elenco_Fornitori_Codici_Descrizioni_Filtrato.xlsx"
        if is_filtered
        else "Elenco_Fornitori_Codici_Descrizioni.xlsx"
    )
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


def _format_reassociate_preview_response(
    result: dict[str, Any],
    filename: str,
    status_filter: str = "all",
    q: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    rows = result["rows"]
    sf = (status_filter or "all").strip().lower()
    if sf and sf != "all":
        rows = [r for r in rows if r["match_status"] == sf]
    if q and q.strip():
        ql = q.strip().lower()
        rows = [
            r for r in rows
            if any(ql in cell_txt.lower() for cell_txt in r["preview_values"])
        ]

    total_filtered = len(rows)
    safe_offset = max(0, offset)
    if limit and limit > 0:
        safe_limit = min(limit, 1000)
        page = rows[safe_offset : safe_offset + safe_limit]
    else:
        safe_limit = total_filtered
        page = rows[safe_offset:]

    return {
        "filename": filename,
        "sheet_name": result["sheet_name"],
        "desc_col": result["desc_col"],
        "insert_idx": result["insert_idx"],
        "orig_headers": result["orig_headers"],
        "output_headers": result["output_headers"],
        "counts": result["counts"],
        "total_filtered": total_filtered,
        "limit": safe_limit,
        "offset": safe_offset,
        "has_more": (safe_offset + len(page)) < total_filtered,
        "rows": [
            {
                "cells": r["preview_values"],
                "sap_code": r["sap_code"],
                "match_status": r["match_status"],
                "match_source": r["match_source"],
                "candidates_count": r["candidates_count"],
            }
            for r in page
        ],
    }


@app.post("/api/supplier-catalog/reassociate/upload")
async def upload_reassociate_excel(
    excel_file: UploadFile = File(...),
    desc_col: int = Form(3),
    multi_mode: str = Form("smart"),
    limit: int = Form(100),
    offset: int = Form(0),
) -> dict[str, Any]:
    mats = state.all_materials()
    if not mats:
        raise HTTPException(
            status_code=400,
            detail="Nessun articolo caricato nella sessione: carica prima le anagrafiche nello Step 1.",
        )

    raw_bytes = await excel_file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Il file Excel selezionato è vuoto.")

    filename = excel_file.filename or "Elenco_Verificato.xlsx"
    try:
        result = await asyncio.to_thread(
            reassociate_sap_codes_in_excel,
            excel_bytes=raw_bytes,
            materials=mats,
            companies=list(state.companies.values()),
            priority_order=list(state.priority_order),
            desc_col=desc_col,
            multi_mode=multi_mode,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Errore lettura file Excel: {exc}") from exc

    state.reassociate_upload = {"filename": filename, "bytes": raw_bytes}
    return _format_reassociate_preview_response(
        result=result,
        filename=filename,
        status_filter="all",
        q=None,
        limit=limit,
        offset=offset,
    )


@app.get("/api/supplier-catalog/reassociate/preview")
async def preview_reassociate_excel(
    desc_col: int = 3,
    multi_mode: str = "smart",
    status_filter: str = "all",
    q: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    mats = state.all_materials()
    if not mats:
        raise HTTPException(
            status_code=400,
            detail="Nessun articolo caricato nella sessione: carica prima le anagrafiche nello Step 1.",
        )
    if not state.reassociate_upload:
        raise HTTPException(
            status_code=400,
            detail="Carica prima un file Excel verificato da riassociare.",
        )

    try:
        result = await asyncio.to_thread(
            reassociate_sap_codes_in_excel,
            excel_bytes=state.reassociate_upload["bytes"],
            materials=mats,
            companies=list(state.companies.values()),
            priority_order=list(state.priority_order),
            desc_col=desc_col,
            multi_mode=multi_mode,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Errore elaborazione file Excel: {exc}") from exc

    return _format_reassociate_preview_response(
        result=result,
        filename=state.reassociate_upload["filename"],
        status_filter=status_filter,
        q=q,
        limit=limit,
        offset=offset,
    )


@app.get("/api/export/supplier-catalog/reassociate")
async def export_reassociated_excel(
    desc_col: int = 3,
    multi_mode: str = "smart",
) -> Response:
    mats = state.all_materials()
    if not mats:
        raise HTTPException(status_code=400, detail="Nessun articolo caricato nella sessione.")
    if not state.reassociate_upload:
        raise HTTPException(status_code=400, detail="Carica prima un file Excel verificato da riassociare.")

    t0 = time.monotonic()
    orig_name = state.reassociate_upload["filename"]
    print(f"[RIASSOCIA SAP] Avvio generazione Excel da '{orig_name}'...", flush=True)
    try:
        result = await asyncio.to_thread(
            reassociate_sap_codes_in_excel,
            excel_bytes=state.reassociate_upload["bytes"],
            materials=mats,
            companies=list(state.companies.values()),
            priority_order=list(state.priority_order),
            desc_col=desc_col,
            multi_mode=multi_mode,
        )
        xlsx_bytes = await asyncio.to_thread(build_reassociated_workbook, result)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        print(f"[RIASSOCIA SAP] ERRORE: {exc}", flush=True)
        raise HTTPException(
            status_code=500,
            detail=f"Errore durante la generazione del file Excel con Codice SAP: {exc}",
        ) from exc

    elapsed = time.monotonic() - t0
    print(
        f"[RIASSOCIA SAP] Completato ({result['counts']['total']} righe, "
        f"{result['counts']['matched']} associati, {result['counts']['multi']} multi, "
        f"{result['counts']['unmatched']} non trovati) in {elapsed:.2f}s ({len(xlsx_bytes) // 1024} KB)",
        flush=True,
    )

    stem = Path(orig_name).stem or "Elenco_Fornitori"
    safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("_") or "Elenco_Fornitori"
    if not safe_stem.endswith("_con_Codice_SAP"):
        filename = f"{safe_stem}_con_Codice_SAP.xlsx"
    else:
        filename = f"{safe_stem}.xlsx"

    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


# =============================================================================
# PORTABLE LOCAL AI WIZARD (100% PORTABLE, ZERO ADMIN INSTALL)
# =============================================================================
@app.get("/api/portable-ai/status")
async def portable_ai_status() -> dict[str, Any]:
    return await state.portable_ai.get_status()


@app.post("/api/portable-ai/setup")
async def portable_ai_setup(req: PortableSetupRequest) -> dict[str, Any]:
    try:
        dl = state.portable_ai.start_portable_setup(
            model_id=req.model_id,
            download_engine=req.download_engine,
            download_model=req.download_model,
        )
        return {"ok": True, "download": dl}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/portable-ai/cancel-download")
async def portable_ai_cancel_download() -> dict[str, Any]:
    state.portable_ai.cancel_download()
    return {"ok": True}


@app.post("/api/portable-ai/import-local")
async def portable_ai_import_local(req: PortableImportRequest) -> dict[str, Any]:
    try:
        res = state.portable_ai.import_local_file(source_path_str=req.source_path, kind=req.kind)
        return {**res, "status": await state.portable_ai.get_status()}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Errore importazione file: {exc}") from exc


@app.post("/api/portable-ai/pick-file")
async def portable_ai_pick_file(kind: str = "model") -> dict[str, Any]:
    try:
        chosen = state.portable_ai.pick_local_file_windows(kind=kind)
        return {"ok": True, "path": chosen or ""}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Errore selettore file: {exc}") from exc


@app.post("/api/portable-ai/open-folder")
async def portable_ai_open_folder(subfolder: str = "root") -> dict[str, Any]:
    try:
        opened = state.portable_ai.open_ai_folder(subfolder=subfolder)
        return {"ok": True, "path": opened}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Impossibile aprire cartella: {exc}") from exc


@app.post("/api/portable-ai/start")
async def portable_ai_start(req: PortableStartRequest) -> dict[str, Any]:
    try:
        status = await state.portable_ai.start_server(model_filename=req.model_filename)
        return {"ok": True, "status": status}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/portable-ai/stop")
async def portable_ai_stop() -> dict[str, Any]:
    state.portable_ai.stop_server()
    return {"ok": True, "status": await state.portable_ai.get_status()}


@app.post("/api/portable-ai/self-test")
async def portable_ai_self_test(req: PortableSelfTestRequest) -> dict[str, Any]:
    """Esegue un test tecnico guidato su una coppia reale di raccorderia Clamp DN50 vs 2\"."""
    mat_a = MaterialRecord(
        uid="test::A",
        company_id="testA",
        company_name="Azienda A.",
        company_prefix="A.",
        materiale="A.100055000010",
        descr_materiale="RACCORDO PORTAGOMMA CLAMP DN50 AISI 316L",
        gruppo_merci="R010",
        um_base="PZ",
        attributes=state.domain_engine.extract_attributes("RACCORDO PORTAGOMMA CLAMP DN50 AISI 316L", "R010"),
    )
    mat_b = MaterialRecord(
        uid="test::11",
        company_id="test11",
        company_name="Azienda 11",
        company_prefix="11",
        materiale="11100055000088",
        descr_materiale='PORTAG. TRI-CLAMP 2" 1.4404',
        gruppo_merci="R010",
        um_base="PZ",
        attributes=state.domain_engine.extract_attributes('PORTAG. TRI-CLAMP 2" 1.4404', "R010"),
    )
    ai_cfg = LocalAIConfig(
        enabled=True,
        provider=req.provider,
        base_url=req.base_url,
        model=req.model or state.portable_ai.active_model_filename or "local-model",
        strict_local_only=req.strict_local_only,
        temperature=0.0,
        timeout_seconds=90,
    )
    t0 = time.monotonic()
    try:
        verdict = await state.ai_client.evaluate_pair(mat_a, mat_b, ai_cfg)
        elapsed = round(time.monotonic() - t0, 2)
        return {
            "ok": True,
            "elapsed_seconds": elapsed,
            "sample_a": mat_a.descr_materiale,
            "sample_b": mat_b.descr_materiale,
            "verdict": verdict,
        }
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Test IA locale fallito: {exc}") from exc


# =============================================================================
# SESSION PERSISTENCE & BACKUP (SOPRAVVIVE A RIAVVII E AGGIORNAMENTI ZIP)
# =============================================================================
@app.get("/api/session/info")
async def get_session_info() -> dict[str, Any]:
    return state.get_persistence_info()


@app.get("/api/session/export")
async def export_session_backup() -> Response:
    if not state.companies and not state.clusters:
        raise HTTPException(status_code=400, detail="Nessuna sessione da salvare: carica prima almeno un'azienda.")
    gz_bytes = state.export_session_bytes()
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    filename = f"Sessione_Controllo_Codifica_{stamp}.codifica.json.gz"
    return Response(
        content=gz_bytes,
        media_type="application/gzip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/api/session/import")
async def import_session_backup(session_file: UploadFile = File(...)) -> dict[str, Any]:
    raw_bytes = await session_file.read()
    try:
        info = state.import_session_bytes(raw_bytes)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Errore importazione backup sessione: {exc}") from exc
    return {
        "ok": True,
        "persistence": info,
        "overview": await get_overview(),
    }


@app.post("/api/session/open-folder")
async def open_session_folder() -> dict[str, Any]:
    target = state.store.data_dir
    try:
        target.mkdir(parents=True, exist_ok=True)
        sys_name = platform.system()
        if sys_name == "Windows":
            os.startfile(str(target))  # type: ignore[attr-defined]
        elif sys_name == "Darwin":
            subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])
        return {"ok": True, "path": str(target)}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Impossibile aprire la cartella dati: {exc}") from exc


