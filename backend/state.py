from __future__ import annotations

import uuid
from collections import Counter
from typing import Any

from backend.deduplicator import DeduplicationEngine, elect_master_uid
from backend.domain_engine import DomainEngine
from backend.local_ai import LocalAIClient
from backend.portable_ai import PortableAIManager
from backend.models import (
    AnalysisConfig,
    CompanyDatasetSummary,
    DuplicateCluster,
    MaterialRecord,
)


class AppState:
    """Stato applicativo locale in memoria (100% locale, nessun database esterno)."""

    def __init__(self) -> None:
        self.domain_engine = DomainEngine()
        self.ai_client = LocalAIClient()
        self.portable_ai = PortableAIManager()
        self.dedup_engine = DeduplicationEngine(self.domain_engine, self.ai_client)

        self.companies: dict[str, CompanyDatasetSummary] = {}
        self.company_materials: dict[str, list[MaterialRecord]] = {}
        self.priority_order: list[str] = list(
            self.domain_engine.dictionary.get("default_priority_order", ["A.", "11", "I", "W"])
        )
        self.last_config: AnalysisConfig = AnalysisConfig(priority_order=list(self.priority_order))
        self.clusters: list[DuplicateCluster] = []
        self.last_stats: dict[str, Any] = {}
        self.progress: dict[str, Any] = {"running": False, "message": "", "current": 0, "total": 100}

    def new_company_id(self) -> str:
        return f"comp-{uuid.uuid4().hex[:8]}"

    def all_materials(self) -> list[MaterialRecord]:
        result: list[MaterialRecord] = []
        for comp in sorted(self.companies.values(), key=lambda c: c.priority):
            result.extend(self.company_materials.get(comp.id, []))
        return result

    def materials_by_uid(self) -> dict[str, MaterialRecord]:
        return {m.uid: m for m in self.all_materials()}

    def add_company(self, summary: CompanyDatasetSummary, materials: list[MaterialRecord]) -> None:
        self.companies[summary.id] = summary
        self.company_materials[summary.id] = materials
        # Automatically append newly discovered prefix to priority order if absent
        pref = summary.prefix.strip()
        if pref and pref.upper() not in [p.upper() for p in self.priority_order]:
            self.priority_order.append(pref)
        self.last_config.priority_order = list(self.priority_order)

    def remove_company(self, company_id: str) -> bool:
        if company_id not in self.companies:
            return False
        del self.companies[company_id]
        self.company_materials.pop(company_id, None)
        # Clear stale clusters referencing removed company
        self.clusters = []
        self.last_stats = {}
        return True

    def clear_all(self) -> None:
        self.companies.clear()
        self.company_materials.clear()
        self.clusters = []
        self.last_stats = {}
        self.priority_order = list(
            self.domain_engine.dictionary.get("default_priority_order", ["A.", "11", "I", "W"])
        )
        self.last_config = AnalysisConfig(priority_order=list(self.priority_order))

    def re_elect_all_masters(self, respect_manual: bool = True) -> None:
        mats = self.materials_by_uid()
        comp_prios = {c.id: c.priority for c in self.companies.values()}
        for cl in self.clusters:
            if respect_manual and cl.manual_master_override:
                continue
            valid_members = [u for u in cl.member_uids if u in mats]
            if len(valid_members) < 2:
                continue
            master_uid, sorted_members = elect_master_uid(
                valid_members, mats, self.priority_order, comp_prios
            )
            cl.master_uid = master_uid
            cl.member_uids = sorted_members

    def re_extract_all_attributes(self) -> None:
        for mats in self.company_materials.values():
            for m in mats:
                m.attributes = self.domain_engine.extract_attributes(
                    description=m.descr_materiale,
                    gruppo_merci=m.gruppo_merci,
                    um_base=m.um_base,
                )

    def get_catalog_facets(self) -> dict[str, Any]:
        mats = self.all_materials()
        cat_counts = Counter((m.attributes.category_id, m.attributes.category_label) for m in mats)
        gm_counts = Counter(m.gruppo_merci for m in mats if m.gruppo_merci)
        std_counts = Counter(std for m in mats for std in m.attributes.standards)
        return {
            "total_materials": len(mats),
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
        }

    def get_dashboard_summary(self) -> dict[str, Any]:
        mats = self.all_materials()
        approved_elim = 0
        pending_elim = 0
        counts_by_status = Counter(c.status for c in self.clusters)
        counts_by_level = Counter(c.match_level for c in self.clusters)
        for c in self.clusters:
            clones_n = max(0, len(c.member_uids) - 1)
            if c.status in ("auto_approved", "approved"):
                approved_elim += clones_n
            elif c.status == "pending_review":
                pending_elim += clones_n
        return {
            "companies_count": len(self.companies),
            "total_materials": len(mats),
            "unique_after_dedup": len(mats) - approved_elim,
            "approved_duplicates_to_remove": approved_elim,
            "pending_duplicates_candidates": pending_elim,
            "clusters_total": len(self.clusters),
            "clusters_by_status": dict(counts_by_status),
            "clusters_by_level": dict(counts_by_level),
            "priority_order": self.priority_order,
            "last_stats": self.last_stats,
        }
