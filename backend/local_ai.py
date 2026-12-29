from __future__ import annotations

import ipaddress
import json
import re
from typing import Any, Optional
from urllib.parse import urlparse

import httpx

from backend.models import LocalAIConfig, MaterialRecord

LOCAL_HOSTNAMES = {"localhost", "127.0.0.1", "::1", "0.0.0.0", "host.docker.internal"}

SYSTEM_PROMPT = """Sei un ingegnere esperto di anagrafiche articoli SAP e raccorderia industriale/alimentare (in particolare raccorderia CLAMP / Tri-Clamp, DIN 11851 / 11850, GAS / BSP / NPT, SMS, guarnizioni, valvole, serbatoi, pompe).

Il tuo compito è confrontare DUE articoli provenienti da aziende diverse (o dalla stessa azienda) e determinare se sono lo STESSO IDENTICO articolo fisico (cloni/doppioni) oppure due articoli DIVERSI.

Regole fondamentali:
1. Tieni conto di abbreviazioni umane italiane/inglesi (es. RACC.=Raccordo, GUARN.=Guarnizione, PORTAG.=Portagomma, RID.=Riduzione, CUR.=Curva, SERB.=Serbatoio, ESP.=Espansione, TC/TRI-CLAMP=Clamp, FIL.=Filettato, SALD.=A saldare, OTT.=Ottone, SIL.=Silicone).
2. Tieni conto di sinonimi tecnici (es. TEFLON=PTFE, VITON=FKM=FPM, GOMITO=CURVA, TANK=SERBATOIO, GHIERA=GIRELLA, BSP/BSPP/G=GAS, 1.4404=AISI 316L, 1.4301=AISI 304).
3. Tieni conto delle conversioni di unità di misura equivalenti:
   - LT = L = LITRI
   - 1/2" = DN15, 3/4" = DN20, 1" = DN25, 1"1/4 = DN32, 1"1/2 = DN40, 2" = DN50, 2"1/2 = DN65, 3" = DN80, 4" = DN100.
4. ATTENZIONE AI FALSI POSITIVI: due articoli NON sono cloni se differiscono in parametri tecnici sostanziali come:
   - Dimensione/capacità diversa (es. 8 LT ≠ 5 LT, DN25 ≠ DN40, 1" ≠ 1"1/2)
   - Standard di attacco diverso (CLAMP ≠ DIN ≠ GAS ≠ SMS)
   - Materiale/lega diversa (AISI 304 ≠ AISI 316/316L, Ottone ≠ Inox)
   - Elastomero diverso (EPDM ≠ PTFE ≠ Silicone ≠ Viton/FPM)
   - Tipo componente o geometria diversa (Curva 90° ≠ 45°, Maschio/Maschio ≠ Maschio/Femmina ≠ Femmina/Femmina, Tappo ≠ Portagomma)
5. Se un articolo omette un dettaglio secondario (es. uno scrive INOX e l'altro AISI 316L) ma il resto coincide, valuta con cautela (confidence media, segnala la differenza).

Rispondi ESCLUSIVAMENTE con un oggetto JSON valido con questa struttura esatta:
{
  "is_duplicate": true o false,
  "confidence": numero intero da 0 a 100,
  "reason": "spiegazione tecnica chiara e sintetica in italiano (max 2 frasi)",
  "differences": "elenco sintetico delle differenze rilevate oppure 'Nessuna differenza sostanziale'"
}"""


def validate_local_url(base_url: str, strict_local_only: bool = True) -> str:
    """
    Garantisce che l'endpoint IA sia locale (localhost o rete privata LAN RFC1918)
    quando strict_local_only=True, evitando fughe di dati aziendali verso cloud pubblici.
    """
    url = (base_url or "").strip().rstrip("/")
    if not url:
        raise ValueError("URL del server IA locale non specificato.")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"Schema URL non valido: '{parsed.scheme}'. Usa http:// o https://.")
    host = (parsed.hostname or "").lower()
    if not host:
        raise ValueError("Hostname non valido nell'URL IA.")

    if not strict_local_only:
        return url

    if host in LOCAL_HOSTNAMES or host.endswith(".local") or host.endswith(".lan") or host.endswith(".internal"):
        return url

    try:
        ip = ipaddress.ip_address(host)
        if ip.is_loopback or ip.is_private:
            return url
    except ValueError:
        pass

    raise ValueError(
        f"Blocco Privacy Locale attivo: l'host '{host}' non è locale (localhost o rete privata LAN). "
        "Nessun dato aziendale è stato inviato. Usa Ollama/LM Studio in locale o sulla tua LAN aziendale."
    )


def _format_material_for_prompt(m: MaterialRecord, label: str) -> str:
    suppliers = []
    for rec in m.info_records[:5]:
        s = f"{rec.fornitore_name or rec.fornitore_code}"
        if rec.codice_mat_fornitore_raw:
            s += f" [Cod.Forn: {rec.codice_mat_fornitore_raw}]"
        if rec.prezzo_netto_ordine or rec.prezzo_netto:
            p = rec.prezzo_netto_ordine or rec.prezzo_netto
            s += f" (Prezzo: {p} {rec.divisa})"
        suppliers.append(s)

    sup_str = "; ".join(suppliers) if suppliers else "Nessun record info acquisti"
    attr = m.attributes
    attr_bits = []
    if attr.standards:
        attr_bits.append(f"Standard={','.join(attr.standards)}")
    if attr.dn_sizes:
        attr_bits.append(f"DN={','.join(str(x) for x in attr.dn_sizes)}")
    if attr.volumes_l:
        attr_bits.append(f"Volume={','.join(str(x)+'L' for x in attr.volumes_l)}")
    if attr.alloy:
        attr_bits.append(f"Lega={attr.alloy}")
    if attr.elastomer:
        attr_bits.append(f"Elastomero={attr.elastomer}")
    if attr.gender:
        attr_bits.append(f"Genere={attr.gender}")

    return (
        f"--- {label} ---\n"
        f"Azienda: {m.company_name} (Prefisso: {m.company_prefix or m.detected_prefix})\n"
        f"Codice Materiale: {m.materiale}\n"
        f"Descrizione: {m.descr_materiale}\n"
        f"Gruppo Merci SAP: {m.gruppo_merci or '-'} | UM: {m.um_base or '-'} | Prezzo: {m.prezzo if m.prezzo is not None else '-'} {m.divisa}\n"
        f"Attributi estratti: {', '.join(attr_bits) if attr_bits else '-'}\n"
        f"Fornitori / Codici fornitore: {sup_str}"
    )


def parse_ai_json_response(content: str) -> dict[str, Any]:
    text = (content or "").strip()
    # Strip markdown code blocks if present
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)

    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{[\s\S]*\}", text)
        if not m:
            raise ValueError(f"Risposta IA non in formato JSON valido: {text[:200]}")
        data = json.loads(m.group(0))

    is_dup = bool(data.get("is_duplicate", False))
    try:
        conf = int(round(float(data.get("confidence", 50))))
    except (TypeError, ValueError):
        conf = 50
    conf = max(0, min(100, conf))
    reason = str(data.get("reason", "")).strip() or "Valutazione completata dall'IA locale."
    differences = str(data.get("differences", "")).strip() or "Nessuna differenza segnalata."
    return {
        "is_duplicate": is_dup,
        "confidence": conf,
        "reason": reason,
        "differences": differences,
    }


class LocalAIClient:
    """Client HTTP asincrono per modelli LLM 100% locali (Ollama / LM Studio / OpenAI-compatible)."""

    async def test_connection(
        self,
        provider: str,
        base_url: str,
        strict_local_only: bool = True,
    ) -> dict[str, Any]:
        url = validate_local_url(base_url, strict_local_only=strict_local_only)
        try:
            # trust_env=False bypasses corporate HTTP_PROXY/HTTPS_PROXY for local/LAN AI servers
            async with httpx.AsyncClient(timeout=8.0, trust_env=False) as client:
                if provider == "ollama":
                    resp = await client.get(f"{url}/api/tags")
                    resp.raise_for_status()
                    payload = resp.json()
                    models = [m.get("name", "") for m in payload.get("models", []) if m.get("name")]
                    return {
                        "ok": True,
                        "provider": provider,
                        "base_url": url,
                        "models": models,
                        "message": f"Connesso a Ollama locale ({len(models)} modelli disponibili).",
                    }
                else:
                    endpoint = url if url.endswith("/v1") else f"{url}/v1"
                    resp = await client.get(f"{endpoint}/models")
                    resp.raise_for_status()
                    payload = resp.json()
                    models = [m.get("id", "") for m in payload.get("data", []) if m.get("id")]
                    return {
                        "ok": True,
                        "provider": provider,
                        "base_url": url,
                        "models": models,
                        "message": f"Connesso al server locale OpenAI-compatibile ({len(models)} modelli).",
                    }
        except Exception as exc:
            return {
                "ok": False,
                "provider": provider,
                "base_url": url,
                "models": [],
                "message": (
                    f"Impossibile raggiungere il server IA locale ({url}): {exc}. "
                    "Assicurati che il motore IA Portable o Ollama sia avviato in locale."
                ),
            }

    async def evaluate_pair(
        self,
        a: MaterialRecord,
        b: MaterialRecord,
        config: LocalAIConfig,
    ) -> dict[str, Any]:
        url = validate_local_url(config.base_url, strict_local_only=config.strict_local_only)
        user_prompt = (
            "Confronta i due articoli seguenti e stabilisci se sono lo stesso articolo (clone/doppione).\n\n"
            f"{_format_material_for_prompt(a, 'ARTICOLO A')}\n\n"
            f"{_format_material_for_prompt(b, 'ARTICOLO B')}\n\n"
            "Restituisci solo il JSON richiesto."
        )

        # trust_env=False ensures corporate proxies never intercept local 127.0.0.1/LAN inference
        async with httpx.AsyncClient(timeout=float(config.timeout_seconds), trust_env=False) as client:
            if config.provider == "ollama":
                payload = {
                    "model": config.model,
                    "stream": False,
                    "format": "json",
                    "options": {"temperature": config.temperature, "num_predict": 256},
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": user_prompt},
                    ],
                }
                resp = await client.post(f"{url}/api/chat", json=payload)
                if resp.status_code >= 400:
                    raise RuntimeError(f"Ollama HTTP {resp.status_code}: {resp.text[:200]}")
                raw_content = resp.json().get("message", {}).get("content", "")
            else:
                endpoint = url if url.endswith("/v1") else f"{url}/v1"
                payload = {
                    "model": config.model or "local-model",
                    "temperature": config.temperature,
                    "max_tokens": 256,
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": user_prompt},
                    ],
                }
                resp = await client.post(f"{endpoint}/chat/completions", json=payload)
                if resp.status_code >= 400:
                    raise RuntimeError(f"Server IA HTTP {resp.status_code}: {resp.text[:200]}")
                choices = resp.json().get("choices", [])
                msg = choices[0].get("message", {}) if choices else {}
                raw_content = (msg.get("content") or msg.get("reasoning_content") or "").strip()

        return parse_ai_json_response(raw_content)
