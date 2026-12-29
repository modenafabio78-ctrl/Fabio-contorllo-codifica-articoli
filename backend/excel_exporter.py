from __future__ import annotations

import io
from collections import Counter
from typing import Any

import openpyxl
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo

from backend.models import CompanyDatasetSummary, DuplicateCluster, MaterialRecord
from backend.unified_table import build_unified_table

MAX_HORIZONTAL_CLONE_SLOTS = 12

HEADER_FILL = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
HEADER_CLONE_FILL = PatternFill(start_color="334155", end_color="334155", fill_type="solid")
HEADER_FONT = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
SUBHEADER_FILL = PatternFill(start_color="E2E8F0", end_color="E2E8F0", fill_type="solid")
SUBHEADER_FONT = Font(name="Calibri", size=11, bold=True, color="0F172A")

# Traffic-light fills (Verde = nessun clone, Arancio = possibile clone, Rosso = clone sicuro)
GREEN_FILL = PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid")
GREEN_BADGE_FILL = PatternFill(start_color="BBF7D0", end_color="BBF7D0", fill_type="solid")
GREEN_FONT = Font(name="Calibri", size=11, bold=True, color="166534")

ORANGE_FILL = PatternFill(start_color="FFEDD5", end_color="FFEDD5", fill_type="solid")
ORANGE_BADGE_FILL = PatternFill(start_color="FED7AA", end_color="FED7AA", fill_type="solid")
ORANGE_FONT = Font(name="Calibri", size=11, bold=True, color="9A3412")

RED_FILL = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
RED_BADGE_FILL = PatternFill(start_color="FECACA", end_color="FECACA", fill_type="solid")
RED_FONT = Font(name="Calibri", size=11, bold=True, color="991B1B")

AMBER_FILL = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
BLUE_FILL = PatternFill(start_color="DBEAFE", end_color="DBEAFE", fill_type="solid")

ALIGN_VCENTER = Alignment(vertical="center")
ALIGN_HEADER = Alignment(horizontal="left", vertical="center", wrap_text=True)

THIN_BORDER = Border(
    left=Side(style="thin", color="CBD5E1"),
    right=Side(style="thin", color="CBD5E1"),
    top=Side(style="thin", color="CBD5E1"),
    bottom=Side(style="thin", color="CBD5E1"),
)
CLONE_SEP_BORDER = Border(
    left=Side(style="medium", color="64748B"),
    right=Side(style="thin", color="CBD5E1"),
    top=Side(style="thin", color="CBD5E1"),
    bottom=Side(style="thin", color="CBD5E1"),
)


def _clean_excel_val(val: Any) -> Any:
    """Rimuove caratteri di controllo illegali per XML/Excel (frequenti negli export SAP) e blocca formule accidentali."""
    if isinstance(val, str):
        cleaned = ILLEGAL_CHARACTERS_RE.sub("", val)
        if cleaned.startswith("="):
            cleaned = "'" + cleaned
        if len(cleaned) > 32000:
            cleaned = cleaned[:32000] + "..."
        return cleaned
    return val


def _append_clean_row(ws: Any, values: list[Any]) -> None:
    ws.append([_clean_excel_val(v) for v in values])


def _style_sheet(ws: Any, freeze_cell: str = "A2", add_autofilter: bool = True) -> None:
    ws.freeze_panes = freeze_cell
    if add_autofilter and ws.max_row >= 1 and ws.max_column >= 1:
        ws.auto_filter.ref = f"A1:{get_column_letter(ws.max_column)}{ws.max_row}"
    for cell in ws[1]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = ALIGN_HEADER
        cell.border = THIN_BORDER
    ws.row_dimensions[1].height = 24

    for col_idx in range(1, ws.max_column + 1):
        max_len = 11
        for row_idx in range(1, min(ws.max_row + 1, 300)):
            val = ws.cell(row=row_idx, column=col_idx).value
            if val is not None:
                max_len = max(max_len, min(48, len(str(val)) + 3))
        ws.column_dimensions[get_column_letter(col_idx)].width = max_len


def build_export_workbook(
    companies: list[CompanyDatasetSummary],
    materials: list[MaterialRecord],
    clusters: list[DuplicateCluster],
    priority_order: list[str],
    unified_rows_override: list[dict[str, Any]] | None = None,
) -> bytes:
    """
    Genera un workbook Excel (.xlsx) professionale multi-foglio:
      1. Tabella_Unificata (PRIMO FOGLIO — Tabella Excel nativa con filtri multipli,
         ordinata per priorità A. > 11 > I > W, semaforo Verde/Arancio/Rosso e cloni allineati su colonne a destra)
      2. Riepilogo
      3. Anagrafica_Pulita (articoli unici mantenuti)
      4. Mappatura_Doppioni (transcodifica Codice Eliminato -> Codice Master Mantenuto)
      5. Record_Info_Unificati (tutti i record info acquisti rimappati sul Master)
      6. Da_Verificare (eventuali cluster ancora in sospeso)
    """
    materials_by_uid = {m.uid: m for m in materials}
    unified = build_unified_table(companies, materials, clusters, priority_order)
    if unified_rows_override is not None:
        unified["rows"] = unified_rows_override
        unified["total_rows"] = len(unified_rows_override)
        unified["max_clones"] = max((len(r["clones"]) for r in unified_rows_override), default=0)
        unified["counts"] = {
            "green": sum(1 for r in unified_rows_override if r["traffic_light"] == "green"),
            "orange": sum(1 for r in unified_rows_override if r["traffic_light"] == "orange"),
            "red": sum(1 for r in unified_rows_override if r["traffic_light"] == "red"),
        }

    eliminated_map: dict[str, tuple[str, DuplicateCluster]] = {}
    master_clones: dict[str, list[str]] = {}
    approved_clusters = [c for c in clusters if c.status in ("auto_approved", "approved")]
    pending_clusters = [c for c in clusters if c.status == "pending_review"]
    rejected_clusters = [c for c in clusters if c.status == "rejected"]

    for cl in approved_clusters:
        clones = [u for u in cl.member_uids if u != cl.master_uid]
        master_clones.setdefault(cl.master_uid, []).extend(clones)
        for u in clones:
            eliminated_map[u] = (cl.master_uid, cl)

    wb = openpyxl.Workbook()

    # =========================================================================
    # FOGLIO 1: TABELLA UNIFICATA CON FILTRI MULTIPLI, SEMAFORO E CLONI AFFIANCATI
    # =========================================================================
    ws_uni = wb.active
    ws_uni.title = "Tabella_Unificata"

    raw_max_clones = unified["max_clones"]
    clone_slots = max(1, min(raw_max_clones, MAX_HORIZONTAL_CLONE_SLOTS))
    has_overflow_col = raw_max_clones > MAX_HORIZONTAL_CLONE_SLOTS

    base_headers = [
        "Stato_Clone",
        "Priorita_Prefisso",
        "Prefisso",
        "Azienda",
        "Materiale",
        "Descr_Materiale",
        "Categoria_Tecnica",
        "Standard",
        "DN_Misura",
        "Lega_Materiale",
        "Elastomero",
        "Gruppo_Merci",
        "UM_Base",
        "Prezzo",
        "Divisa",
        "Fornitore",
        "Codice_Mat_Fornitore",
        "N_Cloni_Totali",
        "N_Cloni_Sicuri",
        "N_Cloni_Possibili",
    ]
    clone_headers: list[str] = []
    for slot_idx in range(1, clone_slots + 1):
        clone_headers.extend([
            f"Clone_{slot_idx}_Prefisso",
            f"Clone_{slot_idx}_Azienda",
            f"Clone_{slot_idx}_Codice",
            f"Clone_{slot_idx}_Descrizione",
            f"Clone_{slot_idx}_Stato",
            f"Clone_{slot_idx}_Confidenza_%",
            f"Clone_{slot_idx}_Motivo",
        ])
    if has_overflow_col:
        clone_headers.append("Altri_Cloni_Extra")

    all_uni_headers = base_headers + clone_headers
    _append_clean_row(ws_uni, all_uni_headers)

    base_col_count = len(base_headers)
    cols_per_clone = 7
    total_uni_cols = len(all_uni_headers)

    for row_data in unified["rows"]:
        row_vals: list[Any] = [
            row_data["traffic_label"],
            row_data["priority_label"],
            row_data["prefix"],
            row_data["company_name"],
            row_data["materiale"],
            row_data["descr_materiale"],
            row_data["category_label"],
            row_data["standards"],
            row_data["dn_sizes"] or row_data["volumes_l"],
            row_data["alloy"],
            row_data["elastomer"],
            row_data["gruppo_merci"],
            row_data["um_base"],
            row_data["prezzo"],
            row_data["divisa"],
            row_data["fornitori"],
            row_data["codici_mat_fornitore"],
            row_data["clones_total"],
            row_data["clones_certain"],
            row_data["clones_possible"],
        ]

        clones = row_data["clones"]
        visible_clones = clones[:clone_slots]
        for cl_item in visible_clones:
            row_vals.extend([
                cl_item["prefix"],
                cl_item["company_name"],
                cl_item["materiale"],
                cl_item["descr_materiale"],
                cl_item["status_label"],
                cl_item["confidence"],
                cl_item["reason"],
            ])

        if has_overflow_col and len(clones) > clone_slots:
            extra_txt = " | ".join(
                f"{c['materiale']} ({c['company_name']}, {c['status_label']} {c['confidence']}%)"
                for c in clones[clone_slots:]
            )
            row_vals.append(extra_txt)

        _append_clean_row(ws_uni, row_vals)
        r_idx = ws_uni.max_row

        # Color base row by traffic light (Green / Orange / Red)
        tl = row_data["traffic_light"]
        if tl == "green":
            row_fill, badge_fill, badge_font = GREEN_FILL, GREEN_BADGE_FILL, GREEN_FONT
        elif tl == "red":
            row_fill, badge_fill, badge_font = RED_FILL, RED_BADGE_FILL, RED_FONT
        else:
            row_fill, badge_fill, badge_font = ORANGE_FILL, ORANGE_BADGE_FILL, ORANGE_FONT

        for c_idx in range(1, base_col_count + 1):
            cell = ws_uni.cell(row=r_idx, column=c_idx)
            cell.fill = badge_fill if c_idx == 1 else row_fill
            if c_idx == 1:
                cell.font = badge_font
            cell.border = THIN_BORDER
            cell.alignment = ALIGN_VCENTER

        # Color ONLY populated aligned clone blocks on the right (skips empty trailing cells for 20x+ speedup!)
        for slot_idx, cl_item in enumerate(visible_clones):
            start_c = base_col_count + 1 + slot_idx * cols_per_clone
            cl_color = cl_item["status_color"]
            c_fill = RED_FILL if cl_color == "red" else ORANGE_FILL
            c_badge = RED_BADGE_FILL if cl_color == "red" else ORANGE_BADGE_FILL
            c_font = RED_FONT if cl_color == "red" else ORANGE_FONT

            for offset in range(cols_per_clone):
                col_i = start_c + offset
                cell = ws_uni.cell(row=r_idx, column=col_i)
                cell.border = CLONE_SEP_BORDER if offset == 0 else THIN_BORDER
                cell.alignment = ALIGN_VCENTER
                cell.fill = c_badge if offset == 4 else c_fill
                if offset in (2, 4):
                    cell.font = c_font

        if has_overflow_col and len(clones) > clone_slots:
            ov_cell = ws_uni.cell(row=r_idx, column=total_uni_cols)
            ov_cell.border = CLONE_SEP_BORDER
            ov_cell.alignment = ALIGN_VCENTER
            ov_cell.fill = ORANGE_FILL

    # Style header row & freeze first 5 columns (Stato, Priorità, Prefisso, Azienda, Materiale) + header
    ws_uni.freeze_panes = "F2"
    ws_uni.row_dimensions[1].height = 26
    for col_i in range(1, total_uni_cols + 1):
        h_cell = ws_uni.cell(row=1, column=col_i)
        is_clone_col = col_i > base_col_count
        h_cell.fill = HEADER_CLONE_FILL if is_clone_col else HEADER_FILL
        h_cell.font = HEADER_FONT
        h_cell.alignment = ALIGN_HEADER
        is_clone_start = is_clone_col and ((col_i - base_col_count - 1) % cols_per_clone == 0)
        h_cell.border = CLONE_SEP_BORDER if is_clone_start else THIN_BORDER

    # Column widths (sample first 250 rows for speed)
    sample_rows = min(ws_uni.max_row + 1, 250)
    for col_idx in range(1, total_uni_cols + 1):
        max_len = 12
        for row_idx in range(1, sample_rows):
            val = ws_uni.cell(row=row_idx, column=col_idx).value
            if val is not None:
                max_len = max(max_len, min(42, len(str(val)) + 3))
        ws_uni.column_dimensions[get_column_letter(col_idx)].width = max_len

    # Add native Excel Table with multi-column dropdown filters (NOTE: do NOT also set ws_uni.auto_filter!)
    if ws_uni.max_row >= 2:
        table_ref = f"A1:{get_column_letter(total_uni_cols)}{ws_uni.max_row}"
        excel_table = Table(displayName="TabellaUnificata", ref=table_ref)
        excel_table.tableStyleInfo = TableStyleInfo(
            name="TableStyleLight1",
            showFirstColumn=False,
            showLastColumn=False,
            showRowStripes=False,
            showColumnStripes=False,
        )
        ws_uni.add_table(excel_table)
    else:
        ws_uni.auto_filter.ref = f"A1:{get_column_letter(total_uni_cols)}1"

    # =========================================================================
    # FOGLIO 2: RIEPILOGO
    # =========================================================================
    ws_sum = wb.create_sheet("Riepilogo")
    ws_sum.append(["CONTROLLO CODIFICA ARTICOLI — RIEPILOGO BONIFICA", ""])
    ws_sum["A1"].font = Font(name="Calibri", size=14, bold=True, color="FFFFFF")
    ws_sum["A1"].fill = HEADER_FILL
    ws_sum["B1"].fill = HEADER_FILL
    ws_sum.merge_cells("A1:B1")
    ws_sum.row_dimensions[1].height = 28

    kept_materials = [m for m in materials if m.uid not in eliminated_map]
    kpi_rows = [
        ("Ordine di priorità prefissi applicato", " > ".join(priority_order)),
        ("Aziende analizzate", len(companies)),
        ("Totale articoli caricati", len(materials)),
        ("Tabella Unificata — VERDE (Nessun clone)", unified["counts"]["green"]),
        ("Tabella Unificata — ARANCIO (Possibile clone)", unified["counts"]["orange"]),
        ("Tabella Unificata — ROSSO (Clone sicuro)", unified["counts"]["red"]),
        ("Articoli unici mantenuti (Anagrafica Pulita)", len(kept_materials)),
        ("Doppioni eliminati (approvati)", len(eliminated_map)),
        ("Cluster ancora da verificare", len(pending_clusters)),
        ("Cluster rifiutati (non doppioni)", len(rejected_clusters)),
    ]
    for k, v in kpi_rows:
        ws_sum.append([k, v])
        r = ws_sum.max_row
        ws_sum.cell(row=r, column=1).font = Font(name="Calibri", size=11, bold=True)
        ws_sum.cell(row=r, column=1).border = THIN_BORDER
        ws_sum.cell(row=r, column=2).border = THIN_BORDER
        if "VERDE" in k:
            ws_sum.cell(row=r, column=2).fill = GREEN_FILL
        elif "ARANCIO" in k:
            ws_sum.cell(row=r, column=2).fill = ORANGE_FILL
        elif "ROSSO" in k:
            ws_sum.cell(row=r, column=2).fill = RED_FILL

    ws_sum.append([])
    ws_sum.append(["DETTAGLIO PER AZIENDA", "Prefisso", "Priorità", "Caricati", "Mantenuti", "Eliminati"])
    hdr_row = ws_sum.max_row
    for col in range(1, 7):
        c = ws_sum.cell(row=hdr_row, column=col)
        c.fill = SUBHEADER_FILL
        c.font = SUBHEADER_FONT
        c.border = THIN_BORDER

    loaded_by_comp = Counter(m.company_id for m in materials)
    elim_by_comp = Counter(materials_by_uid[u].company_id for u in eliminated_map if u in materials_by_uid)
    for comp in sorted(companies, key=lambda x: x.priority):
        tot = loaded_by_comp.get(comp.id, 0)
        el = elim_by_comp.get(comp.id, 0)
        _append_clean_row(ws_sum, [comp.name, comp.prefix, comp.priority, tot, tot - el, el])
        r = ws_sum.max_row
        for col in range(1, 7):
            ws_sum.cell(row=r, column=col).border = THIN_BORDER

    ws_sum.append([])
    ws_sum.append(["DETTAGLIO PER CATEGORIA TECNICA", "Articoli Caricati", "Mantenuti", "Eliminati"])
    cat_hdr = ws_sum.max_row
    for col in range(1, 5):
        c = ws_sum.cell(row=cat_hdr, column=col)
        c.fill = SUBHEADER_FILL
        c.font = SUBHEADER_FONT
        c.border = THIN_BORDER

    cat_tot = Counter(m.attributes.category_label for m in materials)
    cat_elim = Counter(materials_by_uid[u].attributes.category_label for u in eliminated_map if u in materials_by_uid)
    for cat_label, tot in cat_tot.most_common():
        el = cat_elim.get(cat_label, 0)
        _append_clean_row(ws_sum, [cat_label, tot, tot - el, el])
        r = ws_sum.max_row
        for col in range(1, 5):
            ws_sum.cell(row=r, column=col).border = THIN_BORDER

    for col_idx, width in enumerate([46, 24, 14, 14, 14, 14], 1):
        ws_sum.column_dimensions[get_column_letter(col_idx)].width = width

    # =========================================================================
    # FOGLIO 3: ANAGRAFICA PULITA (ARTICOLI UNICI MANTENUTI)
    # =========================================================================
    ws_clean = wb.create_sheet("Anagrafica_Pulita")
    ws_clean.append([
        "Azienda",
        "Prefisso",
        "Materiale",
        "Descr. materiale",
        "Categoria Tecnica",
        "Standard",
        "DN",
        "Lega / Materiale",
        "Elastomero",
        "Divisione",
        "Gruppo merci",
        "Tipo di materiale",
        "Unità misura base",
        "Gruppo acquisti",
        "Prezzo",
        "Divisa",
        "Autore",
        "In Anagrafica",
        "Cloni Accorpati",
        "Codici Eliminati Collegati",
        "Fornitori",
        "Codici Mat. Fornitore",
    ])

    for m in kept_materials:
        clones_uids = master_clones.get(m.uid, [])
        clone_codes = [materials_by_uid[u].materiale for u in clones_uids if u in materials_by_uid]
        suppliers = list(dict.fromkeys(
            f"{r.fornitore_code} {r.fornitore_name}".strip() for r in m.info_records if r.fornitore_code or r.fornitore_name
        ))
        sup_codes = list(dict.fromkeys(
            r.codice_mat_fornitore_raw for r in m.info_records if r.codice_mat_fornitore_raw
        ))
        _append_clean_row(ws_clean, [
            m.company_name,
            m.company_prefix or m.detected_prefix,
            m.materiale,
            m.descr_materiale,
            m.attributes.category_label,
            ", ".join(m.attributes.standards),
            "/".join(f"DN{d}" for d in m.attributes.dn_sizes),
            m.attributes.alloy,
            m.attributes.elastomer,
            m.divisione,
            m.gruppo_merci,
            m.tipo_materiale,
            m.um_base,
            m.gruppo_acquisti,
            m.prezzo,
            m.divisa,
            m.autore,
            "Sì" if m.has_anagrafica else "Solo Record Info",
            len(clone_codes),
            ", ".join(clone_codes),
            " | ".join(suppliers),
            " | ".join(sup_codes),
        ])
        if clone_codes:
            r = ws_clean.max_row
            ws_clean.cell(row=r, column=3).fill = GREEN_FILL
            ws_clean.cell(row=r, column=19).fill = GREEN_FILL
    _style_sheet(ws_clean)

    # =========================================================================
    # FOGLIO 4: MAPPATURA DOPPIONI (TRANSCODIFICA)
    # =========================================================================
    ws_map = wb.create_sheet("Mappatura_Doppioni")
    ws_map.append([
        "Cluster_ID",
        "Stato",
        "Livello_Match",
        "Confidenza_%",
        "Categoria",
        "Azienda_Eliminata",
        "Prefisso_Eliminato",
        "Codice_Eliminato",
        "Descr_Eliminata",
        "Azienda_Master",
        "Prefisso_Master",
        "Codice_Master_Mantenuto",
        "Descr_Master",
        "Motivazione",
        "Note_IA_Locale",
    ])

    level_labels = {
        "math_certainty": "Certezza Matematica (100%)",
        "ai_confirmed": "Confermato da IA Locale",
        "technical_high": "Match Tecnico Alto",
        "technical_review": "Match Tecnico Revisionato",
    }
    status_labels = {
        "auto_approved": "Auto-Approvato",
        "approved": "Approvato Operatore",
        "pending_review": "Da Verificare",
        "rejected": "Rifiutato",
    }

    for cl in approved_clusters:
        master = materials_by_uid.get(cl.master_uid)
        if not master:
            continue
        for uid in cl.member_uids:
            if uid == cl.master_uid:
                continue
            clone = materials_by_uid.get(uid)
            if not clone:
                continue
            _append_clean_row(ws_map, [
                cl.cluster_id,
                status_labels.get(cl.status, cl.status),
                level_labels.get(cl.match_level, cl.match_level),
                cl.confidence,
                cl.category_label,
                clone.company_name,
                clone.company_prefix or clone.detected_prefix,
                clone.materiale,
                clone.descr_materiale,
                master.company_name,
                master.company_prefix or master.detected_prefix,
                master.materiale,
                master.descr_materiale,
                cl.summary_reason,
                cl.ai_summary or "",
            ])
            r = ws_map.max_row
            ws_map.cell(row=r, column=8).fill = RED_FILL
            ws_map.cell(row=r, column=12).fill = GREEN_FILL
            if cl.match_level == "math_certainty":
                ws_map.cell(row=r, column=3).fill = BLUE_FILL
    _style_sheet(ws_map)

    # =========================================================================
    # FOGLIO 5: RECORD INFO UNIFICATI (RIMAPPATI SUL MASTER)
    # =========================================================================
    ws_info = wb.create_sheet("Record_Info_Unificati")
    ws_info.append([
        "Materiale_Master_Finale",
        "Materiale_Originale",
        "Azienda_Origine",
        "Rimappato_Da_Clone",
        "Record info acquisti",
        "Fornitore",
        "Fornitore_Ragione_Sociale",
        "Codice mat. fornitore",
        "Prezzo netto",
        "Prezzo netto ordine",
        "Divisa",
        "UM ordine",
        "Documento d'acquisto",
        "Data del documento",
        "Org. acquisti",
        "Gruppo acquisti",
    ])

    for m in materials:
        if m.uid in eliminated_map:
            master_uid, _ = eliminated_map[m.uid]
            master_rec = materials_by_uid.get(master_uid)
            master_code = master_rec.materiale if master_rec else m.materiale
            remapped = "Sì"
        else:
            master_code = m.materiale
            remapped = "No"
        for rec in m.info_records:
            _append_clean_row(ws_info, [
                master_code,
                m.materiale,
                m.company_name,
                remapped,
                rec.record_info,
                rec.fornitore_code,
                rec.fornitore_name,
                rec.codice_mat_fornitore_raw,
                rec.prezzo_netto,
                rec.prezzo_netto_ordine,
                rec.divisa,
                rec.um_ordine,
                rec.documento_acquisto,
                rec.data_documento,
                rec.org_acquisti,
                rec.gruppo_acquisti,
            ])
            if remapped == "Sì":
                ws_info.cell(row=ws_info.max_row, column=1).fill = AMBER_FILL
    _style_sheet(ws_info)

    # =========================================================================
    # FOGLIO 6: DA VERIFICARE (CLUSTER IN SOSPESO)
    # =========================================================================
    ws_pend = wb.create_sheet("Da_Verificare")
    ws_pend.append([
        "Cluster_ID",
        "Livello_Match",
        "Confidenza_%",
        "Categoria",
        "Master_Proposto",
        "Azienda_Master",
        "Descr_Master",
        "Clone_Candidato",
        "Azienda_Clone",
        "Descr_Clone",
        "Motivazione",
        "Note_IA_Locale",
    ])
    for cl in pending_clusters:
        master = materials_by_uid.get(cl.master_uid)
        if not master:
            continue
        for uid in cl.member_uids:
            if uid == cl.master_uid:
                continue
            clone = materials_by_uid.get(uid)
            if not clone:
                continue
            _append_clean_row(ws_pend, [
                cl.cluster_id,
                level_labels.get(cl.match_level, cl.match_level),
                cl.confidence,
                cl.category_label,
                master.materiale,
                master.company_name,
                master.descr_materiale,
                clone.materiale,
                clone.company_name,
                clone.descr_materiale,
                cl.summary_reason,
                cl.ai_summary or "",
            ])
            ws_pend.cell(row=ws_pend.max_row, column=3).fill = ORANGE_FILL
    _style_sheet(ws_pend)

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
