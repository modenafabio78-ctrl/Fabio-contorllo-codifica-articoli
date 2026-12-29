from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from rapidfuzz import fuzz

from backend.models import ExtractedAttributes, MaterialRecord

DEFAULT_DICTIONARY_PATH = Path(__file__).resolve().parent.parent / "config" / "domain_dictionary.json"

# Standard DN -> canonical pipe inch equivalents (bidirectional lookup built at runtime)
CLAMP_FERRULE_MM_TO_DN = {
    25.0: [10, 15],
    34.0: [10, 15, 20],
    50.5: [25, 32, 40],
    64.0: [50],
    77.5: [65],
    91.0: [80],
    119.0: [100],
    130.0: [100],
    145.0: [125],
    155.0: [125],
    167.0: [150],
    183.0: [150],
}

COMPONENT_PATTERNS: list[tuple[str, str]] = [
    ("guarnizione", r"\b(guarnizione|guarnizioni|oring|o-ring|anello\s+tenuta|gasket|paraolio|tenuta)\b"),
    ("valvola_farfalla", r"\b(valvola.*farfalla|farfalla.*valvola)\b"),
    ("valvola_sfera", r"\b(valvola.*sfera|sfera.*valvola)\b"),
    ("valvola_ritegno", r"\b(valvola.*ritegno|ritegno|valvola.*non\s+ritorno|check)\b"),
    ("valvola_sicurezza", r"\b(valvola.*sicurezza|sicurezza)\b"),
    ("valvola_membrana", r"\b(valvola.*membrana|membrana)\b"),
    ("valvola", r"\b(valvola|rubinetto|elettrovalvola|saracinesca)\b"),
    ("serbatoio", r"\b(serbatoio|vaso\s+espansione|vaso|polmone|autoclave|tank|bollitore)\b"),
    ("pompa", r"\b(pompa|elettropompa|girante)\b"),
    ("portagomma", r"\b(portagomma|portagom)\b"),
    ("morsetto", r"\b(morsetto|collare|fascetta)\b"),
    ("girella", r"\b(girella|ghiera|dado)\b"),
    ("tappo", r"\b(tappo|calotta|cieco|cieca)\b"),
    ("riduzione", r"\b(riduzione|ridotto|ridotta|bussola\s+riduzione)\b"),
    ("curva", r"\b(curva|gomito)\b"),
    ("tee", r"\b(tee|raccordo\s+a\s+t|derivazione\s+t|\bt\b)\b"),
    ("croce", r"\b(croce)\b"),
    ("manicotto", r"\b(manicotto)\b"),
    ("nipplo", r"\b(nipplo|barilotto)\b"),
    ("tronchetto", r"\b(tronchetto|ferrule|codolo|portacodolo|attacco)\b"),
    ("flangia", r"\b(flangia|controflangia)\b"),
    ("filtro", r"\b(filtro|cestello\s+filtro)\b"),
    ("spia", r"\b(spia|visore)\b"),
    ("tubo", r"\b(tubo|tubazione|flessibile)\b"),
    ("manometro", r"\b(manometro|termometro|sonda|sensore|pressostato)\b"),
    ("raccordo", r"\b(raccordo|giunto|unione)\b"),
]

STOPWORDS = {
    "di", "da", "a", "per", "con", "in", "su", "al", "del", "della", "dei",
    "delle", "e", "ed", "o", "il", "lo", "la", "i", "gli", "le", "un", "una",
    "tipo", "mod", "modello", "serie", "art", "articolo", "cod", "codice",
}


class DomainEngine:
    """Motore deterministico e tecnico per normalizzazione e confronto articoli industriali."""

    def __init__(self, dictionary_path: Path | None = None, override_path: Path | None = None) -> None:
        self.dictionary_path = dictionary_path or DEFAULT_DICTIONARY_PATH
        self.override_path = override_path
        self.dictionary: dict[str, Any] = {}
        self.abbreviations: dict[str, str] = {}
        self.inch_to_dn: dict[str, int] = {}
        self.categories: list[dict[str, Any]] = []
        self.load_dictionary()

    def load_dictionary(self) -> dict[str, Any]:
        source = (
            self.override_path
            if (self.override_path is not None and self.override_path.exists())
            else self.dictionary_path
        )
        with open(source, "r", encoding="utf-8") as f:
            self.dictionary = json.load(f)
        self.abbreviations = {
            k.strip().lower(): v.strip().lower()
            for k, v in self.dictionary.get("abbreviations", {}).items()
            if k.strip()
        }
        self.inch_to_dn = {
            k.strip(): int(v)
            for k, v in self.dictionary.get("inch_to_dn", {}).items()
        }
        self.categories = self.dictionary.get("categories", [])
        return self.dictionary

    def save_dictionary(self, new_dict: dict[str, Any]) -> dict[str, Any]:
        target = self.override_path if self.override_path is not None else self.dictionary_path
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "w", encoding="utf-8") as f:
            json.dump(new_dict, f, ensure_ascii=False, indent=2)
        return self.load_dictionary()

    def get_categories_list(self) -> list[dict[str, str]]:
        return [{"id": c["id"], "label": c["label"]} for c in self.categories]

    def extract_attributes(self, description: str, gruppo_merci: str = "", um_base: str = "") -> ExtractedAttributes:
        raw = (description or "").strip()
        lower = raw.lower()
        # Normalize curly quotes / double primes to straight inch quote
        lower = lower.replace("”", '"').replace("“", '"').replace("''", '"').replace("″", '"')

        # 1. Expand abbreviations token by token (preserving dimensions/punctuation needed for parsing)
        normalized = self._normalize_text(lower)

        # 2. Extract standards (CLAMP, DIN, GAS, SMS, SALDARE)
        standards = self._extract_standards(lower, normalized)

        # 3. Extract component type
        component_type = self._extract_component_type(normalized)

        # 4. Extract dimensions: DN (explicit + inches), mm, volumes (liters), angles, pressures
        dn_sizes = self._extract_dn_sizes(lower, normalized)
        mm_sizes = self._extract_mm_sizes(lower)
        volumes_l = self._extract_volumes_l(lower)
        angles_deg = self._extract_angles(lower)
        pressures_bar = self._extract_pressures(lower)

        # 5. Extract alloy / material, elastomer, thread gender, residual technical numbers
        alloy = self._extract_alloy(lower, normalized)
        elastomer = self._extract_elastomer(lower, normalized)
        gender = self._extract_gender(lower, normalized)
        residual_numbers = self._extract_residual_numbers(lower)

        # 6. Classify technical category
        category_id, category_label = self._classify_category(
            normalized=normalized,
            standards=standards,
            component_type=component_type,
            gruppo_merci=gruppo_merci,
        )

        # 7. Build canonical token representation (including canonical DN & units)
        canonical_tokens = self._build_canonical_tokens(
            normalized=normalized,
            standards=standards,
            dn_sizes=dn_sizes,
            volumes_l=volumes_l,
            alloy=alloy,
            elastomer=elastomer,
            gender=gender,
            angles_deg=angles_deg,
        )

        return ExtractedAttributes(
            category_id=category_id,
            category_label=category_label,
            standards=standards,
            component_type=component_type,
            dn_sizes=dn_sizes,
            mm_sizes=mm_sizes,
            volumes_l=volumes_l,
            angles_deg=angles_deg,
            pressures_bar=pressures_bar,
            alloy=alloy,
            elastomer=elastomer,
            gender=gender,
            residual_numbers=residual_numbers,
            normalized_text=" ".join(canonical_tokens),
            tokens=canonical_tokens,
        )

    def _normalize_text(self, text: str) -> str:
        # Handle common multi-word or hyphenated forms before splitting
        s = text
        s = re.sub(r"\btri[\s\-]*clamp\b", " clamp ", s)
        s = re.sub(r"\bo[\s\-\.]*ring\b", " oring ", s)
        s = re.sub(r"\bvaso\s+d['’]?\s*espansione\b", " vaso espansione ", s)
        s = re.sub(r"\bporta[\s\-]*gomma\b", " portagomma ", s)
        s = re.sub(r"\ba\s+saldare\b", " saldare ", s)
        s = re.sub(r"\ba\s+sfera\b", " sfera ", s)
        s = re.sub(r"\ba\s+farfalla\b", " farfalla ", s)
        s = re.sub(r"\bnon\s+ritorno\b", " ritegno ", s)
        s = re.sub(r"\baisi[\s\-]*316\s*l\b", " aisi316l ", s)
        s = re.sub(r"\baisi[\s\-]*316\b", " aisi316 ", s)
        s = re.sub(r"\baisi[\s\-]*304\s*l?\b", " aisi304 ", s)
        s = re.sub(r"\b1\.4404\b", " aisi316l ", s)
        s = re.sub(r"\b1\.4401\b", " aisi316 ", s)
        s = re.sub(r"\b1\.4301\b", " aisi304 ", s)
        s = re.sub(r"\b1\.4307\b", " aisi304 ", s)
        # Keep dots attached to words for abbreviation lookup (e.g. "racc.", "esp.")
        # Separate commas, semicolons, parentheses, brackets
        s = re.sub(r"[,;()\[\]]+", " ", s)
        raw_tokens = s.split()
        expanded: list[str] = []
        for tok in raw_tokens:
            clean_tok = tok.strip("-_")
            if not clean_tok:
                continue
            if clean_tok in self.abbreviations:
                expanded.append(self.abbreviations[clean_tok])
            elif clean_tok.rstrip(".") in self.abbreviations:
                expanded.append(self.abbreviations[clean_tok.rstrip(".")])
            else:
                # Handle slash-separated pairs like "racc./clamp" or "m/f"
                if "/" in clean_tok and not re.match(r"^\d+/\d+\"?$", clean_tok) and clean_tok not in ("m/f", "f/m", "m/m", "f/f"):
                    parts = [p for p in clean_tok.split("/") if p]
                    for p in parts:
                        expanded.append(self.abbreviations.get(p, self.abbreviations.get(p.rstrip("."), p)))
                else:
                    expanded.append(clean_tok)
        return " ".join(expanded)

    def _extract_standards(self, raw_lower: str, normalized: str) -> list[str]:
        standards: list[str] = []
        # DIN 32676 is Clamp standard, NOT DIN 11851!
        is_din_32676 = bool(re.search(r"\bdin\s*32676\b", raw_lower))

        if (
            is_din_32676
            or re.search(r"\b(clamp|triclamp|tri-clamp|ferrule|iso\s*2852|bs\s*4825|asme\s*bpe)\b", normalized)
            or re.search(r"\b(t\.?c\.?|t/c)\b", raw_lower)
        ):
            standards.append("CLAMP")

        # Remove DIN 32676 before checking DIN 11851/11850/etc.
        check_din = re.sub(r"\bdin\s*32676\b", " ", raw_lower)
        if re.search(r"\bdin\s*(11851|11850|11852|11853|11864)\b", check_din) or re.search(r"\bdin\b", check_din):
            # Exclude unrelated DIN fastener standards like DIN 933 / DIN 912 / DIN 125
            if not re.search(r"\bdin\s*(93[1-9]|912|125|127|985|7991)\b", check_din):
                standards.append("DIN")

        if (
            re.search(r"\b(gas|bsp|bspp|bspt|npt|iso\s*228|uni\s*338|en\s*10226)\b", raw_lower)
            or re.search(r"\bg\s*(1/8|1/4|3/8|1/2|3/4|1\s*1/4|1\.1/4|1\s*1/2|1\.1/2|2\s*1/2|2\.1/2|[1-4])\b", raw_lower)
            or re.search(r"\b(filettato|filettatura|fil\.)\b", normalized)
        ):
            standards.append("GAS")

        if re.search(r"\b(sms|sms\s*1145)\b", raw_lower):
            standards.append("SMS")

        if re.search(r"\b(saldare|butt\s*weld|bw)\b", normalized):
            standards.append("SALDARE")

        return standards

    def _extract_component_type(self, normalized: str) -> str:
        for comp_name, pattern in COMPONENT_PATTERNS:
            if re.search(pattern, normalized):
                return comp_name
        return ""

    def _extract_dn_sizes(self, raw_lower: str, normalized: str) -> list[int]:
        found: list[int] = []

        # 1. Explicit DN notation: DN50, DN 50, DN50/25, DN50-DN25, DN50x25
        for m in re.finditer(r"\bdn\s*(\d{1,3})(?:\s*[/\-x×]\s*(?:dn\s*)?(\d{1,3}))?\b", raw_lower):
            d1 = int(m.group(1))
            if 4 <= d1 <= 600:
                found.append(d1)
            if m.group(2):
                d2 = int(m.group(2))
                if 4 <= d2 <= 600:
                    found.append(d2)

        # 2. Compound inches: 1"1/2, 1"1/4, 2"1/2, 1.1/2", 1 1/2", 1-1/2", G1"1/2, G 1 1/2
        text_for_inches = raw_lower
        compound_patterns = [
            (r'(?:g\s*)?1\s*["\.\-\s]\s*1/4\s*"?', 32),
            (r'(?:g\s*)?1\s*["\.\-\s]\s*1/2\s*"?', 40),
            (r'(?:g\s*)?2\s*["\.\-\s]\s*1/2\s*"?', 65),
        ]
        for pat, dn_val in compound_patterns:
            for _ in re.finditer(pat, text_for_inches):
                found.append(dn_val)
            text_for_inches = re.sub(pat, " ", text_for_inches)

        # 3. Fractional pipe inches: 1/8, 1/4, 3/8, 1/2, 3/4, 5/4, 6/4 (with optional G prefix or " suffix)
        frac_map = {
            "1/8": 6, "1/4": 8, "3/8": 10, "1/2": 15,
            "3/4": 20, "5/4": 32, "6/4": 40,
        }
        for m in re.finditer(r'(?:\bg\s*)?(1/8|1/4|3/8|1/2|3/4|5/4|6/4)\s*"?', text_for_inches):
            dn_val = frac_map[m.group(1)]
            found.append(dn_val)
        text_for_inches = re.sub(r'(?:\bg\s*)?(1/8|1/4|3/8|1/2|3/4|5/4|6/4)\s*"?', " ", text_for_inches)

        # 4. Whole inches with explicit quote or G prefix: 1", 2", 3", 4", G1, G2, 2"x1"
        for m in re.finditer(r'(?:\bg\s*([1-8])\b|(?<![\d,\.])([1-8])\s*(?:"|poll(?:ici)?))', text_for_inches):
            inch_str = m.group(1) or m.group(2)
            if inch_str and inch_str in self.inch_to_dn:
                found.append(self.inch_to_dn[inch_str])

        # Deduplicate preserving order (for reductions like [50, 25], keep both distinct sizes!)
        deduped: list[int] = []
        for dn in found:
            if dn not in deduped:
                deduped.append(dn)
        return sorted(deduped, reverse=True)

    def _extract_mm_sizes(self, raw_lower: str) -> list[float]:
        found: list[float] = []
        # Match Ø50,5 / D50.5 / D.64 / 50,5mm / 50.5 mm / 28x1,5
        patterns = [
            r"(?:ø|Ø|diam\.?|d\.)\s*(\d+(?:[.,]\d+)?)",
            r"(?<![a-z0-9])(\d+(?:[.,]\d+)?)\s*mm\b",
            r"\b(\d{2,3}(?:[.,]\d)?)\s*[x×]\s*(\d+(?:[.,]\d)?)\b",
        ]
        for pat in patterns:
            for m in re.finditer(pat, raw_lower):
                for g in m.groups():
                    if g:
                        val = float(g.replace(",", "."))
                        if 0.5 <= val <= 2000 and val not in found:
                            found.append(val)
        return sorted(found)

    def _extract_volumes_l(self, raw_lower: str) -> list[float]:
        found: list[float] = []
        for m in re.finditer(r"(?<![a-z0-9])(\d+(?:[.,]\d+)?)\s*(lt\.?|litri|litro|l)\b", raw_lower):
            val = float(m.group(1).replace(",", "."))
            if val not in found:
                found.append(val)
        for m in re.finditer(r"(?<![a-z0-9])(\d+(?:[.,]\d+)?)\s*ml\b", raw_lower):
            val = round(float(m.group(1).replace(",", ".")) / 1000.0, 4)
            if val not in found:
                found.append(val)
        return sorted(found)

    def _extract_angles(self, raw_lower: str) -> list[int]:
        found: list[int] = []
        for m in re.finditer(r"\b(45|90|180)\s*(?:°|gr\.?|gradi|deg)\b", raw_lower):
            val = int(m.group(1))
            if val not in found:
                found.append(val)
        # Also catch "curva 90" or "gomito 45"
        for m in re.finditer(r"\b(?:curva|gomito|elbow)\b[^0-9]{0,15}\b(45|90|180)\b", raw_lower):
            val = int(m.group(1))
            if val not in found:
                found.append(val)
        return sorted(found)

    def _extract_pressures(self, raw_lower: str) -> list[float]:
        found: list[float] = []
        for m in re.finditer(r"\bpn\s*(\d+(?:[.,]\d+)?)\b", raw_lower):
            val = float(m.group(1).replace(",", "."))
            if val not in found:
                found.append(val)
        for m in re.finditer(r"(?<![a-z0-9])(\d+(?:[.,]\d+)?)\s*bar\b", raw_lower):
            val = float(m.group(1).replace(",", "."))
            if val not in found:
                found.append(val)
        return sorted(found)

    def _extract_alloy(self, raw_lower: str, normalized: str) -> str:
        if re.search(r"\b(aisi316l|316l|1\.4404|a4)\b", normalized) or re.search(r"\b316\s*l\b", raw_lower):
            return "AISI316L"
        if re.search(r"\b(aisi316|316|1\.4401)\b", normalized):
            return "AISI316"
        if re.search(r"\b(aisi304|304|304l|1\.4301|1\.4307|a2)\b", normalized):
            return "AISI304"
        if re.search(r"\b(ottone|brass|cw617n)\b", normalized):
            return "OTTONE"
        if re.search(r"\b(zincato|fe\s*zn)\b", normalized):
            return "ACCIAIO_ZINCATO"
        if re.search(r"\bpvdf\b", normalized):
            return "PVDF"
        if re.search(r"\bpvc\b", normalized):
            return "PVC"
        if re.search(r"\b(pp|polipropilene)\b", normalized):
            return "PP"
        if re.search(r"\bghisa\b", normalized):
            return "GHISA"
        if re.search(r"\balluminio\b", normalized):
            return "ALLUMINIO"
        if re.search(r"\binox\b", normalized):
            return "INOX_GENERICO"
        return ""

    def _extract_elastomer(self, raw_lower: str, normalized: str) -> str:
        if re.search(r"\bepdm\b", normalized):
            return "EPDM"
        if re.search(r"\b(ptfe|teflon)\b", normalized):
            return "PTFE"
        if re.search(r"\b(silicone|vmq|mvq)\b", normalized):
            return "SILICONE"
        if re.search(r"\b(fpm|fkm|viton)\b", normalized):
            return "FPM"
        if re.search(r"\b(nbr|buna)\b", normalized):
            return "NBR"
        return ""

    def _extract_gender(self, raw_lower: str, normalized: str) -> str:
        if re.search(r"\b(m/f|f/m|mf|fm)\b", raw_lower) or (
            "maschio" in normalized and "femmina" in normalized
        ):
            return "M/F"
        if (
            (re.search(r"\b(m/m|mm)\b", raw_lower) and not re.search(r"\d\s*mm\b", raw_lower))
            or len(re.findall(r"\bmaschio\b", normalized)) >= 2
        ):
            return "M/M"
        if re.search(r"\b(f/f|ff)\b", raw_lower) or len(re.findall(r"\bfemmina\b", normalized)) >= 2:
            return "F/F"
        if re.search(r"\bmaschio\b", normalized):
            return "M"
        if re.search(r"\bfemmina\b", normalized):
            return "F"
        return ""

    def _classify_category(
        self,
        normalized: str,
        standards: list[str],
        component_type: str,
        gruppo_merci: str = "",
    ) -> tuple[str, str]:
        cat_labels = {c["id"]: c["label"] for c in self.categories}

        # Specific top-level mechanical/equipment categories first
        if component_type == "guarnizione":
            return "guarnizioni", cat_labels.get("guarnizioni", "Guarnizioni & O-Ring")
        if component_type.startswith("valvola"):
            return "valvole", cat_labels.get("valvole", "Valvole")
        if component_type == "serbatoio":
            return "serbatoi_vasi", cat_labels.get("serbatoi_vasi", "Serbatoi & Vasi Espansione")
        if component_type == "pompa":
            return "pompe_motori", cat_labels.get("pompe_motori", "Pompe & Motori")
        if component_type == "manometro":
            return "strumentazione", cat_labels.get("strumentazione", "Strumentazione & Controllo")

        # Primary fitting standards (Clamp, DIN, GAS) — Fabio's core focus!
        if "CLAMP" in standards:
            return "raccorderia_clamp", cat_labels.get("raccorderia_clamp", "Raccorderia CLAMP / Tri-Clamp")
        if "DIN" in standards:
            return "raccorderia_din", cat_labels.get("raccorderia_din", "Raccorderia DIN (11851 / 11850)")
        if "GAS" in standards:
            return "raccorderia_gas", cat_labels.get("raccorderia_gas", "Raccorderia GAS / Filettata (BSP/NPT)")
        if "SMS" in standards or "SALDARE" in standards or component_type in {
            "raccordo", "curva", "tee", "croce", "riduzione", "manicotto", "nipplo",
            "tappo", "girella", "morsetto", "tronchetto", "portagomma",
        }:
            return "raccorderia_sms_saldare", cat_labels.get("raccorderia_sms_saldare", "Raccorderia SMS / ISO / A Saldare")
        if component_type in {"tubo", "flangia"}:
            return "tubi_flange", cat_labels.get("tubi_flange", "Tubi & Flange")

        # Fallback keyword scan from dictionary
        for cat in self.categories:
            for kw in cat.get("keywords", []):
                if kw and re.search(rf"\b{re.escape(kw.lower())}\b", normalized):
                    return cat["id"], cat["label"]

        return "altro", cat_labels.get("altro", "Altro / Generico")

    def _build_canonical_tokens(
        self,
        normalized: str,
        standards: list[str],
        dn_sizes: list[int],
        volumes_l: list[float],
        alloy: str,
        elastomer: str,
        gender: str,
        angles_deg: list[int],
    ) -> list[str]:
        # Remove raw inch/DN/volume fragments to replace with canonical forms
        cleaned = re.sub(r'["°]', " ", normalized)
        cleaned = re.sub(r"[^a-z0-9\./]+", " ", cleaned)
        raw_tokens = [t.strip(".") for t in cleaned.split() if t.strip(".")]

        tokens: list[str] = []
        for t in raw_tokens:
            if t in STOPWORDS:
                continue
            # Skip raw fraction tokens already captured as DN
            if dn_sizes and re.match(r"^(?:g)?(?:1/8|1/4|3/8|1/2|3/4|5/4|6/4|1\.1/4|1\.1/2|2\.1/2)$", t):
                continue
            if dn_sizes and re.match(r"^dn\d{1,3}$", t):
                continue
            tokens.append(t)

        # Append canonical structured tokens so equivalent technical descriptions align tightly
        for std in standards:
            tok = f"std_{std.lower()}"
            if tok not in tokens:
                tokens.append(tok)
        for dn in dn_sizes:
            tok = f"dn{dn}"
            if tok not in tokens:
                tokens.append(tok)
        for vol in volumes_l:
            vol_str = str(int(vol)) if vol.is_integer() else str(vol)
            tok = f"vol_{vol_str}l"
            if tok not in tokens:
                tokens.append(tok)
        if alloy and alloy != "INOX_GENERICO":
            tokens.append(f"mat_{alloy.lower()}")
        if elastomer:
            tokens.append(f"elast_{elastomer.lower()}")
        if gender:
            tokens.append(f"gen_{gender.lower().replace('/', '_')}")
        for ang in angles_deg:
            tokens.append(f"ang_{ang}")

        return tokens

    def _extract_residual_numbers(self, raw_lower: str) -> list[str]:
        """
        Estrae eventuali numeri/codici tecnici residui nella descrizione (es. O-ring 2037 vs 2050,
        M8x30 vs M8x50, 24V vs 230V, serie 10 vs 20) escludendo i valori già normalizzati
        come DN, pollici, volumi, mm, angoli, pressioni, leghe e codici norma DIN/ISO.
        """
        s = raw_lower
        # Strip already-handled structured technical numbers
        strip_patterns = [
            r"\bdin\s*(?:1185[0-9]|11864|32676)\b",
            r"\b(?:iso\s*(?:2852|228|2037)|bs\s*4825|sms\s*1145|uni\s*338|en\s*10226)\b",
            r"\b(?:aisi[\s\-]*(?:316l?|304l?)|316l?|304l?|1\.4404|1\.4401|1\.4301|1\.4307|cw617n)\b",
            r"\bdn\s*\d{1,3}(?:\s*[/\-x×]\s*(?:dn\s*)?\d{1,3})?\b",
            r'(?:g\s*)?(?:1|2)\s*["\.\-\s]\s*(?:1/4|1/2)\s*"?',
            r'(?:\bg\s*)?(?:1/8|1/4|3/8|1/2|3/4|5/4|6/4)\s*"?',
            r'(?:\bg\s*[1-8]\b|(?<![\d,\.])[1-8]\s*(?:"|poll(?:ici)?))',
            r"(?:ø|Ø|diam\.?|d\.)\s*\d+(?:[.,]\d+)?",
            r"(?<![a-z0-9])\d+(?:[.,]\d+)?\s*(?:mm|lt\.?|litri|litro|l|ml|bar)\b",
            r"\b\d{2,3}(?:[.,]\d)?\s*[x×]\s*\d+(?:[.,]\d)?\b",
            r"\b(?:45|90|180)\s*(?:°|gr\.?|gradi|deg)\b",
            r"\b(?:curva|gomito|elbow)\b[^0-9]{0,15}\b(?:45|90|180)\b",
            r"\bpn\s*\d+(?:[.,]\d+)?\b",
        ]
        for pat in strip_patterns:
            s = re.sub(pat, " ", s)

        found: list[str] = []
        # Capture metric thread sizes (m8, m10x30), voltage/wattage (24v, 230v), or standalone technical numbers (>=2 digits or with decimal/range)
        for m in re.finditer(r"\b(m\d{1,2}(?:x\d{1,3})?|\d{2,6}(?:[.,]\d+)?(?:v|w|hz|a)?)\b", s):
            tok = m.group(1).replace(",", ".")
            if tok not in found:
                found.append(tok)
        return sorted(found)

    def compare_materials(
        self,
        a: MaterialRecord,
        b: MaterialRecord,
        supplier_code_mismatch_mode: str = "block_same_supplier",
    ) -> tuple[float, list[str], list[str]]:
        """
        Confronta due articoli a livello tecnico/semantico.
        Restituisce (score 0..100, reasons, conflicts).
        """
        attr_a = a.attributes
        attr_b = b.attributes
        reasons: list[str] = []
        conflicts: list[str] = []
        hard_conflict_count = 0

        text_a = attr_a.normalized_text
        text_b = attr_b.normalized_text
        if not text_a or not text_b:
            return 0.0, [], ["Descrizione mancante"]

        # Base lexical similarity on canonicalized descriptions
        tsort = fuzz.token_sort_ratio(text_a, text_b)
        tset = fuzz.token_set_ratio(text_a, text_b)
        base_score = 0.62 * tsort + 0.38 * tset

        # Token Jaccard bonus/check
        set_a = set(attr_a.tokens)
        set_b = set(attr_b.tokens)
        jaccard = (len(set_a & set_b) / len(set_a | set_b)) * 100.0 if (set_a | set_b) else 0.0
        score = 0.75 * base_score + 0.25 * jaccard

        # --- HARD TECHNICAL CONSISTENCY CHECKS ---
        # 1. Connection standards (CLAMP vs DIN vs GAS vs SMS)
        core_stds = {"CLAMP", "DIN", "GAS", "SMS"}
        std_a = set(attr_a.standards) & core_stds
        std_b = set(attr_b.standards) & core_stds
        if std_a and std_b:
            if std_a == std_b:
                score += 8.0
                reasons.append(f"Stesso standard ({', '.join(sorted(std_a))})")
            else:
                score -= 45.0
                hard_conflict_count += 1
                conflicts.append(
                    f"Standard incompatibili ({', '.join(sorted(std_a))} vs {', '.join(sorted(std_b))})"
                )

        # 2. Component type
        if attr_a.component_type and attr_b.component_type:
            if attr_a.component_type == attr_b.component_type:
                score += 7.0
                reasons.append(f"Stesso tipo componente ({attr_a.component_type})")
            else:
                compatible_pairs = {
                    frozenset({"raccordo", "portagomma"}),
                    frozenset({"raccordo", "tronchetto"}),
                    frozenset({"raccordo", "girella"}),
                    frozenset({"raccordo", "riduzione"}),
                    frozenset({"raccordo", "manicotto"}),
                    frozenset({"raccordo", "nipplo"}),
                    frozenset({"tappo", "raccordo"}),
                    frozenset({"valvola", "valvola_sfera"}),
                    frozenset({"valvola", "valvola_farfalla"}),
                    frozenset({"valvola", "valvola_ritegno"}),
                    frozenset({"valvola", "valvola_sicurezza"}),
                    frozenset({"valvola", "valvola_membrana"}),
                }
                if frozenset({attr_a.component_type, attr_b.component_type}) not in compatible_pairs:
                    score -= 38.0
                    hard_conflict_count += 1
                    conflicts.append(
                        f"Tipo componente diverso ({attr_a.component_type} vs {attr_b.component_type})"
                    )

        # 3. Nominal DN / Inch sizes
        if attr_a.dn_sizes and attr_b.dn_sizes:
            if attr_a.dn_sizes == attr_b.dn_sizes:
                score += 10.0
                dn_txt = "/".join(f"DN{d}" for d in attr_a.dn_sizes)
                reasons.append(f"Stessa misura nominale ({dn_txt})")
            else:
                score -= 42.0
                hard_conflict_count += 1
                a_txt = "/".join(f"DN{d}" for d in attr_a.dn_sizes)
                b_txt = "/".join(f"DN{d}" for d in attr_b.dn_sizes)
                conflicts.append(f"Misura nominale diversa ({a_txt} vs {b_txt})")
        elif (attr_a.dn_sizes and attr_b.mm_sizes) or (attr_b.dn_sizes and attr_a.mm_sizes):
            dn_list = attr_a.dn_sizes or attr_b.dn_sizes
            mm_list = attr_b.mm_sizes or attr_a.mm_sizes
            matched_ferrule = any(
                any(dn in CLAMP_FERRULE_MM_TO_DN.get(mm, []) for dn in dn_list)
                for mm in mm_list
            )
            if matched_ferrule and ("CLAMP" in std_a or "CLAMP" in std_b):
                score += 6.0
                reasons.append("Compatibilità flangia Clamp mm ↔ DN")

        # 4. Volumes (e.g. 8 LT vs 5 LT!)
        if attr_a.volumes_l and attr_b.volumes_l:
            if attr_a.volumes_l == attr_b.volumes_l:
                score += 10.0
                reasons.append(f"Stessa capacità ({attr_a.volumes_l[0]:g} L)")
            else:
                score -= 48.0
                hard_conflict_count += 1
                conflicts.append(
                    f"Capacità/volume diverso ({attr_a.volumes_l[0]:g} L vs {attr_b.volumes_l[0]:g} L)"
                )

        # 5. Millimeter dimensions (when both have explicit mm and no DN already matched)
        if attr_a.mm_sizes and attr_b.mm_sizes:
            if attr_a.mm_sizes == attr_b.mm_sizes:
                score += 6.0
                reasons.append(f"Stesse misure in mm ({attr_a.mm_sizes})")
            elif not (attr_a.dn_sizes and attr_a.dn_sizes == attr_b.dn_sizes):
                score -= 28.0
                hard_conflict_count += 1
                conflicts.append(f"Misure mm diverse ({attr_a.mm_sizes} vs {attr_b.mm_sizes})")

        # 6. Angles (90° vs 45°)
        if attr_a.angles_deg and attr_b.angles_deg:
            if attr_a.angles_deg == attr_b.angles_deg:
                score += 5.0
                reasons.append(f"Stesso angolo ({attr_a.angles_deg[0]}°)")
            else:
                score -= 35.0
                hard_conflict_count += 1
                conflicts.append(f"Angolo diverso ({attr_a.angles_deg[0]}° vs {attr_b.angles_deg[0]}°)")

        # 7. Alloy / material
        if attr_a.alloy and attr_b.alloy:
            if attr_a.alloy == attr_b.alloy:
                score += 6.0
                reasons.append(f"Stesso materiale ({attr_a.alloy})")
            elif {attr_a.alloy, attr_b.alloy} == {"AISI316", "AISI316L"}:
                score -= 6.0
                conflicts.append("Differenza minore lega (AISI316 vs AISI316L — verificare)")
            elif "INOX_GENERICO" in {attr_a.alloy, attr_b.alloy} and (
                attr_a.alloy.startswith("AISI") or attr_b.alloy.startswith("AISI")
            ):
                reasons.append("Entrambi acciaio inox (grado specificato solo su uno)")
            else:
                score -= 35.0
                hard_conflict_count += 1
                conflicts.append(f"Materiale/lega diverso ({attr_a.alloy} vs {attr_b.alloy})")

        # 8. Elastomer (EPDM vs PTFE vs SILICONE vs FPM)
        if attr_a.elastomer and attr_b.elastomer:
            if attr_a.elastomer == attr_b.elastomer:
                score += 7.0
                reasons.append(f"Stesso elastomero ({attr_a.elastomer})")
            else:
                score -= 38.0
                hard_conflict_count += 1
                conflicts.append(f"Elastomero diverso ({attr_a.elastomer} vs {attr_b.elastomer})")

        # 9. Thread gender (M/M vs M/F vs F/F)
        if attr_a.gender and attr_b.gender:
            if attr_a.gender == attr_b.gender:
                score += 5.0
                reasons.append(f"Stesso genere raccordo ({attr_a.gender})")
            else:
                score -= 32.0
                hard_conflict_count += 1
                conflicts.append(f"Genere filetto diverso ({attr_a.gender} vs {attr_b.gender})")

        # 10. Pressures (PN10 vs PN16)
        if attr_a.pressures_bar and attr_b.pressures_bar:
            if attr_a.pressures_bar == attr_b.pressures_bar:
                score += 3.0
            else:
                score -= 22.0
                hard_conflict_count += 1
                conflicts.append(f"Pressione nominale diversa ({attr_a.pressures_bar} vs {attr_b.pressures_bar})")

        # 11. Residual numeric codes/sizes (e.g. ORING 2037 vs 2050, M8x30 vs M8x50, 24V vs 230V)
        if attr_a.residual_numbers and attr_b.residual_numbers:
            if attr_a.residual_numbers == attr_b.residual_numbers:
                score += 4.0
            else:
                score -= 38.0
                hard_conflict_count += 1
                conflicts.append(
                    f"Codici/misure numeriche diverse in descrizione ({', '.join(attr_a.residual_numbers)} vs {', '.join(attr_b.residual_numbers)})"
                )

        # 12. Supplier material code anti-false-positive check!
        sup_codes_a: dict[str, set[str]] = {}
        all_codes_a: set[str] = set()
        for r in a.info_records:
            if r.codice_mat_fornitore_norm:
                all_codes_a.add(r.codice_mat_fornitore_norm)
                if r.fornitore_code:
                    sup_codes_a.setdefault(r.fornitore_code, set()).add(r.codice_mat_fornitore_norm)

        sup_codes_b: dict[str, set[str]] = {}
        all_codes_b: set[str] = set()
        for r in b.info_records:
            if r.codice_mat_fornitore_norm:
                all_codes_b.add(r.codice_mat_fornitore_norm)
                if r.fornitore_code:
                    sup_codes_b.setdefault(r.fornitore_code, set()).add(r.codice_mat_fornitore_norm)

        if all_codes_a and all_codes_b and all_codes_a.isdisjoint(all_codes_b):
            shared_suppliers = set(sup_codes_a.keys()) & set(sup_codes_b.keys())
            if shared_suppliers:
                sup_id = sorted(shared_suppliers)[0]
                ca = sorted(sup_codes_a[sup_id])[0]
                cb = sorted(sup_codes_b[sup_id])[0]
                msg = f"Stesso Fornitore ({sup_id}) ma Codice mat. fornitore diverso ({ca} vs {cb})"
                conflicts.append(msg)
                if supplier_code_mismatch_mode in ("block_same_supplier", "block_any_diff_code"):
                    score -= 45.0
                    hard_conflict_count += 1
                else:
                    score -= 12.0
            else:
                ca = sorted(all_codes_a)[0]
                cb = sorted(all_codes_b)[0]
                msg = f"Codici mat. fornitore diversi ({ca} vs {cb})"
                conflicts.append(msg)
                if supplier_code_mismatch_mode == "block_any_diff_code":
                    score -= 45.0
                    hard_conflict_count += 1
                elif supplier_code_mismatch_mode == "block_same_supplier":
                    score -= 22.0

        # 13. Same SAP Gruppo merci bonus (only if no hard physical conflict)
        if a.gruppo_merci and b.gruppo_merci and a.gruppo_merci.upper() == b.gruppo_merci.upper():
            if hard_conflict_count == 0:
                score += 3.0
            reasons.append(f"Stesso gruppo merci SAP ({a.gruppo_merci})")

        # Clamp positive score to 99 BEFORE applying soft supplier-code mismatch cap
        score = min(99.0, score)

        # If different suppliers have different supplier material codes in default mode, cap cleanly
        if (
            all_codes_a
            and all_codes_b
            and all_codes_a.isdisjoint(all_codes_b)
            and not (set(sup_codes_a.keys()) & set(sup_codes_b.keys()))
            and supplier_code_mismatch_mode == "block_same_supplier"
        ):
            score = min(score, 82.0 if base_score >= 95.0 else 72.0)

        # Cap score strictly below duplicate threshold whenever a hard physical conflict exists
        if hard_conflict_count >= 1:
            cap = 50.0 if hard_conflict_count == 1 else 35.0
            score = min(score, cap)

        # Clamp score 0..99 (100 is reserved for mathematical certainty!)
        final_score = round(max(0.0, min(99.0, score)), 1)
        if not reasons and final_score >= 60:
            reasons.append(f"Alta similarità descrittiva normalizzata ({base_score:.0f}%)")
        return final_score, reasons, conflicts
