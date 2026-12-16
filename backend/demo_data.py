from __future__ import annotations

import io
from typing import Any

import openpyxl

ANAGRAFICA_HEADERS = [
    "Materiale", "Divisione", "Tipo di valutazione", "Descr. materiale",
    "Ultima modifica", "Tipo di materiale", "Gruppo merci", "Unità misura base",
    "Gruppo acquisti", "Codice ABC", "Car. MRP", "Classe di valor.",
    "Controllo prezzo", "Prezzo", "Divisa", "Unità di prezzo", "Autore",
]

INFO_HEADERS = [
    "Record info acquisti", "Fornitore/divisione fornitrice", "Fornitore",
    "Materiale", "Tipo record info", "Record info completo", "Org. acquisti",
    "Testo cat. posizione", "Divisione", "Gruppo acquisti",
    "Tempo consegna pian.", "Qtà min. di riordino", "UM ordine d'acquisto",
    "UM ordine d'acquisto variabile", "Dati org. acquisti", "Origine prezzo",
    "Prezzo netto", "Divisa", "Unità di prezzo", "UM prz. ord. acq.",
    "Calcolo del prezzo", "Origine prezzo2", "Prezzo netto ordine",
    "Divisa3", "Unità di prezzo4", "UM prz. ord. acq.5", "Cat. doc. acquisti",
    "Documento d'acquisto", "Posizione", "Data del documento",
    "Richiesta di offerta", "Posizione6", "INT4", "Gruppo merci",
    "Tempo ripprovv. per materia prima", "Incoterms", "Controllo conferma",
    "Materiale/gruppo merci", "Codice mat. fornitore",
]


def _make_xlsx(headers: list[str], rows: list[list[Any]]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Foglio1"
    ws.append(headers)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _anag_row(mat: str, div: str, desc: str, gm: str, prezzo: float, autore: str = "FMODENA") -> list[Any]:
    return [mat, div, "", desc, 45973, "ZROH", gm, "PZ", "I78", "", "PD", "3000", "V", prezzo, "EUR", 1, autore]


def _info_row(
    rec_id: str,
    forn_code: str,
    forn_name: str,
    mat: str,
    desc: str,
    cod_forn: str,
    prezzo: float,
) -> list[Any]:
    return [
        rec_id, f"{forn_code.zfill(10)} {forn_name}", forn_code, mat,
        "0", "No", "IT16", "Standard", "", "I78", 5, 0, "PZ", "", "No",
        "Condizione", 0, "EUR", 1, "PZ", "Ness. prezzo trovato", "Ordine acq.",
        prezzo, "EUR", 1, "PZ", "F", "4500126154", 10, 45877, "", 0, 1, "", 0,
        "", "0001", f"{mat} {desc}", cod_forn,
    ]


def generate_demo_company_pairs() -> list[dict[str, Any]]:
    """
    Genera 4 coppie realistiche di file SAP (Anagrafica + Record Info Acquisti)
    per aziende con prefissi A., 11, I, W — basate sulla struttura di Cartel1.xlsx e Cartel_2.xlsx
    e incentrate su raccorderia Clamp, DIN 11851, GAS, guarnizioni, valvole e serbatoi.
    """
    # --- AZIENDA 1: A. (Priorità 1 - Master principale) ---
    a_anag = [
        _anag_row("A.100055000002", "IT01", "SERBATOIO VASO ESPANSIONE 8 LT", "L002", 19.38, "RRAIMONDI"),
        _anag_row("A.100055000010", "IT01", "RACCORDO PORTAGOMMA CLAMP DN50 AISI 316L", "R010", 14.50),
        _anag_row("A.100055000020", "IT01", "GUARNIZIONE CLAMP DN50 EPDM", "R015", 1.85),
        _anag_row("A.100055000021", "IT01", "GUARNIZIONE CLAMP DN50 PTFE", "R015", 4.20),
        _anag_row("A.100055000030", "IT01", "CURVA 90 GRADI CLAMP DN25 AISI 316L", "R010", 12.90),
        _anag_row("A.100055000031", "IT01", "CURVA 90 GRADI CLAMP DN25 AISI 304", "R010", 8.40),
        _anag_row("A.100055000040", "IT01", "VALVOLA A FARFALLA CLAMP DN40 AISI 316L EPDM", "V005", 58.00),
        _anag_row("A.100055000050", "IT01", "RIDUZIONE CONCENTRICA CLAMP DN50-DN25 AISI 316L", "R010", 18.20),
    ]
    a_info = [
        _info_row("5300100001", "1061343", "VA.PO.RU.SA. Spa", "A.100055000002", "SERBATOIO VASO ESPANSIONE 8 LT", "550000037", 19.38),
        _info_row("5300100002", "1020450", "INOXPA ITALIA S.R.L.", "A.100055000010", "RACCORDO PORTAGOMMA CLAMP DN50 AISI 316L", "IXP-TC50-PG", 14.50),
        _info_row("5300100003", "1020450", "INOXPA ITALIA S.R.L.", "A.100055000020", "GUARNIZIONE CLAMP DN50 EPDM", "IXP-GUA-50E", 1.85),
        _info_row("5300100004", "1020450", "INOXPA ITALIA S.R.L.", "A.100055000021", "GUARNIZIONE CLAMP DN50 PTFE", "IXP-GUA-50T", 4.20),
        _info_row("5300100005", "1033900", "CSF INOX S.P.A.", "A.100055000040", "VALVOLA A FARFALLA CLAMP DN40 AISI 316L EPDM", "CSF-VF-40TC", 58.00),
    ]

    # --- AZIENDA 2: 11 (Priorità 2) ---
    b_anag = [
        _anag_row("11100055000088", "IT11", 'PORTAG. TRI-CLAMP 2" 1.4404', "R010", 15.10),
        _anag_row("11100055000090", "IT11", "RACCORDO COMPLETO DIN 11851 DN40 AISI 316L", "R020", 22.40),
        _anag_row("11100055000092", "IT11", 'GUARN. TC 2" EPDM', "R015", 1.90),
        _anag_row("11100055000095", "IT11", 'VALV. FARF. TRI-CLAMP 1"1/2 316L EPDM', "V005", 59.50),
        _anag_row("11100055000099", "IT11", 'NIPPLO ESAGONALE 1/2" GAS M/M AISI 316', "R030", 3.40),
        _anag_row("11100055000105", "IT11", 'RID. CONC. TC 2"-1" 316L', "R010", 19.00),
    ]
    b_info = [
        _info_row("5300200001", "1020450", "INOXPA ITALIA S.R.L.", "11100055000088", 'PORTAG. TRI-CLAMP 2" 1.4404', "IXP-TC50-PG", 15.10),
        _info_row("5300200002", "1044810", "BARDIANI VALVOLE S.P.A.", "11100055000090", "RACCORDO COMPLETO DIN 11851 DN40 AISI 316L", "BRD-DIN40-316", 22.40),
        _info_row("5300200003", "1055120", "INTERPUMP FITTINGS S.R.L.", "11100055000099", 'NIPPLO ESAGONALE 1/2" GAS M/M AISI 316', "IPF-NIP-G12-316", 3.40),
    ]

    # --- AZIENDA 3: I (Priorità 3 — include i dati reali di esempio Cartel1/Cartel_2!) ---
    i_anag = [
        _anag_row("I1000550000002", "IT73", "SERBATOIO VASO ESPANSIONE 8 LT", "L002", 19.38, "RRAIMONDI"),
        _anag_row("I1000550000003", "IT73", "SERBATOIO VASO ESPANSIONE 5 LT", "L002", 24.66, "RRAIMONDI"),
        _anag_row("I1000550000310", "IT73", 'RACC. TC 2" INOX 316L PORTAGOMMA', "R010", 14.95),
        _anag_row("I1000550000320", "IT73", "RACC. DIN11851 DN40 1.4404 COMPLETO", "R020", 23.10),
        _anag_row("I1000550000330", "IT73", 'MANICOTTO F/F 3/4" GAS AISI 316', "R030", 4.15),
        _anag_row("I1000550000340", "IT73", 'GOMITO 90° TC 1" 316L', "R010", 13.10),
        _anag_row("I1000550000350", "IT73", "GUARNIZIONE CLAMP DN50 TEFLON", "R015", 4.35),
    ]
    i_info = [
        # Record orfano intenzionale come nel file reale Cartel_2.xlsx! Stesso codice mat fornitore 550000037 ma FORNITORE DIVERSO (Grundfos) -> NON è clone!
        _info_row("5300408111", "1012938", "GRUNDFOS POMPE ITALIA S.R.L.", "I1000550000001", "TANK GRUNDFOS 230 LT", "550000037", 0.0),
        _info_row("5300395157", "1061343", "VA.PO.RU.SA. Spa", "I1000550000002", "SERBATOIO VASO ESPANSIONE 8 LT", "550000037", 19.38),
        _info_row("5300408110", "1061343", "VA.PO.RU.SA. Spa", "I1000550000003", "SERBATOIO VASO ESPANSIONE 5 LT", "", 24.67),
        _info_row("5300408120", "1044810", "BARDIANI VALVOLE S.P.A.", "I1000550000320", "RACC. DIN11851 DN40 1.4404 COMPLETO", "BRD-DIN40-316", 23.10),
        _info_row("5300408125", "1055120", "INTERPUMP FITTINGS S.R.L.", "I1000550000330", 'MANICOTTO F/F 3/4" GAS AISI 316', "", 4.15),
    ]

    # --- AZIENDA 4: W (Priorità 4) ---
    w_anag = [
        _anag_row("W1000550000901", "IT90", 'PORTAGOMMA CLAMP 2" AISI316L', "R010", 15.60),
        _anag_row("W1000550000902", "IT90", "MANIC. FEMM./FEMM. G3/4 BSP 316", "R030", 4.30),
        _anag_row("W1000550000903", "IT90", "NIP. ESAG. G1/2 BSPP M/M 316", "R030", 3.55),
        _anag_row("W1000550000904", "IT90", "SERB. VASO ESP. 8 LITRI", "L002", 20.10),
        _anag_row("W1000550000905", "IT90", "RACCORDO DIN 11851 DN40 AISI 316L", "R020", 24.00),
        _anag_row("W1000550000906", "IT90", "CURVA 45 GRADI CLAMP DN25 AISI 316L", "R010", 11.80),  # 45° != 90° -> NON clone!
    ]
    w_info = [
        _info_row("5300900001", "1055120", "INTERPUMP FITTINGS S.R.L.", "W1000550000903", "NIP. ESAG. G1/2 BSPP M/M 316", "IPF-NIP-G12-316", 3.55),
        _info_row("5300900002", "1033900", "CSF INOX S.P.A.", "W1000550000905", "RACCORDO DIN 11851 DN40 AISI 316L", "", 24.00),
    ]

    return [
        {
            "name": "Azienda A. (Capogruppo)",
            "prefix": "A.",
            "priority": 1,
            "anag_name": "Azienda_A_Anagrafica.xlsx",
            "anag_bytes": _make_xlsx(ANAGRAFICA_HEADERS, a_anag),
            "info_name": "Azienda_A_RecordInfo.xlsx",
            "info_bytes": _make_xlsx(INFO_HEADERS, a_info),
        },
        {
            "name": "Azienda 11",
            "prefix": "11",
            "priority": 2,
            "anag_name": "Azienda_11_Anagrafica.xlsx",
            "anag_bytes": _make_xlsx(ANAGRAFICA_HEADERS, b_anag),
            "info_name": "Azienda_11_RecordInfo.xlsx",
            "info_bytes": _make_xlsx(INFO_HEADERS, b_info),
        },
        {
            "name": "Azienda I (Stabilimento IT73)",
            "prefix": "I",
            "priority": 3,
            "anag_name": "Azienda_I_Anagrafica.xlsx",
            "anag_bytes": _make_xlsx(ANAGRAFICA_HEADERS, i_anag),
            "info_name": "Azienda_I_RecordInfo.xlsx",
            "info_bytes": _make_xlsx(INFO_HEADERS, i_info),
        },
        {
            "name": "Azienda W",
            "prefix": "W",
            "priority": 4,
            "anag_name": "Azienda_W_Anagrafica.xlsx",
            "anag_bytes": _make_xlsx(ANAGRAFICA_HEADERS, w_anag),
            "info_name": "Azienda_W_RecordInfo.xlsx",
            "info_bytes": _make_xlsx(INFO_HEADERS, w_info),
        },
    ]
