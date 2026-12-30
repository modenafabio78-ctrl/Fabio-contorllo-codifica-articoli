from __future__ import annotations

import io
import re
from collections import Counter
from typing import Any

import openpyxl
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, NamedStyle, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.filters import AutoFilter
from openpyxl.worksheet.table import Table, TableColumn, TableStyleInfo

from backend.deduplicator import get_prefix_priority_rank
from backend.models import CompanyDatasetSummary, DuplicateCluster, MaterialRecord
from backend.unified_table import build_unified_table

MAX_HORIZONTAL_CLONE_SLOTS = 12

HEADER_FILL = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
HEADER_CLONE_FILL = PatternFill(start_color="334155", end_color="334155", fill_type="solid")
HEADER_FONT = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
TITLE_FONT = Font(name="Calibri", size=14, bold=True, color="FFFFFF")
SUBHEADER_FILL = PatternFill(start_color="E2E8F0", end_color="E2E8F0", fill_type="solid")
SUBHEADER_FONT = Font(name="Calibri", size=11, bold=True, color="0F172A")
BOLD_FONT = Font(name="Calibri", size=11, bold=True, color="0F172A")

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


def _register_styles(wb: openpyxl.Workbook) -> None:
    styles = [
        NamedStyle(name="s_title", font=TITLE_FONT, fill=HEADER_FILL, alignment=ALIGN_VCENTER),
        NamedStyle(name="s_hdr", font=HEADER_FONT, fill=HEADER_FILL, alignment=ALIGN_HEADER, border=THIN_BORDER),
        NamedStyle(name="s_hdr_clone", font=HEADER_FONT, fill=HEADER_CLONE_FILL, alignment=ALIGN_HEADER, border=THIN_BORDER),
        NamedStyle(name="s_hdr_clone_sep", font=HEADER_FONT, fill=HEADER_CLONE_FILL, alignment=ALIGN_HEADER, border=CLONE_SEP_BORDER),
        NamedStyle(name="s_subhdr", font=SUBHEADER_FONT, fill=SUBHEADER_FILL, border=THIN_BORDER),
        NamedStyle(name="s_bold", font=BOLD_FONT, border=THIN_BORDER),
        NamedStyle(name="s_border", border=THIN_BORDER),
        NamedStyle(name="s_green", fill=GREEN_FILL, border=THIN_BORDER, alignment=ALIGN_VCENTER),
        NamedStyle(name="s_green_badge", fill=GREEN_BADGE_FILL, font=GREEN_FONT, border=THIN_BORDER, alignment=ALIGN_VCENTER),
        NamedStyle(name="s_orange", fill=ORANGE_FILL, border=THIN_BORDER, alignment=ALIGN_VCENTER),
        NamedStyle(name="s_orange_badge", fill=ORANGE_BADGE_FILL, font=ORANGE_FONT, border=THIN_BORDER, alignment=ALIGN_VCENTER),
        NamedStyle(name="s_red", fill=RED_FILL, border=THIN_BORDER, alignment=ALIGN_VCENTER),
        NamedStyle(name="s_red_badge", fill=RED_BADGE_FILL, font=RED_FONT, border=THIN_BORDER, alignment=ALIGN_VCENTER),
        NamedStyle(name="s_cl_red", fill=RED_FILL, border=THIN_BORDER, alignment=ALIGN_VCENTER),
        NamedStyle(name="s_cl_red_sep", fill=RED_FILL, border=CLONE_SEP_BORDER, alignment=ALIGN_VCENTER),
        NamedStyle(name="s_cl_red_code", fill=RED_FILL, font=RED_FONT, border=THIN_BORDER, alignment=ALIGN_VCENTER),
        NamedStyle(name="s_cl_red_badge", fill=RED_BADGE_FILL, font=RED_FONT, border=THIN_BORDER, alignment=ALIGN_VCENTER),
        NamedStyle(name="s_cl_org", fill=ORANGE_FILL, border=THIN_BORDER, alignment=ALIGN_VCENTER),
        NamedStyle(name="s_cl_org_sep", fill=ORANGE_FILL, border=CLONE_SEP_BORDER, alignment=ALIGN_VCENTER),
        NamedStyle(name="s_cl_org_code", fill=ORANGE_FILL, font=ORANGE_FONT, border=THIN_BORDER, alignment=ALIGN_VCENTER),
        NamedStyle(name="s_cl_org_badge", fill=ORANGE_BADGE_FILL, font=ORANGE_FONT, border=THIN_BORDER, alignment=ALIGN_VCENTER),
        NamedStyle(name="s_amber", fill=AMBER_FILL),
        NamedStyle(name="s_blue", fill=BLUE_FILL),
        NamedStyle(name="s_plain_green", fill=GREEN_FILL),
        NamedStyle(name="s_plain_orange", fill=ORANGE_FILL),
        NamedStyle(name="s_plain_red", fill=RED_FILL),
    ]
    for st in styles:
        wb.add_named_style(st)


def _cell(ws: Any, val: Any, style_name: str | None = None) -> WriteOnlyCell:
    c = WriteOnlyCell(ws, value=_clean_excel_val(val))
    if style_name:
        c.style = style_name
    return c


def _set_col_widths(ws: Any, widths: list[int]) -> None:
    for idx, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(idx)].width = w


def _append_header_row(ws: Any, headers: list[str], style_name: str = "s_hdr") -> None:
    ws.append([_cell(ws, h, style_name) for h in headers])


def build_export_workbook(
    companies: list[CompanyDatasetSummary],
    materials: list[MaterialRecord],
    clusters: list[DuplicateCluster],
    priority_order: list[str],
    unified_rows_override: list[dict[str, Any]] | None = None,
) -> bytes:
    """
    Genera un workbook Excel (.xlsx) professionale multi-foglio in modalità streaming
    (write_only=True + NamedStyle, fino a 15x più veloce e leggerissimo in RAM):
      1. Tabella_Unificata (Tabella Excel nativa con filtri multipli, semaforo Verde/Arancio/Rosso e cloni affiancati)
      2. Riepilogo
      3. Anagrafica_Pulita (articoli unici mantenuti)
      4. Mappatura_Doppioni (transcodifica Codice Eliminato -> Codice Master Mantenuto)
      5. Record_Info_Unificati (record info acquisti rimappati sul Master)
      6. Da_Verificare (cluster ancora in sospeso)

    Quando `unified_rows_override` è valorizzato ("Esporta Solo Filtrati"), anche i fogli 2-6
    vengono filtrati sugli articoli selezionati, rendendo l'export filtrato quasi istantaneo.
    """
    materials_by_uid = {m.uid: m for m in materials}
    unified = build_unified_table(companies, materials, clusters, priority_order)

    export_materials = materials
    export_clusters = clusters
    if unified_rows_override is not None:
        unified["rows"] = unified_rows_override
        unified["total_rows"] = len(unified_rows_override)
        unified["max_clones"] = max((len(r["clones"]) for r in unified_rows_override), default=0)
        unified["counts"] = {
            "green": sum(1 for r in unified_rows_override if r["traffic_light"] == "green"),
            "orange": sum(1 for r in unified_rows_override if r["traffic_light"] == "orange"),
            "red": sum(1 for r in unified_rows_override if r["traffic_light"] == "red"),
        }
        allowed_uids: set[str] = set()
        for r in unified_rows_override:
            allowed_uids.add(r["uid"])
            for cl_item in r.get("clones", []):
                if cl_item.get("uid"):
                    allowed_uids.add(cl_item["uid"])
        export_materials = [m for m in materials if m.uid in allowed_uids]
        export_clusters = [
            c for c in clusters
            if c.master_uid in allowed_uids or any(u in allowed_uids for u in c.member_uids)
        ]

    eliminated_map: dict[str, tuple[str, DuplicateCluster]] = {}
    master_clones: dict[str, list[str]] = {}
    approved_clusters = [c for c in export_clusters if c.status in ("auto_approved", "approved")]
    pending_clusters = [c for c in export_clusters if c.status == "pending_review"]
    rejected_clusters = [c for c in export_clusters if c.status == "rejected"]

    for cl in approved_clusters:
        clones = [u for u in cl.member_uids if u != cl.master_uid]
        master_clones.setdefault(cl.master_uid, []).extend(clones)
        for u in clones:
            eliminated_map[u] = (cl.master_uid, cl)

    wb = openpyxl.Workbook(write_only=True)
    _register_styles(wb)

    # =========================================================================
    # FOGLIO 1: TABELLA UNIFICATA CON FILTRI MULTIPLI, SEMAFORO E CLONI AFFIANCATI
    # =========================================================================
    ws_uni = wb.create_sheet("Tabella_Unificata")
    ws_uni.freeze_panes = "F2"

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
    base_widths = [18, 16, 10, 20, 20, 40, 24, 14, 14, 14, 14, 14, 10, 12, 9, 28, 24, 14, 14, 15]

    clone_headers: list[str] = []
    clone_widths: list[int] = []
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
        clone_widths.extend([12, 18, 18, 36, 18, 14, 34])
    if has_overflow_col:
        clone_headers.append("Altri_Cloni_Extra")
        clone_widths.append(44)

    all_uni_headers = base_headers + clone_headers
    base_col_count = len(base_headers)
    cols_per_clone = 7
    total_uni_cols = len(all_uni_headers)

    _set_col_widths(ws_uni, base_widths + clone_widths)

    # Header row
    hdr_cells = []
    for col_i, h_text in enumerate(all_uni_headers, 1):
        if col_i <= base_col_count:
            st = "s_hdr"
        elif (col_i - base_col_count - 1) % cols_per_clone == 0:
            st = "s_hdr_clone_sep"
        else:
            st = "s_hdr_clone"
        hdr_cells.append(_cell(ws_uni, h_text, st))
    ws_uni.append(hdr_cells)

    uni_row_count = 1
    for row_data in unified["rows"]:
        tl = row_data["traffic_light"]
        if tl == "green":
            r_style, b_style = "s_green", "s_green_badge"
        elif tl == "red":
            r_style, b_style = "s_red", "s_red_badge"
        else:
            r_style, b_style = "s_orange", "s_orange_badge"

        base_vals = [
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

        row_cells = [
            _cell(ws_uni, val, b_style if idx == 0 else r_style)
            for idx, val in enumerate(base_vals)
        ]

        clones = row_data["clones"]
        visible_clones = clones[:clone_slots]
        for cl_item in visible_clones:
            is_red_cl = cl_item["status_color"] == "red"
            st_sep = "s_cl_red_sep" if is_red_cl else "s_cl_org_sep"
            st_std = "s_cl_red" if is_red_cl else "s_cl_org"
            st_code = "s_cl_red_code" if is_red_cl else "s_cl_org_code"
            st_badge = "s_cl_red_badge" if is_red_cl else "s_cl_org_badge"
            row_cells.extend([
                _cell(ws_uni, cl_item["prefix"], st_sep),
                _cell(ws_uni, cl_item["company_name"], st_std),
                _cell(ws_uni, cl_item["materiale"], st_code),
                _cell(ws_uni, cl_item["descr_materiale"], st_std),
                _cell(ws_uni, cl_item["status_label"], st_badge),
                _cell(ws_uni, cl_item["confidence"], st_std),
                _cell(ws_uni, cl_item["reason"], st_std),
            ])

        if has_overflow_col and len(clones) > clone_slots:
            extra_txt = " | ".join(
                f"{c['materiale']} ({c['company_name']}, {c['status_label']} {c['confidence']}%)"
                for c in clones[clone_slots:]
            )
            row_cells.append(_cell(ws_uni, extra_txt, "s_cl_org_sep"))

        ws_uni.append(row_cells)
        uni_row_count += 1

    # Add native Excel Table with explicit TableColumn headings + AutoFilter (required in write_only mode)
    if uni_row_count >= 2:
        table_ref = f"A1:{get_column_letter(total_uni_cols)}{uni_row_count}"
        excel_table = Table(displayName="TabellaUnificata", ref=table_ref)
        excel_table.tableColumns = [
            TableColumn(id=i, name=h) for i, h in enumerate(all_uni_headers, 1)
        ]
        excel_table.autoFilter = AutoFilter(ref=table_ref)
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
    _set_col_widths(ws_sum, [46, 24, 14, 14, 14, 14])
    ws_sum.append([
        _cell(ws_sum, "CONTROLLO CODIFICA ARTICOLI — RIEPILOGO BONIFICA", "s_title"),
        _cell(ws_sum, "", "s_title"),
    ])

    kept_materials = [m for m in export_materials if m.uid not in eliminated_map]
    kpi_rows = [
        ("Ordine di priorità prefissi applicato", " > ".join(priority_order)),
        ("Modalità export", "Solo articoli filtrati" if unified_rows_override is not None else "Catalogo completo"),
        ("Aziende analizzate", len(companies)),
        ("Articoli inclusi nell'export", len(export_materials)),
        ("Tabella Unificata — VERDE (Nessun clone)", unified["counts"]["green"]),
        ("Tabella Unificata — ARANCIO (Possibile clone)", unified["counts"]["orange"]),
        ("Tabella Unificata — ROSSO (Clone sicuro)", unified["counts"]["red"]),
        ("Articoli unici mantenuti (Anagrafica Pulita)", len(kept_materials)),
        ("Doppioni eliminati (approvati)", len(eliminated_map)),
        ("Cluster ancora da verificare", len(pending_clusters)),
        ("Cluster rifiutati (non doppioni)", len(rejected_clusters)),
    ]
    for k, v in kpi_rows:
        val_style = "s_border"
        if "VERDE" in k:
            val_style = "s_green"
        elif "ARANCIO" in k:
            val_style = "s_orange"
        elif "ROSSO" in k:
            val_style = "s_red"
        ws_sum.append([_cell(ws_sum, k, "s_bold"), _cell(ws_sum, v, val_style)])

    ws_sum.append([])
    ws_sum.append([
        _cell(ws_sum, h, "s_subhdr")
        for h in ["DETTAGLIO PER AZIENDA", "Prefisso", "Priorità", "Caricati", "Mantenuti", "Eliminati"]
    ])

    loaded_by_comp = Counter(m.company_id for m in export_materials)
    elim_by_comp = Counter(materials_by_uid[u].company_id for u in eliminated_map if u in materials_by_uid)
    for comp in sorted(companies, key=lambda x: x.priority):
        tot = loaded_by_comp.get(comp.id, 0)
        el = elim_by_comp.get(comp.id, 0)
        ws_sum.append([
            _cell(ws_sum, val, "s_border")
            for val in [comp.name, comp.prefix, comp.priority, tot, tot - el, el]
        ])

    ws_sum.append([])
    ws_sum.append([
        _cell(ws_sum, h, "s_subhdr")
        for h in ["DETTAGLIO PER CATEGORIA TECNICA", "Articoli", "Mantenuti", "Eliminati"]
    ])

    cat_tot = Counter(m.attributes.category_label for m in export_materials)
    cat_elim = Counter(materials_by_uid[u].attributes.category_label for u in eliminated_map if u in materials_by_uid)
    for cat_label, tot in cat_tot.most_common():
        el = cat_elim.get(cat_label, 0)
        ws_sum.append([
            _cell(ws_sum, val, "s_border")
            for val in [cat_label, tot, tot - el, el]
        ])

    # =========================================================================
    # FOGLIO 3: ANAGRAFICA PULITA (ARTICOLI UNICI MANTENUTI)
    # =========================================================================
    ws_clean = wb.create_sheet("Anagrafica_Pulita")
    ws_clean.freeze_panes = "A2"
    clean_headers = [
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
    ]
    _set_col_widths(ws_clean, [20, 10, 20, 42, 24, 14, 12, 14, 12, 12, 14, 14, 12, 14, 12, 9, 14, 16, 14, 28, 30, 26])
    _append_header_row(ws_clean, clean_headers)

    clean_rows = 1
    for m in kept_materials:
        clones_uids = master_clones.get(m.uid, [])
        clone_codes = [materials_by_uid[u].materiale for u in clones_uids if u in materials_by_uid]
        suppliers = list(dict.fromkeys(
            f"{r.fornitore_code} {r.fornitore_name}".strip() for r in m.info_records if r.fornitore_code or r.fornitore_name
        ))
        sup_codes = list(dict.fromkeys(
            r.codice_mat_fornitore_raw for r in m.info_records if r.codice_mat_fornitore_raw
        ))
        vals = [
            _clean_excel_val(m.company_name),
            _clean_excel_val(m.company_prefix or m.detected_prefix),
            _clean_excel_val(m.materiale),
            _clean_excel_val(m.descr_materiale),
            _clean_excel_val(m.attributes.category_label),
            _clean_excel_val(", ".join(m.attributes.standards)),
            _clean_excel_val("/".join(f"DN{d}" for d in m.attributes.dn_sizes)),
            _clean_excel_val(m.attributes.alloy),
            _clean_excel_val(m.attributes.elastomer),
            _clean_excel_val(m.divisione),
            _clean_excel_val(m.gruppo_merci),
            _clean_excel_val(m.tipo_materiale),
            _clean_excel_val(m.um_base),
            _clean_excel_val(m.gruppo_acquisti),
            m.prezzo,
            _clean_excel_val(m.divisa),
            _clean_excel_val(m.autore),
            "Sì" if m.has_anagrafica else "Solo Record Info",
            len(clone_codes),
            _clean_excel_val(", ".join(clone_codes)),
            _clean_excel_val(" | ".join(suppliers)),
            _clean_excel_val(" | ".join(sup_codes)),
        ]
        if clone_codes:
            vals[2] = _cell(ws_clean, m.materiale, "s_plain_green")
            vals[18] = _cell(ws_clean, len(clone_codes), "s_plain_green")
        ws_clean.append(vals)
        clean_rows += 1
    ws_clean.auto_filter.ref = f"A1:{get_column_letter(len(clean_headers))}{clean_rows}"

    # =========================================================================
    # FOGLIO 4: MAPPATURA DOPPIONI (TRANSCODIFICA)
    # =========================================================================
    ws_map = wb.create_sheet("Mappatura_Doppioni")
    ws_map.freeze_panes = "A2"
    map_headers = [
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
    ]
    _set_col_widths(ws_map, [14, 18, 24, 14, 22, 20, 12, 20, 38, 20, 12, 20, 38, 36, 36])
    _append_header_row(ws_map, map_headers)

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

    map_rows = 1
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
            lvl_text = level_labels.get(cl.match_level, cl.match_level)
            row_vals: list[Any] = [
                _clean_excel_val(cl.cluster_id),
                _clean_excel_val(status_labels.get(cl.status, cl.status)),
                _cell(ws_map, lvl_text, "s_blue") if cl.match_level == "math_certainty" else _clean_excel_val(lvl_text),
                cl.confidence,
                _clean_excel_val(cl.category_label),
                _clean_excel_val(clone.company_name),
                _clean_excel_val(clone.company_prefix or clone.detected_prefix),
                _cell(ws_map, clone.materiale, "s_plain_red"),
                _clean_excel_val(clone.descr_materiale),
                _clean_excel_val(master.company_name),
                _clean_excel_val(master.company_prefix or master.detected_prefix),
                _cell(ws_map, master.materiale, "s_plain_green"),
                _clean_excel_val(master.descr_materiale),
                _clean_excel_val(cl.summary_reason),
                _clean_excel_val(cl.ai_summary or ""),
            ]
            ws_map.append(row_vals)
            map_rows += 1
    ws_map.auto_filter.ref = f"A1:{get_column_letter(len(map_headers))}{map_rows}"

    # =========================================================================
    # FOGLIO 5: RECORD INFO UNIFICATI (RIMAPPATI SUL MASTER)
    # =========================================================================
    ws_info = wb.create_sheet("Record_Info_Unificati")
    ws_info.freeze_panes = "A2"
    info_headers = [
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
    ]
    _set_col_widths(ws_info, [20, 20, 20, 16, 18, 14, 28, 22, 13, 15, 9, 11, 18, 16, 14, 14])
    _append_header_row(ws_info, info_headers)

    info_rows = 1
    for m in export_materials:
        if m.uid in eliminated_map:
            master_uid, _ = eliminated_map[m.uid]
            master_rec = materials_by_uid.get(master_uid)
            master_code = master_rec.materiale if master_rec else m.materiale
            remapped = True
        else:
            master_code = m.materiale
            remapped = False
        for rec in m.info_records:
            first_cell: Any = _cell(ws_info, master_code, "s_amber") if remapped else _clean_excel_val(master_code)
            ws_info.append([
                first_cell,
                _clean_excel_val(m.materiale),
                _clean_excel_val(m.company_name),
                "Sì" if remapped else "No",
                _clean_excel_val(rec.record_info),
                _clean_excel_val(rec.fornitore_code),
                _clean_excel_val(rec.fornitore_name),
                _clean_excel_val(rec.codice_mat_fornitore_raw),
                rec.prezzo_netto,
                rec.prezzo_netto_ordine,
                _clean_excel_val(rec.divisa),
                _clean_excel_val(rec.um_ordine),
                _clean_excel_val(rec.documento_acquisto),
                _clean_excel_val(rec.data_documento),
                _clean_excel_val(rec.org_acquisti),
                _clean_excel_val(rec.gruppo_acquisti),
            ])
            info_rows += 1
    ws_info.auto_filter.ref = f"A1:{get_column_letter(len(info_headers))}{info_rows}"

    # =========================================================================
    # FOGLIO 6: DA VERIFICARE (CLUSTER IN SOSPESO)
    # =========================================================================
    ws_pend = wb.create_sheet("Da_Verificare")
    ws_pend.freeze_panes = "A2"
    pend_headers = [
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
    ]
    _set_col_widths(ws_pend, [14, 24, 14, 22, 20, 20, 38, 20, 20, 38, 36, 36])
    _append_header_row(ws_pend, pend_headers)

    pend_rows = 1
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
            ws_pend.append([
                _clean_excel_val(cl.cluster_id),
                _clean_excel_val(level_labels.get(cl.match_level, cl.match_level)),
                _cell(ws_pend, cl.confidence, "s_plain_orange"),
                _clean_excel_val(cl.category_label),
                _clean_excel_val(master.materiale),
                _clean_excel_val(master.company_name),
                _clean_excel_val(master.descr_materiale),
                _clean_excel_val(clone.materiale),
                _clean_excel_val(clone.company_name),
                _clean_excel_val(clone.descr_materiale),
                _clean_excel_val(cl.summary_reason),
                _clean_excel_val(cl.ai_summary or ""),
            ])
            pend_rows += 1
    ws_pend.auto_filter.ref = f"A1:{get_column_letter(len(pend_headers))}{pend_rows}"

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


_EMPTY_SUPPLIER_CODE_TOKENS = {
    "", "-", "--", "---", ".", "..", "n/a", "na", "nd", "n.d.", "null", "none",
}


def build_supplier_catalog_rows(
    materials: list[MaterialRecord],
    clusters: list[DuplicateCluster],
    scope: str = "all",
    only_with_supplier_code: bool = False,
    deduplicate: bool = False,
    company_id: str | None = None,
    supplier: str | None = None,
    q: str | None = None,
    sort_by: str = "supplier",
) -> dict[str, Any]:
    """
    Prepara l'elenco strutturato (Nome Fornitore, Codice Materiale Fornitore, Nostra Descrizione)
    a partire dai Record Info Acquisti collegati agli articoli caricati.
    """
    materials_by_uid = {m.uid: m for m in materials}
    eliminated_to_master: dict[str, str] = {}
    if scope == "master_remapped":
        for cl in clusters:
            if cl.status in ("auto_approved", "approved"):
                for uid in cl.member_uids:
                    if uid != cl.master_uid:
                        eliminated_to_master[uid] = cl.master_uid

    supplier_counts: Counter[str] = Counter()
    supplier_display: dict[str, str] = {}
    seen_keys: set[tuple[str, str, str]] = set()
    duplicates_removed = 0
    prepared_rows: list[dict[str, Any]] = []

    comp_filter = (company_id or "").strip()
    sup_filter = (supplier or "").strip().casefold()
    query_filter = (q or "").strip().casefold()

    for m in materials:
        if comp_filter and comp_filter != "all" and m.company_id != comp_filter:
            continue

        target_m = m
        if scope == "master_remapped" and m.uid in eliminated_to_master:
            target_m = materials_by_uid.get(eliminated_to_master[m.uid], m)
        our_description = (target_m.descr_materiale or m.descr_materiale or "").strip()

        for rec in m.info_records:
            sup_name = (rec.fornitore_name or rec.fornitore_raw or rec.fornitore_code or "").strip()
            sup_code = (rec.codice_mat_fornitore_raw or "").strip()
            if not sup_name and not sup_code:
                continue

            has_code = bool(
                rec.codice_mat_fornitore_norm
                or (sup_code and sup_code.lower() not in _EMPTY_SUPPLIER_CODE_TOKENS)
            )

            if sup_name:
                sk = sup_name.casefold()
                supplier_counts[sk] += 1
                supplier_display.setdefault(sk, sup_name)

            if only_with_supplier_code and not has_code:
                continue

            if sup_filter and sup_filter != "all" and sup_name.casefold() != sup_filter:
                continue

            if query_filter:
                haystack_match = (
                    query_filter in sup_name.casefold()
                    or query_filter in sup_code.casefold()
                    or query_filter in our_description.casefold()
                    or query_filter in (m.materiale or "").casefold()
                )
                if not haystack_match:
                    continue

            if deduplicate:
                dedup_key = (
                    sup_name.casefold(),
                    sup_code.casefold(),
                    our_description.casefold(),
                )
                if dedup_key in seen_keys:
                    duplicates_removed += 1
                    continue
                seen_keys.add(dedup_key)

            prepared_rows.append({
                "nome_fornitore": sup_name,
                "codice_materiale_fornitore": sup_code,
                "nostra_descrizione": our_description,
                "_has_code": has_code,
            })

    if sort_by == "supplier_code":
        prepared_rows.sort(
            key=lambda r: (
                not r["_has_code"],
                r["codice_materiale_fornitore"].casefold(),
                r["nome_fornitore"].casefold(),
                r["nostra_descrizione"].casefold(),
            )
        )
    elif sort_by == "description":
        prepared_rows.sort(
            key=lambda r: (
                r["nostra_descrizione"].casefold(),
                r["nome_fornitore"].casefold(),
                r["codice_materiale_fornitore"].casefold(),
            )
        )
    else:
        prepared_rows.sort(
            key=lambda r: (
                r["nome_fornitore"] == "",
                r["nome_fornitore"].casefold(),
                r["codice_materiale_fornitore"] == "",
                r["codice_materiale_fornitore"].casefold(),
                r["nostra_descrizione"].casefold(),
            )
        )

    with_code = sum(1 for r in prepared_rows if r["_has_code"])
    without_code = len(prepared_rows) - with_code
    unique_suppliers = len({r["nome_fornitore"].casefold() for r in prepared_rows if r["nome_fornitore"]})

    clean_rows = [
        {
            "nome_fornitore": r["nome_fornitore"],
            "codice_materiale_fornitore": r["codice_materiale_fornitore"],
            "nostra_descrizione": r["nostra_descrizione"],
        }
        for r in prepared_rows
    ]

    suppliers_list = [
        {"name": supplier_display[sk], "count": cnt}
        for sk, cnt in sorted(
            supplier_counts.items(),
            key=lambda item: (-item[1], supplier_display[item[0]].casefold()),
        )
    ]

    return {
        "rows": clean_rows,
        "total_rows": len(clean_rows),
        "unique_suppliers": unique_suppliers,
        "with_supplier_code": with_code,
        "without_supplier_code": without_code,
        "duplicates_removed": duplicates_removed,
        "suppliers": suppliers_list,
    }


def build_supplier_catalog_workbook(rows: list[dict[str, Any]]) -> bytes:
    """
    Genera un workbook Excel (.xlsx) pulito in modalità streaming (write_only=True)
    con le 3 colonne richieste:
      1. Nome Fornitore
      2. Codice Materiale Fornitore
      3. Nostra Descrizione
    """
    wb = openpyxl.Workbook(write_only=True)
    _register_styles(wb)

    ws = wb.create_sheet("Elenco_Fornitori_Materiali")
    ws.freeze_panes = "A2"

    headers = [
        "Nome Fornitore",
        "Codice Materiale Fornitore",
        "Nostra Descrizione",
    ]
    _set_col_widths(ws, [38, 28, 56])
    _append_header_row(ws, headers)

    row_count = 1
    for r in rows:
        ws.append([
            _cell(ws, r.get("nome_fornitore", ""), "s_border"),
            _cell(ws, r.get("codice_materiale_fornitore", ""), "s_border"),
            _cell(ws, r.get("nostra_descrizione", ""), "s_border"),
        ])
        row_count += 1

    if row_count >= 2:
        table_ref = f"A1:C{row_count}"
        excel_table = Table(displayName="ElencoFornitoriMateriali", ref=table_ref)
        excel_table.tableColumns = [
            TableColumn(id=i, name=h) for i, h in enumerate(headers, 1)
        ]
        excel_table.autoFilter = AutoFilter(ref=table_ref)
        excel_table.tableStyleInfo = TableStyleInfo(
            name="TableStyleLight1",
            showFirstColumn=False,
            showLastColumn=False,
            showRowStripes=True,
            showColumnStripes=False,
        )
        ws.add_table(excel_table)
    else:
        ws.auto_filter.ref = "A1:C1"

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _cell_to_text(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, float) and val.is_integer():
        return str(int(val))
    return str(val).strip()


def _norm_match_text(val: Any) -> str:
    s = _cell_to_text(val)
    if s.startswith("'="):
        s = s[1:]
    s = re.sub(r"\s+", " ", s).strip()
    return s.casefold()


def _norm_alnum_text(val: Any) -> str:
    base = _norm_match_text(val)
    return re.sub(r"[^a-z0-9]+", " ", base).strip()


def _format_preview_cell(val: Any, num_fmt: str | None) -> str:
    if val is None:
        return ""
    if isinstance(val, bool):
        return "TRUE" if val else "FALSE"
    if isinstance(val, (int, float)):
        fmt = num_fmt or ""
        if "%" in fmt:
            pct = float(val) * 100.0
            if abs(pct - round(pct)) < 1e-6:
                return f"{int(round(pct))}%"
            return f"{pct:.1f}%"
        if isinstance(val, float) and val.is_integer():
            return str(int(val))
        return f"{val:g}"
    if hasattr(val, "strftime"):
        try:
            return val.strftime("%Y-%m-%d")
        except Exception:
            pass
    return str(val)


def _unique_table_headers(headers: list[str]) -> list[str]:
    """Garantisce intestazioni non vuote e univoche (case-insensitive) richieste dalle Tabelle Excel."""
    seen: dict[str, int] = {}
    out: list[str] = []
    for idx, raw_h in enumerate(headers, 1):
        base = _clean_excel_val((raw_h or "").strip()) or f"Colonna_{idx}"
        key = base.casefold()
        if key not in seen:
            seen[key] = 1
            out.append(base)
        else:
            seen[key] += 1
            candidate = f"{base}_{seen[key]}"
            while candidate.casefold() in seen:
                seen[key] += 1
                candidate = f"{base}_{seen[key]}"
            seen[candidate.casefold()] = 1
            out.append(candidate)
    return out


def reassociate_sap_codes_in_excel(
    excel_bytes: bytes,
    materials: list[MaterialRecord],
    companies: list[CompanyDatasetSummary],
    priority_order: list[str],
    desc_col: int = 3,
    multi_mode: str = "smart",
) -> dict[str, Any]:
    """
    Legge un file Excel arricchito (es. con Descrizione Fornitore e % combaciamento),
    riassocia il Codice Materiale SAP in base alla descrizione nella colonna `desc_col`
    (predefinito: Colonna C = 3, affinata con Nome Fornitore in A e Codice Mat. Fornitore in B),
    e prepara le righe con la nuova colonna `Codice Materiale SAP` inserita subito DAVANTI a `desc_col`.
    """
    wb = openpyxl.load_workbook(io.BytesIO(excel_bytes), read_only=True, data_only=True)
    try:
        sheet_name = wb.sheetnames[0]
        ws = wb[sheet_name]
        headers: list[str] = []
        raw_rows: list[tuple[list[Any], list[str]]] = []

        for row in ws.iter_rows():
            vals = [c.value for c in row]
            fmts = [c.number_format or "General" for c in row]
            if not any(v is not None and str(v).strip() != "" for v in vals):
                continue
            if not headers:
                headers = [_cell_to_text(v) for v in vals]
                continue
            raw_rows.append((vals, fmts))
    finally:
        wb.close()

    if not headers:
        raise ValueError("Il file Excel caricato è vuoto o non contiene intestazioni.")

    max_row_cols = max((len(v) for v, _ in raw_rows), default=len(headers))
    num_cols = max(len(headers), max_row_cols)
    if len(headers) < num_cols:
        headers.extend(f"Colonna_{i}" for i in range(len(headers) + 1, num_cols + 1))

    if desc_col < 1 or desc_col > num_cols:
        raise ValueError(
            f"La colonna descrizione selezionata (colonna {get_column_letter(max(1, desc_col))}) "
            f"non esiste nel file (il file ha {num_cols} colonne)."
        )

    # Sort loaded SAP materials deterministically by prefix priority then Materiale code
    company_priorities = {c.id: c.priority for c in companies}
    sorted_materials = sorted(
        materials,
        key=lambda m: (
            get_prefix_priority_rank(m, priority_order, company_priorities)[0],
            get_prefix_priority_rank(m, priority_order, company_priorities)[1],
            m.materiale.strip().upper(),
        ),
    )

    def _add_unique(idx_map: dict[Any, list[str]], key: Any, mat_code: str) -> None:
        bucket = idx_map.setdefault(key, [])
        if mat_code not in bucket:
            bucket.append(mat_code)

    idx_sup_code_desc: dict[tuple[str, str, str], list[str]] = {}
    idx_sup_desc: dict[tuple[str, str], list[str]] = {}
    idx_code_desc: dict[tuple[str, str], list[str]] = {}
    idx_desc: dict[str, list[str]] = {}
    idx_desc_alnum: dict[str, list[str]] = {}

    for m in sorted_materials:
        mat_code = (m.materiale or "").strip()
        if not mat_code:
            continue
        desc_norm = _norm_match_text(m.descr_materiale)
        desc_alnum = _norm_alnum_text(m.descr_materiale)
        if desc_norm:
            _add_unique(idx_desc, desc_norm, mat_code)
        if desc_alnum:
            _add_unique(idx_desc_alnum, desc_alnum, mat_code)

        for rec in m.info_records:
            sup_name = (rec.fornitore_name or rec.fornitore_raw or rec.fornitore_code or "").strip()
            sup_code = (rec.codice_mat_fornitore_raw or "").strip()
            sup_norm = _norm_match_text(sup_name)
            code_norm = _norm_match_text(sup_code)
            if desc_norm:
                if sup_norm and code_norm:
                    _add_unique(idx_sup_code_desc, (sup_norm, code_norm, desc_norm), mat_code)
                if sup_norm:
                    _add_unique(idx_sup_desc, (sup_norm, desc_norm), mat_code)
                if code_norm:
                    _add_unique(idx_code_desc, (code_norm, desc_norm), mat_code)

    insert_idx = desc_col - 1  # Insert right BEFORE desc_col (e.g. desc_col=3 -> index 2 = Col C)
    use_ab_context = desc_col >= 3

    # Pass 1: resolve candidate SAP codes for every row and count occurrences per key
    prelim: list[dict[str, Any]] = []
    key_occurrences: Counter[Any] = Counter()

    for vals, fmts in raw_rows:
        padded_vals = list(vals) + [None] * max(0, num_cols - len(vals))
        padded_fmts = list(fmts) + ["General"] * max(0, num_cols - len(fmts))
        padded_vals = padded_vals[:num_cols]
        padded_fmts = padded_fmts[:num_cols]

        desc_val = padded_vals[insert_idx]
        desc_norm = _norm_match_text(desc_val)
        desc_alnum = _norm_alnum_text(desc_val)
        sup_norm = _norm_match_text(padded_vals[0]) if use_ab_context else ""
        code_norm = _norm_match_text(padded_vals[1]) if use_ab_context else ""

        candidates: list[str] = []
        match_source = "non_trovato"
        disambig_key: Any = None

        if desc_norm:
            if sup_norm and code_norm and (sup_norm, code_norm, desc_norm) in idx_sup_code_desc:
                disambig_key = ("scd", sup_norm, code_norm, desc_norm)
                candidates = idx_sup_code_desc[(sup_norm, code_norm, desc_norm)]
                match_source = "fornitore_codice_descrizione"
            elif sup_norm and (sup_norm, desc_norm) in idx_sup_desc:
                disambig_key = ("sd", sup_norm, desc_norm)
                candidates = idx_sup_desc[(sup_norm, desc_norm)]
                match_source = "fornitore_descrizione"
            elif code_norm and (code_norm, desc_norm) in idx_code_desc:
                disambig_key = ("cd", code_norm, desc_norm)
                candidates = idx_code_desc[(code_norm, desc_norm)]
                match_source = "codice_descrizione"
            elif desc_norm in idx_desc:
                disambig_key = ("d", desc_norm)
                candidates = idx_desc[desc_norm]
                match_source = "descrizione"
            elif desc_alnum and desc_alnum in idx_desc_alnum:
                disambig_key = ("da", desc_alnum)
                candidates = idx_desc_alnum[desc_alnum]
                match_source = "descrizione_normalizzata"

        if disambig_key is not None:
            key_occurrences[disambig_key] += 1

        prelim.append({
            "orig_vals": padded_vals,
            "orig_fmts": padded_fmts,
            "candidates": candidates,
            "match_source": match_source,
            "disambig_key": disambig_key,
        })

    # Pass 2: assign final SAP code respecting multi_mode ('smart' | 'all' | 'first_priority')
    key_cursor: Counter[Any] = Counter()
    output_headers = headers[:insert_idx] + ["Codice Materiale SAP"] + headers[insert_idx:]
    output_rows: list[dict[str, Any]] = []
    counts = {"total": len(prelim), "matched": 0, "multi": 0, "unmatched": 0}

    for item in prelim:
        cands: list[str] = item["candidates"]
        dkey = item["disambig_key"]

        if not cands:
            sap_code = ""
            status = "unmatched"
        elif len(cands) == 1:
            sap_code = cands[0]
            status = "matched"
        else:
            if multi_mode == "first_priority":
                sap_code = cands[0]
                status = "matched"
            elif multi_mode == "all":
                sap_code = " | ".join(cands)
                status = "multi"
            else:
                # Smart mode: if file has the exact same number of rows for this key as matching SAP codes,
                # assign them 1-to-1 in priority order; otherwise list all codes separated by ' | '.
                if dkey is not None and key_occurrences[dkey] == len(cands):
                    pos = key_cursor[dkey]
                    key_cursor[dkey] += 1
                    sap_code = cands[pos]
                    status = "matched"
                else:
                    sap_code = " | ".join(cands)
                    status = "multi"

        counts[status] += 1

        out_vals = item["orig_vals"][:insert_idx] + [sap_code] + item["orig_vals"][insert_idx:]
        out_fmts = item["orig_fmts"][:insert_idx] + ["General"] + item["orig_fmts"][insert_idx:]
        preview_vals = [_format_preview_cell(v, f) for v, f in zip(out_vals, out_fmts)]

        output_rows.append({
            "values": out_vals,
            "formats": out_fmts,
            "preview_values": preview_vals,
            "sap_code": sap_code,
            "match_status": status,
            "match_source": item["match_source"],
            "candidates_count": len(cands),
        })

    return {
        "sheet_name": sheet_name,
        "desc_col": desc_col,
        "insert_idx": insert_idx,
        "orig_headers": headers,
        "output_headers": output_headers,
        "counts": counts,
        "rows": output_rows,
    }


def build_reassociated_workbook(result: dict[str, Any]) -> bytes:
    """
    Genera il workbook Excel (.xlsx) finale in modalità streaming (write_only=True)
    con la colonna `Codice Materiale SAP` inserita davanti alla colonna descrizione originale,
    mantenendo tutte le altre colonne e i formati numerici/percentuali del file caricato.
    """
    wb = openpyxl.Workbook(write_only=True)
    _register_styles(wb)

    raw_title = (result.get("sheet_name") or "Elenco_Con_Codice_SAP").strip()
    safe_title = re.sub(r"[:\\/?*\[\]]", "_", raw_title)[:31] or "Elenco_Con_Codice_SAP"
    ws = wb.create_sheet(safe_title)
    ws.freeze_panes = "A2"

    insert_idx: int = int(result["insert_idx"])
    headers = _unique_table_headers(list(result["output_headers"]))
    total_cols = len(headers)

    widths: list[int] = []
    for i, h in enumerate(headers):
        hl = h.lower()
        if i == insert_idx:
            widths.append(24)
        elif "descr" in hl:
            widths.append(48)
        elif "fornitore" in hl and "cod" not in hl:
            widths.append(36)
        elif "cod" in hl:
            widths.append(26)
        elif "%" in hl or "perc" in hl or "combac" in hl or "match" in hl:
            widths.append(18)
        else:
            widths.append(22)
    _set_col_widths(ws, widths)
    _append_header_row(ws, headers)

    row_count = 1
    for r in result["rows"]:
        vals = r["values"]
        fmts = r["formats"]
        status = r["match_status"]
        sap_style = (
            "s_green" if status == "matched"
            else ("s_orange" if status == "multi" else "s_red")
        )
        row_cells = []
        for idx, (val, num_fmt) in enumerate(zip(vals, fmts)):
            if idx == insert_idx:
                c = _cell(ws, val, sap_style)
            else:
                c = _cell(ws, val, "s_border")
                if num_fmt and num_fmt != "General":
                    c.number_format = num_fmt
            row_cells.append(c)
        ws.append(row_cells)
        row_count += 1

    last_col_letter = get_column_letter(total_cols)
    if row_count >= 2:
        table_ref = f"A1:{last_col_letter}{row_count}"
        excel_table = Table(displayName="ElencoConCodiceSAP", ref=table_ref)
        excel_table.tableColumns = [
            TableColumn(id=i, name=h) for i, h in enumerate(headers, 1)
        ]
        excel_table.autoFilter = AutoFilter(ref=table_ref)
        excel_table.tableStyleInfo = TableStyleInfo(
            name="TableStyleLight1",
            showFirstColumn=False,
            showLastColumn=False,
            showRowStripes=True,
            showColumnStripes=False,
        )
        ws.add_table(excel_table)
    else:
        ws.auto_filter.ref = f"A1:{last_col_letter}1"

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


