from __future__ import annotations

from typing import Any

from backend.deduplicator import get_prefix_priority_rank
from backend.models import CompanyDatasetSummary, DuplicateCluster, MaterialRecord


def _pair_matches_for_member(
    cluster: DuplicateCluster,
    master_uid: str,
    clone_uid: str,
) -> tuple[bool, float, str]:
    """
    Determina per un singolo clone del cluster se è un clone CERTO (matematico o cluster approvato)
    oppure POSSIBILE, la sua confidenza % e la motivazione sintetica.
    """
    direct = None
    any_math_touching_clone = False
    best_score = cluster.confidence
    reasons: list[str] = []

    for pm in cluster.pair_matches:
        touches_clone = pm.uid_a == clone_uid or pm.uid_b == clone_uid
        is_direct = {pm.uid_a, pm.uid_b} == {master_uid, clone_uid}
        if is_direct:
            direct = pm
        if touches_clone and pm.match_type == "math_supplier":
            any_math_touching_clone = True
        if touches_clone:
            for r in pm.reasons:
                if r not in reasons:
                    reasons.append(r)

    if direct is not None:
        best_score = direct.score
        if direct.ai_reason:
            reasons.insert(0, f"IA: {direct.ai_reason}")
        elif direct.reasons:
            reasons = list(direct.reasons)

    is_certain = (
        cluster.status in ("auto_approved", "approved")
        or (direct is not None and direct.match_type == "math_supplier")
        or any_math_touching_clone
    )
    reason_text = " • ".join(reasons[:2]) if reasons else cluster.summary_reason
    return is_certain, round(float(best_score), 1), reason_text


def build_unified_table(
    companies: list[CompanyDatasetSummary],
    materials: list[MaterialRecord],
    clusters: list[DuplicateCluster],
    priority_order: list[str],
) -> dict[str, Any]:
    """
    Costruisce la Tabella Unificata rispettando rigorosamente l'ordine di priorità (A. -> 11 -> I -> W -> ...):
      - Ogni riga rappresenta 1 articolo principale (Master di un cluster attivo oppure articolo senza cloni).
      - Semaforo riga:
          * 'green'  -> NESSUN CLONE (articolo unico o cluster rifiutato)
          * 'orange' -> POSSIBILE CLONE (ha uno o più possibili cloni in verifica)
          * 'red'    -> CLONE SICURO (ha almeno un clone certo 100% matematico o approvato)
      - I cloni di ciascun Master vengono allineati in ordine di priorità come lista `clones`
        pronta per essere affiancata su colonne successive in Excel e nella Web App.
    """
    materials_by_uid = {m.uid: m for m in materials}
    company_priorities = {c.id: c.priority for c in companies}
    norm_order = [p.strip().upper() for p in priority_order if p and p.strip()]

    # Active clusters = non-rejected clusters (rejected means "not duplicates", so they stay green standalone rows)
    active_clusters = [c for c in clusters if c.status != "rejected"]

    cluster_by_master: dict[str, DuplicateCluster] = {}
    absorbed_clone_uids: set[str] = set()

    for cl in active_clusters:
        if cl.master_uid not in materials_by_uid:
            continue
        cluster_by_master[cl.master_uid] = cl
        for uid in cl.member_uids:
            if uid != cl.master_uid and uid in materials_by_uid:
                absorbed_clone_uids.add(uid)

    # Primary rows: every material that is NOT absorbed as a clone under a higher-priority Master
    primary_materials = [m for m in materials if m.uid not in absorbed_clone_uids]

    # Sort strictly by priority order (A. -> 11 -> I -> W -> ...) and then by Materiale code
    primary_materials.sort(
        key=lambda m: (
            get_prefix_priority_rank(m, priority_order, company_priorities)[0],
            get_prefix_priority_rank(m, priority_order, company_priorities)[1],
            m.materiale.strip().upper(),
        )
    )

    rows: list[dict[str, Any]] = []
    max_clones = 0
    counts = {"green": 0, "orange": 0, "red": 0}

    for m in primary_materials:
        pref = m.company_prefix or m.detected_prefix
        pref_rank = get_prefix_priority_rank(m, priority_order, company_priorities)[0]
        if pref_rank < len(norm_order):
            priority_label = f"{pref_rank + 1} - {priority_order[pref_rank]}"
        else:
            priority_label = f"{len(norm_order) + 1} - {pref or 'Altro'}"

        cl = cluster_by_master.get(m.uid)
        clones_list: list[dict[str, Any]] = []

        if cl is not None:
            clone_uids = [u for u in cl.member_uids if u != m.uid and u in materials_by_uid]
            # Sort clones on the right following the same priority order (e.g. 11, then I, then W)
            clone_uids.sort(
                key=lambda u: get_prefix_priority_rank(materials_by_uid[u], priority_order, company_priorities)
            )
            for cu in clone_uids:
                cm = materials_by_uid[cu]
                is_certain, score, reason_txt = _pair_matches_for_member(cl, m.uid, cu)
                c_sups = list(dict.fromkeys(
                    f"{r.fornitore_code} {r.fornitore_name}".strip()
                    for r in cm.info_records
                    if r.fornitore_code or r.fornitore_name
                ))
                c_sup_codes = list(dict.fromkeys(
                    r.codice_mat_fornitore_raw for r in cm.info_records if r.codice_mat_fornitore_raw
                ))
                clones_list.append({
                    "uid": cm.uid,
                    "company_name": cm.company_name,
                    "prefix": cm.company_prefix or cm.detected_prefix,
                    "materiale": cm.materiale,
                    "descr_materiale": cm.descr_materiale,
                    "prezzo": cm.prezzo,
                    "divisa": cm.divisa,
                    "fornitori": " | ".join(c_sups),
                    "codici_mat_fornitore": " | ".join(c_sup_codes),
                    "status_color": "red" if is_certain else "orange",
                    "status_label": "CLONE SICURO" if is_certain else "POSSIBILE CLONE",
                    "confidence": score,
                    "reason": reason_txt,
                })

        n_certain = sum(1 for c in clones_list if c["status_color"] == "red")
        n_possible = sum(1 for c in clones_list if c["status_color"] == "orange")

        if not clones_list:
            traffic_light = "green"
            traffic_label = "NESSUN CLONE"
        elif n_certain > 0:
            traffic_light = "red"
            traffic_label = "CLONE SICURO"
        else:
            traffic_light = "orange"
            traffic_label = "POSSIBILE CLONE"

        counts[traffic_light] += 1
        max_clones = max(max_clones, len(clones_list))

        suppliers = list(dict.fromkeys(
            f"{r.fornitore_code} {r.fornitore_name}".strip()
            for r in m.info_records
            if r.fornitore_code or r.fornitore_name
        ))
        sup_codes = list(dict.fromkeys(
            r.codice_mat_fornitore_raw for r in m.info_records if r.codice_mat_fornitore_raw
        ))

        rows.append({
            "uid": m.uid,
            "cluster_id": cl.cluster_id if cl else "",
            "cluster_status": cl.status if cl else "",
            "traffic_light": traffic_light,
            "traffic_label": traffic_label,
            "priority_rank": pref_rank + 1,
            "priority_label": priority_label,
            "company_id": m.company_id,
            "company_name": m.company_name,
            "prefix": pref,
            "materiale": m.materiale,
            "descr_materiale": m.descr_materiale,
            "category_id": m.attributes.category_id,
            "category_label": m.attributes.category_label,
            "standards": ", ".join(m.attributes.standards),
            "dn_sizes": "/".join(f"DN{d}" for d in m.attributes.dn_sizes),
            "volumes_l": "/".join(f"{v:g} L" for v in m.attributes.volumes_l),
            "alloy": m.attributes.alloy,
            "elastomer": m.attributes.elastomer,
            "divisione": m.divisione,
            "gruppo_merci": m.gruppo_merci,
            "tipo_materiale": m.tipo_materiale,
            "um_base": m.um_base,
            "prezzo": m.prezzo,
            "divisa": m.divisa,
            "fornitori": " | ".join(suppliers),
            "codici_mat_fornitore": " | ".join(sup_codes),
            "has_anagrafica": m.has_anagrafica,
            "clones_total": len(clones_list),
            "clones_certain": n_certain,
            "clones_possible": n_possible,
            "confidence": cl.confidence if cl else None,
            "summary_reason": cl.summary_reason if cl else "",
            "ai_summary": cl.ai_summary if cl else "",
            "clones": clones_list,
        })

    return {
        "priority_order": priority_order,
        "total_rows": len(rows),
        "max_clones": max_clones,
        "counts": counts,
        "rows": rows,
    }
