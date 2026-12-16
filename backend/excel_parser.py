from __future__ import annotations

import datetime as dt
import io
import re
from collections import Counter
from typing import Any, Optional

import openpyxl

from backend.domain_engine import DomainEngine
from backend.models import CompanyDatasetSummary, InfoRecord, MaterialRecord

EXCEL_EPOCH = dt.datetime(1899, 12, 30)

INVALID_SUPPLIER_CODES = {
    "", "-", "--", "---", ".", "..", "0", "00", "000", "n/a", "na", "nd", "n.d.", "null", "none",
}


def _norm_header(header: Any) -> str:
    if header is None:
        return ""
    s = str(header).strip().lower()
    s = re.sub(r"[àáâã]", "a", s)
    s = re.sub(r"[èéêë]", "e", s)
    s = re.sub(r"[ìíîï]", "i", s)
    s = re.sub(r"[òóôõ]", "o", s)
    s = re.sub(r"[ùúûü]", "u", s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return s.strip()


def _as_str(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, float) and val.is_integer():
        return str(int(val))
    return str(val).strip()


def _as_float(val: Any) -> Optional[float]:
    if val is None or val == "":
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip().replace(" ", "")
    if not s:
        return None
    # Handle Italian decimals like "1.234,56" or "19,38"
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def _as_date_str(val: Any) -> str:
    if val is None or val == "":
        return ""
    if isinstance(val, dt.datetime):
        return val.strftime("%Y-%m-%d")
    if isinstance(val, dt.date):
        return val.strftime("%Y-%m-%d")
    if isinstance(val, (int, float)) and 20000 <= float(val) <= 80000:
        d = EXCEL_EPOCH + dt.timedelta(days=int(val))
        return d.strftime("%Y-%m-%d")
    s = str(val).strip()
    if s.isdigit() and 20000 <= int(s) <= 80000:
        d = EXCEL_EPOCH + dt.timedelta(days=int(s))
        return d.strftime("%Y-%m-%d")
    return s


def normalize_supplier_code(fornitore_val: str, fornitore_div_val: str = "") -> tuple[str, str]:
    """
    Normalizza il codice fornitore (rimuovendo zeri iniziali, es. '0001061343' -> '1061343')
    ed estrae il nome fornitore leggibile.
    """
    code = _as_str(fornitore_val)
    full = _as_str(fornitore_div_val)
    name = full

    if not code and full:
        m = re.match(r"^0*(\d{3,15})\b\s*(.*)$", full)
        if m:
            code = m.group(1)
            name = m.group(2).strip()
    elif full:
        # Remove leading supplier code from full string to keep clean supplier name
        m = re.match(r"^0*(\d{3,15})\b\s*(.*)$", full)
        if m and m.group(2).strip():
            name = m.group(2).strip()

    code_norm = code.strip().upper()
    if code_norm.isdigit():
        code_norm = code_norm.lstrip("0") or "0"
    return code_norm, name


def normalize_supplier_material_code(raw_code: str) -> str:
    """
    Normalizza il Codice mat. fornitore per la certezza matematica.
    Rimuove spazi, converte in maiuscolo e ignora valori vuoti/segnaposto.
    """
    s = _as_str(raw_code).strip()
    if not s:
        return ""
    if s.lower() in INVALID_SUPPLIER_CODES:
        return ""
    # Remove whitespace and common separators while keeping alphanumeric characters
    compact = re.sub(r"[\s\-_./]+", "", s).upper()
    if len(compact) < 2 or compact.lower() in INVALID_SUPPLIER_CODES:
        return ""
    return compact


def detect_prefix(materiale: str, known_prefixes: list[str]) -> tuple[str, str]:
    """
    Identifica il prefisso aziendale iniziale sul codice Materiale (longest-match first).
    Restituisce (prefisso_trovato, resto_codice).
    """
    mat = (materiale or "").strip()
    mat_upper = mat.upper()
    sorted_prefixes = sorted(
        [p.strip() for p in known_prefixes if p and p.strip()],
        key=lambda x: len(x),
        reverse=True,
    )
    for pref in sorted_prefixes:
        if mat_upper.startswith(pref.upper()):
            return pref, mat[len(pref):].lstrip(".-_ ")

    # Heuristic fallback detection for unknown prefixes like "A.", "W", "I", "11"
    m = re.match(r"^([A-Z]{1,3}\.|[A-Z]{1,2}(?=\d)|11(?=\d{5,}))(.*)$", mat_upper)
    if m:
        return m.group(1), m.group(2).lstrip(".-_ ")
    return "", mat


def _find_col(headers_norm: list[str], candidates: list[str], exact_first: bool = True) -> Optional[int]:
    if exact_first:
        for cand in candidates:
            cn = _norm_header(cand)
            for idx, h in enumerate(headers_norm):
                if h == cn:
                    return idx
    for cand in candidates:
        cn = _norm_header(cand)
        for idx, h in enumerate(headers_norm):
            if cn in h:
                return idx
    return None


def _read_excel_rows(file_bytes: bytes, sheet_name: Optional[str] = None) -> tuple[list[str], list[list[Any]]]:
    wb = openpyxl.load_workbook(io.BytesIO(file_bytes), read_only=True, data_only=True)
    try:
        ws = wb[sheet_name] if (sheet_name and sheet_name in wb.sheetnames) else wb[wb.sheetnames[0]]
        rows_iter = ws.iter_rows(values_only=True)
        headers: list[str] = []
        data_rows: list[list[Any]] = []
        for row in rows_iter:
            vals = list(row)
            if not headers:
                if any(v is not None and str(v).strip() != "" for v in vals):
                    headers = [_as_str(v) for v in vals]
                continue
            if any(v is not None and str(v).strip() != "" for v in vals):
                data_rows.append(vals)
        return headers, data_rows
    finally:
        wb.close()


def _cell(row: list[Any], idx: Optional[int]) -> Any:
    if idx is None or idx >= len(row):
        return None
    return row[idx]


def parse_company_pair(
    company_id: str,
    company_name: str,
    company_prefix: str,
    priority: int,
    anagrafica_bytes: Optional[bytes],
    anagrafica_filename: str,
    info_bytes: Optional[bytes],
    info_filename: str,
    known_prefixes: list[str],
    domain_engine: DomainEngine,
    include_orphans: bool = True,
) -> tuple[CompanyDatasetSummary, list[MaterialRecord]]:
    """
    Carica una coppia di fogli SAP per un'azienda:
      - File 1 (Anagrafica Materiali, tipo Cartel1.xlsx / MM60)
      - File 2 (Record info acquisti, tipo Cartel_2.xlsx / ME1M)
    Esegue la join 1:N su chiave primaria Materiale e arricchisce con attributi tecnici.
    """
    warnings: list[str] = []
    materials_by_code: dict[str, MaterialRecord] = {}
    prefix_counter: Counter[str] = Counter()

    all_prefixes = list(dict.fromkeys(([company_prefix] if company_prefix else []) + known_prefixes))

    # --- 1. Parse Anagrafica Materiali (Cartel1) ---
    if anagrafica_bytes:
        headers, rows = _read_excel_rows(anagrafica_bytes)
        h_norm = [_norm_header(h) for h in headers]

        col_mat = _find_col(h_norm, ["materiale", "codice materiale", "cod materiale", "material"])
        if col_mat is None:
            raise ValueError(
                f"Colonna chiave primaria 'Materiale' non trovata nel file Anagrafica '{anagrafica_filename}'. "
                f"Colonne trovate: {', '.join(headers[:10])}"
            )

        col_div = _find_col(h_norm, ["divisione", "plant"])
        col_desc = _find_col(h_norm, ["descr materiale", "descrizione materiale", "descrizione", "testo breve materiale", "material description"])
        col_mod = _find_col(h_norm, ["ultima modifica", "data modifica"])
        col_tipo = _find_col(h_norm, ["tipo di materiale", "tipo materiale", "material type"])
        col_gm = _find_col(h_norm, ["gruppo merci", "material group"])
        col_um = _find_col(h_norm, ["unita misura base", "um base", "unita di misura", "um"])
        col_ga = _find_col(h_norm, ["gruppo acquisti", "purchasing group"])
        col_prezzo = _find_col(h_norm, ["prezzo", "prezzo medio", "prezzo standard"])
        col_divisa = _find_col(h_norm, ["divisa", "valuta", "currency"])
        col_uprezzo = _find_col(h_norm, ["unita di prezzo", "unita prezzo"])
        col_autore = _find_col(h_norm, ["autore", "creato da"])

        for row in rows:
            mat_code = _as_str(_cell(row, col_mat))
            if not mat_code:
                continue

            det_pref, mat_no_pref = detect_prefix(mat_code, all_prefixes)
            if det_pref:
                prefix_counter[det_pref] += 1

            raw_dict = {headers[i]: (row[i] if i < len(row) else None) for i in range(len(headers)) if headers[i]}
            desc = _as_str(_cell(row, col_desc))
            gm = _as_str(_cell(row, col_gm))
            um = _as_str(_cell(row, col_um))

            if mat_code in materials_by_code:
                # Duplicate row in same Anagrafica file (e.g. multiple Divisioni) — keep richest description
                existing = materials_by_code[mat_code]
                if not existing.descr_materiale and desc:
                    existing.descr_materiale = desc
                if existing.prezzo is None:
                    existing.prezzo = _as_float(_cell(row, col_prezzo))
                continue

            uid = f"{company_id}::{mat_code}"
            materials_by_code[mat_code] = MaterialRecord(
                uid=uid,
                company_id=company_id,
                company_name=company_name,
                company_prefix=company_prefix or det_pref,
                materiale=mat_code,
                detected_prefix=det_pref,
                materiale_without_prefix=mat_no_pref,
                divisione=_as_str(_cell(row, col_div)),
                descr_materiale=desc,
                tipo_materiale=_as_str(_cell(row, col_tipo)),
                gruppo_merci=gm,
                um_base=um,
                gruppo_acquisti=_as_str(_cell(row, col_ga)),
                prezzo=_as_float(_cell(row, col_prezzo)),
                divisa=_as_str(_cell(row, col_divisa)),
                unita_prezzo=_as_str(_cell(row, col_uprezzo)),
                autore=_as_str(_cell(row, col_autore)),
                ultima_modifica=_as_date_str(_cell(row, col_mod)),
                has_anagrafica=True,
                raw_anagrafica=raw_dict,
            )

    # --- 2. Parse Record info acquisti (Cartel_2) ---
    info_count = 0
    orphan_count = 0
    if info_bytes:
        headers, rows = _read_excel_rows(info_bytes)
        h_norm = [_norm_header(h) for h in headers]

        col_mat = _find_col(h_norm, ["materiale", "codice materiale", "material"])
        if col_mat is None:
            raise ValueError(
                f"Colonna chiave primaria 'Materiale' non trovata nel file Record Info '{info_filename}'. "
                f"Colonne trovate: {', '.join(headers[:10])}"
            )

        col_rec = _find_col(h_norm, ["record info acquisti", "record info", "info record"])
        col_forn_div = _find_col(h_norm, ["fornitore divisione fornitrice", "fornitore divisione", "ragione sociale"])
        col_forn = _find_col(h_norm, ["fornitore", "codice fornitore", "vendor"])
        col_cod_forn = _find_col(h_norm, ["codice mat fornitore", "codice materiale fornitore", "cod mat fornitore", "supplier material"])
        col_pnetto = _find_col(h_norm, ["prezzo netto", "net price"])
        col_pord = _find_col(h_norm, ["prezzo netto ordine", "order net price"])
        col_divisa = _find_col(h_norm, ["divisa", "valuta"])
        col_uprezzo = _find_col(h_norm, ["unita di prezzo", "unita prezzo"])
        col_umord = _find_col(h_norm, ["um ordine d acquisto", "um ordine", "um prz ord acq"])
        col_doc = _find_col(h_norm, ["documento d acquisto", "documento acquisto", "ordine"])
        col_data = _find_col(h_norm, ["data del documento", "data documento"])
        col_mat_gm = _find_col(h_norm, ["materiale gruppo merci", "descrizione", "testo breve"])
        col_org = _find_col(h_norm, ["org acquisti", "organizzazione acquisti"])
        col_ga = _find_col(h_norm, ["gruppo acquisti"])
        col_gm = _find_col(h_norm, ["gruppo merci"])

        for row in rows:
            mat_code = _as_str(_cell(row, col_mat))
            if not mat_code:
                continue

            info_count += 1
            forn_raw = _as_str(_cell(row, col_forn))
            forn_div_raw = _as_str(_cell(row, col_forn_div))
            forn_code, forn_name = normalize_supplier_code(forn_raw, forn_div_raw)
            cod_forn_raw = _as_str(_cell(row, col_cod_forn))
            cod_forn_norm = normalize_supplier_material_code(cod_forn_raw)
            mat_gm_text = _as_str(_cell(row, col_mat_gm))

            raw_dict = {headers[i]: (row[i] if i < len(row) else None) for i in range(len(headers)) if headers[i]}

            rec = InfoRecord(
                record_info=_as_str(_cell(row, col_rec)),
                fornitore_raw=forn_div_raw or forn_raw,
                fornitore_code=forn_code,
                fornitore_name=forn_name,
                materiale=mat_code,
                codice_mat_fornitore_raw=cod_forn_raw,
                codice_mat_fornitore_norm=cod_forn_norm,
                prezzo_netto=_as_float(_cell(row, col_pnetto)),
                prezzo_netto_ordine=_as_float(_cell(row, col_pord)),
                divisa=_as_str(_cell(row, col_divisa)),
                unita_prezzo=_as_str(_cell(row, col_uprezzo)),
                um_ordine=_as_str(_cell(row, col_umord)),
                documento_acquisto=_as_str(_cell(row, col_doc)),
                data_documento=_as_date_str(_cell(row, col_data)),
                materiale_gruppo_merci=mat_gm_text,
                org_acquisti=_as_str(_cell(row, col_org)),
                gruppo_acquisti=_as_str(_cell(row, col_ga)),
                raw_row=raw_dict,
            )

            if mat_code not in materials_by_code:
                orphan_count += 1
                if not include_orphans:
                    continue
                det_pref, mat_no_pref = detect_prefix(mat_code, all_prefixes)
                if det_pref:
                    prefix_counter[det_pref] += 1
                # Recover description from "Materiale/gruppo merci" stripping the material code prefix
                desc = mat_gm_text
                if desc.upper().startswith(mat_code.upper()):
                    desc = desc[len(mat_code):].strip(" -:")
                uid = f"{company_id}::{mat_code}"
                materials_by_code[mat_code] = MaterialRecord(
                    uid=uid,
                    company_id=company_id,
                    company_name=company_name,
                    company_prefix=company_prefix or det_pref,
                    materiale=mat_code,
                    detected_prefix=det_pref,
                    materiale_without_prefix=mat_no_pref,
                    descr_materiale=desc,
                    gruppo_merci=_as_str(_cell(row, col_gm)),
                    um_base=rec.um_ordine,
                    gruppo_acquisti=rec.gruppo_acquisti,
                    prezzo=rec.prezzo_netto_ordine if rec.prezzo_netto_ordine else rec.prezzo_netto,
                    divisa=rec.divisa,
                    has_anagrafica=False,
                )

            materials_by_code[mat_code].info_records.append(rec)

    if orphan_count > 0:
        warnings.append(
            f"{orphan_count} articol{'o' if orphan_count == 1 else 'i'} presenti solo nei Record Info Acquisti "
            f"(non presenti in Anagrafica Materiali): descrizione recuperata da 'Materiale/gruppo merci'."
        )

    # Auto-determine company prefix if not explicitly provided
    resolved_prefix = company_prefix.strip()
    if not resolved_prefix and prefix_counter:
        resolved_prefix = prefix_counter.most_common(1)[0][0]

    # Enrich every material with technical attributes & resolved company prefix
    materials: list[MaterialRecord] = []
    for mat in materials_by_code.values():
        if not mat.company_prefix:
            mat.company_prefix = resolved_prefix
        mat.attributes = domain_engine.extract_attributes(
            description=mat.descr_materiale,
            gruppo_merci=mat.gruppo_merci,
            um_base=mat.um_base,
        )
        materials.append(mat)

    summary = CompanyDatasetSummary(
        id=company_id,
        name=company_name,
        prefix=resolved_prefix,
        priority=priority,
        anagrafica_filename=anagrafica_filename,
        info_filename=info_filename,
        materials_count=len(materials),
        info_records_count=info_count,
        orphan_info_count=orphan_count,
        detected_prefixes=dict(prefix_counter),
        warnings=warnings,
    )
    return summary, materials
