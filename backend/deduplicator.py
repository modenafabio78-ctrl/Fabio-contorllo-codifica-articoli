from __future__ import annotations

from collections import defaultdict
from typing import Any, Callable, Optional

from backend.domain_engine import DomainEngine
from backend.local_ai import LocalAIClient
from backend.models import (
    AnalysisConfig,
    CompanyDatasetSummary,
    DuplicateCluster,
    MaterialRecord,
    PairMatch,
)


class UnionFind:
    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def find(self, x: str) -> str:
        if x not in self.parent:
            self.parent[x] = x
            return x
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def get_prefix_priority_rank(
    material: MaterialRecord,
    priority_order: list[str],
    company_priorities: dict[str, int],
) -> tuple[int, int, int, int, int, str]:
    """
    Calcola la chiave di ordinamento per eleggere il Codice Master di un cluster.
    Valori più bassi = priorità più alta!
    Ordine predefinito prefissi: A. (0) > 11 (1) > I (2) > W (3) > altri.
    """
    norm_order = [p.strip().upper() for p in priority_order if p and p.strip()]
    mat_upper = material.materiale.strip().upper()
    pref_candidates = [
        material.detected_prefix.strip().upper(),
        material.company_prefix.strip().upper(),
    ]

    prefix_rank = len(norm_order) + 100
    for idx, p in enumerate(norm_order):
        if p in pref_candidates or mat_upper.startswith(p):
            prefix_rank = idx
            break

    comp_rank = company_priorities.get(material.company_id, 9999)
    has_anag_rank = 0 if material.has_anagrafica else 1
    has_sup_code_rank = 0 if any(r.codice_mat_fornitore_norm for r in material.info_records) else 1
    desc_richness_rank = -len(material.descr_materiale or "")
    return (prefix_rank, comp_rank, has_anag_rank, has_sup_code_rank, desc_richness_rank, mat_upper)


def elect_master_uid(
    member_uids: list[str],
    materials_by_uid: dict[str, MaterialRecord],
    priority_order: list[str],
    company_priorities: dict[str, int],
) -> tuple[str, list[str]]:
    sorted_uids = sorted(
        member_uids,
        key=lambda u: get_prefix_priority_rank(materials_by_uid[u], priority_order, company_priorities),
    )
    return sorted_uids[0], sorted_uids


class DeduplicationEngine:
    """
    Motore multi-livello per individuare cloni di articoli tra più aziende:
      1. Certezza Matematica (100%): stesso Fornitore + stesso Codice mat. fornitore
      1b. (Opzionale) Stesso codice Materiale al netto del prefisso aziendale
      2. Analisi Tecnica/Semantica per categoria (Clamp, DIN, GAS, ecc.)
      3. Verifica opzionale con IA Locale (Ollama / LM Studio) sui candidati
      4. Clustering Union-Find ed elezione Master secondo priorità prefissi (A. > 11 > I > W > ...)
    """

    def __init__(self, domain_engine: DomainEngine, ai_client: Optional[LocalAIClient] = None) -> None:
        self.domain_engine = domain_engine
        self.ai_client = ai_client or LocalAIClient()

    def _filter_materials(
        self,
        materials: list[MaterialRecord],
        config: AnalysisConfig,
    ) -> list[MaterialRecord]:
        result: list[MaterialRecord] = []
        cat_filter = {c.strip().lower() for c in config.filter_categories if c.strip()}
        gm_filter = {g.strip().upper() for g in config.filter_gruppo_merci if g.strip()}

        for m in materials:
            if not config.include_orphan_info_records and not m.has_anagrafica:
                continue
            if cat_filter and m.attributes.category_id.lower() not in cat_filter:
                continue
            if gm_filter and m.gruppo_merci.strip().upper() not in gm_filter:
                continue
            result.append(m)
        return result

    def _pair_key(self, uid_a: str, uid_b: str) -> tuple[str, str]:
        return (uid_a, uid_b) if uid_a < uid_b else (uid_b, uid_a)

    def _can_pair(self, a: MaterialRecord, b: MaterialRecord, config: AnalysisConfig) -> bool:
        if a.uid == b.uid:
            return False
        if not config.include_within_same_company and a.company_id == b.company_id:
            return False
        return True

    async def analyze(
        self,
        materials: list[MaterialRecord],
        companies: list[CompanyDatasetSummary],
        config: AnalysisConfig,
        progress_cb: Optional[Callable[[str, int, int], None]] = None,
    ) -> tuple[list[DuplicateCluster], dict[str, int]]:
        filtered = self._filter_materials(materials, config)
        materials_by_uid = {m.uid: m for m in filtered}
        company_priorities = {c.id: c.priority for c in companies}

        pair_matches_map: dict[tuple[str, str], PairMatch] = {}
        gray_zone_map: dict[tuple[str, str], PairMatch] = {}
        stats: dict[str, Any] = {
            "analyzed_materials": len(filtered),
            "math_pairs": 0,
            "code_pairs": 0,
            "technical_pairs": 0,
            "ai_requested": bool(config.run_local_ai and config.local_ai.enabled),
            "ai_evaluated_pairs": 0,
            "ai_confirmed_pairs": 0,
            "ai_rejected_pairs": 0,
            "ai_discovered_gray_zone": 0,
            "ai_errors": 0,
            "ai_error_sample": "",
        }

        if progress_cb:
            progress_cb("Ricerca certezze matematiche (Fornitore + Codice mat. fornitore)...", 10, 100)

        # --- LIVELLO 1: CERTEZZA MATEMATICA (Fornitore + Codice mat. fornitore) ---
        if config.enable_math_supplier:
            sup_index: dict[tuple[str, str], list[MaterialRecord]] = defaultdict(list)
            for m in filtered:
                seen_keys_for_mat: set[tuple[str, str]] = set()
                for rec in m.info_records:
                    if rec.fornitore_code and rec.codice_mat_fornitore_norm:
                        k = (rec.fornitore_code, rec.codice_mat_fornitore_norm)
                        if k not in seen_keys_for_mat:
                            seen_keys_for_mat.add(k)
                            sup_index[k].append(m)

            for (forn_code, cod_mat_forn), group in sup_index.items():
                if len(group) < 2:
                    continue
                for i in range(len(group)):
                    for j in range(i + 1, len(group)):
                        a, b = group[i], group[j]
                        if not self._can_pair(a, b, config):
                            continue
                        pk = self._pair_key(a.uid, b.uid)
                        reason = f"Certezza matematica: stesso Fornitore ({forn_code}) e Codice mat. fornitore ({cod_mat_forn})"
                        if pk in pair_matches_map and pair_matches_map[pk].match_type == "math_supplier":
                            if reason not in pair_matches_map[pk].reasons:
                                pair_matches_map[pk].reasons.append(reason)
                        else:
                            pair_matches_map[pk] = PairMatch(
                                uid_a=pk[0],
                                uid_b=pk[1],
                                match_type="math_supplier",
                                score=100.0,
                                reasons=[reason],
                                conflicts=[],
                            )
                            stats["math_pairs"] += 1

        # --- LIVELLO 1b (OPZIONALE): STESSO CODICE MATERIALE SENZA PREFISSO ---
        if config.enable_same_code_no_prefix:
            code_index: dict[str, list[MaterialRecord]] = defaultdict(list)
            for m in filtered:
                core = m.materiale_without_prefix.strip().upper()
                if len(core) >= 4:
                    code_index[core].append(m)

            for core, group in code_index.items():
                if len(group) < 2:
                    continue
                for i in range(len(group)):
                    for j in range(i + 1, len(group)):
                        a, b = group[i], group[j]
                        if not self._can_pair(a, b, config):
                            continue
                        pk = self._pair_key(a.uid, b.uid)
                        if pk in pair_matches_map:
                            continue
                        # Verify no severe technical contradiction before matching solely on stripped code
                        tech_score, tech_reasons, tech_conflicts = self.domain_engine.compare_materials(
                            a, b, supplier_code_mismatch_mode=config.supplier_code_mismatch_mode
                        )
                        pair_matches_map[pk] = PairMatch(
                            uid_a=pk[0],
                            uid_b=pk[1],
                            match_type="same_code_no_prefix",
                            score=96.0 if not tech_conflicts else max(75.0, tech_score),
                            reasons=[f"Stesso codice Materiale al netto del prefisso ({core})"] + tech_reasons,
                            conflicts=tech_conflicts,
                        )
                        stats["code_pairs"] += 1

        # --- LIVELLO 2: ANALISI TECNICA / SEMANTICA PER CATEGORIA ---
        if config.enable_technical_matching:
            if progress_cb:
                progress_cb("Confronto tecnico/semantico descrizioni per categoria...", 35, 100)

            by_category: dict[str, list[MaterialRecord]] = defaultdict(list)
            for m in filtered:
                by_category[m.attributes.category_id].append(m)

            candidate_pairs: set[tuple[str, str]] = set()
            for cat_id, cat_items in by_category.items():
                if len(cat_items) < 2:
                    continue
                if len(cat_items) <= 250:
                    for i in range(len(cat_items)):
                        for j in range(i + 1, len(cat_items)):
                            a, b = cat_items[i], cat_items[j]
                            if self._can_pair(a, b, config):
                                candidate_pairs.add(self._pair_key(a.uid, b.uid))
                else:
                    inv_index: dict[str, list[str]] = defaultdict(list)
                    for m in cat_items:
                        for tok in set(m.attributes.tokens):
                            if len(tok) >= 2:
                                inv_index[tok].append(m.uid)
                    max_bucket = max(40, int(len(cat_items) * 0.35))
                    for tok, uids in inv_index.items():
                        if 2 <= len(uids) <= max_bucket:
                            for i in range(len(uids)):
                                for j in range(i + 1, len(uids)):
                                    ua, ub = uids[i], uids[j]
                                    if self._can_pair(materials_by_uid[ua], materials_by_uid[ub], config):
                                        candidate_pairs.add(self._pair_key(ua, ub))

            gray_floor = max(58.0, config.technical_threshold - 16.0)
            for pk in candidate_pairs:
                if pk in pair_matches_map:
                    continue
                a = materials_by_uid[pk[0]]
                b = materials_by_uid[pk[1]]
                score, reasons, conflicts = self.domain_engine.compare_materials(
                    a, b, supplier_code_mismatch_mode=config.supplier_code_mismatch_mode
                )
                if score >= config.technical_threshold:
                    pair_matches_map[pk] = PairMatch(
                        uid_a=pk[0],
                        uid_b=pk[1],
                        match_type="technical_semantic",
                        score=score,
                        reasons=reasons,
                        conflicts=conflicts,
                    )
                    stats["technical_pairs"] += 1
                elif config.run_local_ai and config.local_ai.enabled and not conflicts and score >= gray_floor:
                    # Borderline synonym/abbreviation candidates for Local AI discovery!
                    gray_zone_map[pk] = PairMatch(
                        uid_a=pk[0],
                        uid_b=pk[1],
                        match_type="technical_semantic",
                        score=score,
                        reasons=reasons,
                        conflicts=conflicts,
                    )

        # --- LIVELLO 3: VERIFICA OPZIONALE CON IA LOCALE (PORTABLE / OLLAMA / LM STUDIO) ---
        if config.run_local_ai and config.local_ai.enabled:
            if progress_cb:
                progress_cb("Verifica connessione al server IA Locale...", 50, 100)
            conn = await self.ai_client.test_connection(
                provider=config.local_ai.provider,
                base_url=config.local_ai.base_url,
                strict_local_only=config.local_ai.strict_local_only,
            )
            if not conn.get("ok"):
                stats["ai_errors"] += 1
                stats["ai_error_sample"] = conn.get("message") or "Server IA locale non raggiungibile."
            else:
                non_math_keys = [
                    pk for pk, pm in pair_matches_map.items()
                    if pm.match_type != "math_supplier"
                ]
                non_math_keys.sort(key=lambda pk: pair_matches_map[pk].score, reverse=True)

                gray_keys = sorted(gray_zone_map.keys(), key=lambda pk: gray_zone_map[pk].score, reverse=True)
                # Evaluate technical candidates first, then use remaining budget on gray-zone discovery
                combined_eval: list[tuple[tuple[str, str], bool]] = [
                    (pk, False) for pk in non_math_keys
                ] + [
                    (pk, True) for pk in gray_keys
                ]
                to_eval = combined_eval[: config.local_ai.max_pairs]

                total_ai = len(to_eval)
                consecutive_errors = 0
                for idx, (pk, is_gray) in enumerate(to_eval, 1):
                    if progress_cb:
                        pct = 55 + int((idx / max(1, total_ai)) * 40)
                        progress_cb(f"Verifica IA Locale ({idx}/{total_ai})...", pct, 100)
                    pm = gray_zone_map[pk] if is_gray else pair_matches_map[pk]
                    a = materials_by_uid[pk[0]]
                    b = materials_by_uid[pk[1]]
                    try:
                        ai_res = await self.ai_client.evaluate_pair(a, b, config.local_ai)
                        consecutive_errors = 0
                        stats["ai_evaluated_pairs"] += 1
                        pm.ai_verdict = ai_res["is_duplicate"]
                        pm.ai_confidence = ai_res["confidence"]
                        pm.ai_reason = ai_res["reason"]
                        pm.ai_differences = ai_res["differences"]
                        pm.match_type = "ai_verified"
                        if ai_res["is_duplicate"]:
                            stats["ai_confirmed_pairs"] += 1
                            pm.score = round(0.30 * pm.score + 0.70 * float(ai_res["confidence"]), 1)
                            pm.reasons.insert(0, f"IA Locale: {ai_res['reason']}")
                            if is_gray and ai_res["confidence"] >= 70:
                                pair_matches_map[pk] = pm
                                stats["ai_discovered_gray_zone"] += 1
                        else:
                            stats["ai_rejected_pairs"] += 1
                            pm.conflicts.append(f"IA Locale (NON clone): {ai_res['reason']}")
                    except Exception as exc:
                        stats["ai_errors"] += 1
                        if not stats["ai_error_sample"]:
                            stats["ai_error_sample"] = str(exc)
                        consecutive_errors += 1
                        if not is_gray:
                            pm.conflicts.append(f"IA locale non riuscita: {exc}")
                        if consecutive_errors >= 3:
                            break

        # --- LIVELLO 4: CLUSTERING UNION-FIND + ELEZIONE MASTER PER PRIORITÀ ---
        if progress_cb:
            progress_cb("Creazione cluster ed elezione codici Master per priorità...", 96, 100)

        uf = UnionFind()
        active_matches: list[PairMatch] = []
        for pm in pair_matches_map.values():
            # If local AI explicitly rejected a pair with high confidence (>=70), don't merge it into a cluster
            if pm.ai_verdict is False and (pm.ai_confidence or 0) >= 70:
                continue
            active_matches.append(pm)
            uf.union(pm.uid_a, pm.uid_b)

        comp_members: dict[str, list[str]] = defaultdict(list)
        all_matched_uids: set[str] = set()
        for pm in active_matches:
            all_matched_uids.add(pm.uid_a)
            all_matched_uids.add(pm.uid_b)

        for uid in all_matched_uids:
            comp_members[uf.find(uid)].append(uid)

        comp_matches: dict[str, list[PairMatch]] = defaultdict(list)
        for pm in active_matches:
            comp_matches[uf.find(pm.uid_a)].append(pm)

        clusters: list[DuplicateCluster] = []
        for idx, (root, members) in enumerate(comp_members.items(), 1):
            if len(members) < 2:
                continue
            master_uid, sorted_members = elect_master_uid(
                members, materials_by_uid, config.priority_order, company_priorities
            )
            p_matches = comp_matches[root]
            master_mat = materials_by_uid[master_uid]

            has_math = any(pm.match_type == "math_supplier" for pm in p_matches)
            all_math = all(pm.match_type == "math_supplier" for pm in p_matches)
            ai_checked = any(pm.ai_verdict is not None for pm in p_matches)
            ai_confirmed = ai_checked and all(pm.ai_verdict is True for pm in p_matches if pm.ai_verdict is not None)
            max_score = max(pm.score for pm in p_matches)
            avg_score = round(sum(pm.score for pm in p_matches) / len(p_matches), 1)
            has_conflicts = any(pm.conflicts for pm in p_matches)

            if all_math:
                match_level = "math_certainty"
                status = "auto_approved" if config.auto_approve_math else "pending_review"
                confidence = 100.0
            elif has_math:
                match_level = "math_certainty"
                status = "pending_review"
                confidence = round(max(95.0, avg_score), 1)
            elif ai_confirmed:
                match_level = "ai_confirmed"
                status = "pending_review"
                confidence = max_score
            elif avg_score >= 88.0 and not has_conflicts:
                match_level = "technical_high"
                status = "pending_review"
                confidence = avg_score
            else:
                match_level = "technical_review"
                status = "pending_review"
                confidence = avg_score

            # Build readable summary reason
            first_reasons = []
            for pm in p_matches:
                for r in pm.reasons:
                    if r not in first_reasons:
                        first_reasons.append(r)
            summary_reason = " • ".join(first_reasons[:3]) if first_reasons else "Similarità descrittiva"

            ai_reasons = [pm.ai_reason for pm in p_matches if pm.ai_reason]
            ai_summary = " | ".join(dict.fromkeys(ai_reasons)) if ai_reasons else None

            clusters.append(
                DuplicateCluster(
                    cluster_id=f"CL-{idx:04d}",
                    status=status,
                    match_level=match_level,
                    confidence=confidence,
                    category_id=master_mat.attributes.category_id,
                    category_label=master_mat.attributes.category_label,
                    master_uid=master_uid,
                    member_uids=sorted_members,
                    manual_master_override=False,
                    pair_matches=p_matches,
                    summary_reason=summary_reason,
                    ai_checked=ai_checked,
                    ai_summary=ai_summary,
                )
            )

        # Sort clusters: math certainty first, then ai_confirmed, then highest confidence
        level_rank = {
            "math_certainty": 0,
            "ai_confirmed": 1,
            "technical_high": 2,
            "technical_review": 3,
        }
        clusters.sort(key=lambda c: (level_rank[c.match_level], -c.confidence, c.cluster_id))
        # Re-number cleanly after sorting
        for idx, c in enumerate(clusters, 1):
            c.cluster_id = f"CL-{idx:04d}"

        if progress_cb:
            progress_cb("Analisi completata!", 100, 100)

        return clusters, stats

    async def verify_cluster_with_ai(
        self,
        cluster: DuplicateCluster,
        materials_by_uid: dict[str, MaterialRecord],
        ai_config: LocalAIConfig,
    ) -> DuplicateCluster:
        """Verifica un singolo cluster con l'IA locale confrontando ogni clone col Master attuale."""
        master = materials_by_uid[cluster.master_uid]
        updated_matches: list[PairMatch] = list(cluster.pair_matches)
        ai_notes: list[str] = []
        confidences: list[float] = []
        all_confirmed = True

        for uid in cluster.member_uids:
            if uid == cluster.master_uid:
                continue
            clone = materials_by_uid[uid]
            res = await self.ai_client.evaluate_pair(master, clone, ai_config)
            ai_notes.append(f"{clone.materiale}: {'CLONE' if res['is_duplicate'] else 'DIVERSO'} ({res['confidence']}%) — {res['reason']}")
            confidences.append(float(res["confidence"]))
            if not res["is_duplicate"]:
                all_confirmed = False

            # Update existing pair match or add one
            pk = self._pair_key(master.uid, clone.uid)
            matched_pm = next((pm for pm in updated_matches if self._pair_key(pm.uid_a, pm.uid_b) == pk), None)
            if matched_pm is None:
                matched_pm = PairMatch(
                    uid_a=pk[0],
                    uid_b=pk[1],
                    match_type="ai_verified",
                    score=float(res["confidence"]),
                    reasons=[],
                    conflicts=[],
                )
                updated_matches.append(matched_pm)
            matched_pm.ai_verdict = res["is_duplicate"]
            matched_pm.ai_confidence = res["confidence"]
            matched_pm.ai_reason = res["reason"]
            matched_pm.ai_differences = res["differences"]
            if matched_pm.match_type != "math_supplier":
                matched_pm.match_type = "ai_verified"
                matched_pm.score = float(res["confidence"])

        cluster.pair_matches = updated_matches
        cluster.ai_checked = True
        cluster.ai_summary = " | ".join(ai_notes)
        if cluster.match_level != "math_certainty":
            if all_confirmed and confidences:
                cluster.match_level = "ai_confirmed"
                cluster.confidence = round(sum(confidences) / len(confidences), 1)
            else:
                cluster.match_level = "technical_review"
                if confidences:
                    cluster.confidence = round(min(confidences), 1)
        return cluster
