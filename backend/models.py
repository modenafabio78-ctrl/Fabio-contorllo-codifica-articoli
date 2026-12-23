from __future__ import annotations

from typing import Any, Literal, Optional
from pydantic import BaseModel, Field


class InfoRecord(BaseModel):
    record_info: str = ""
    fornitore_raw: str = ""
    fornitore_code: str = ""
    fornitore_name: str = ""
    materiale: str = ""
    codice_mat_fornitore_raw: str = ""
    codice_mat_fornitore_norm: str = ""
    prezzo_netto: Optional[float] = None
    prezzo_netto_ordine: Optional[float] = None
    divisa: str = ""
    unita_prezzo: str = ""
    um_ordine: str = ""
    documento_acquisto: str = ""
    data_documento: str = ""
    materiale_gruppo_merci: str = ""
    org_acquisti: str = ""
    gruppo_acquisti: str = ""
    raw_row: dict[str, Any] = Field(default_factory=dict)


class ExtractedAttributes(BaseModel):
    category_id: str = "altro"
    category_label: str = "Altro / Generico"
    standards: list[str] = Field(default_factory=list)
    component_type: str = ""
    dn_sizes: list[int] = Field(default_factory=list)
    mm_sizes: list[float] = Field(default_factory=list)
    volumes_l: list[float] = Field(default_factory=list)
    angles_deg: list[int] = Field(default_factory=list)
    pressures_bar: list[float] = Field(default_factory=list)
    alloy: str = ""
    elastomer: str = ""
    gender: str = ""
    residual_numbers: list[str] = Field(default_factory=list)
    normalized_text: str = ""
    tokens: list[str] = Field(default_factory=list)


class MaterialRecord(BaseModel):
    uid: str
    company_id: str
    company_name: str
    company_prefix: str = ""
    materiale: str
    detected_prefix: str = ""
    materiale_without_prefix: str = ""
    divisione: str = ""
    descr_materiale: str = ""
    tipo_materiale: str = ""
    gruppo_merci: str = ""
    um_base: str = ""
    gruppo_acquisti: str = ""
    prezzo: Optional[float] = None
    divisa: str = ""
    unita_prezzo: str = ""
    autore: str = ""
    ultima_modifica: str = ""
    has_anagrafica: bool = True
    info_records: list[InfoRecord] = Field(default_factory=list)
    attributes: ExtractedAttributes = Field(default_factory=ExtractedAttributes)
    raw_anagrafica: dict[str, Any] = Field(default_factory=dict)


class CompanyDatasetSummary(BaseModel):
    id: str
    name: str
    prefix: str
    priority: int
    anagrafica_filename: str = ""
    info_filename: str = ""
    materials_count: int = 0
    info_records_count: int = 0
    orphan_info_count: int = 0
    detected_prefixes: dict[str, int] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)


class LocalAIConfig(BaseModel):
    enabled: bool = False
    provider: Literal["ollama", "openai_compatible"] = "ollama"
    base_url: str = "http://localhost:11434"
    model: str = "qwen2.5:7b"
    strict_local_only: bool = True
    temperature: float = 0.0
    timeout_seconds: int = 90
    max_pairs: int = 200


class AnalysisConfig(BaseModel):
    priority_order: list[str] = Field(default_factory=lambda: ["A.", "11", "I", "W"])
    enable_math_supplier: bool = True
    enable_same_code_no_prefix: bool = False
    enable_technical_matching: bool = True
    technical_threshold: float = 78.0
    supplier_code_mismatch_mode: Literal[
        "block_same_supplier",
        "block_any_diff_code",
        "warn_only",
    ] = "block_same_supplier"
    auto_approve_math: bool = True
    include_within_same_company: bool = True
    include_orphan_info_records: bool = True
    filter_categories: list[str] = Field(default_factory=list)
    filter_gruppo_merci: list[str] = Field(default_factory=list)
    run_local_ai: bool = False
    local_ai: LocalAIConfig = Field(default_factory=LocalAIConfig)


class PairMatch(BaseModel):
    uid_a: str
    uid_b: str
    match_type: Literal["math_supplier", "same_code_no_prefix", "technical_semantic", "ai_verified"]
    score: float
    reasons: list[str] = Field(default_factory=list)
    conflicts: list[str] = Field(default_factory=list)
    ai_verdict: Optional[bool] = None
    ai_confidence: Optional[int] = None
    ai_reason: Optional[str] = None
    ai_differences: Optional[str] = None


class DuplicateCluster(BaseModel):
    cluster_id: str
    status: Literal["auto_approved", "approved", "pending_review", "rejected"] = "pending_review"
    match_level: Literal["math_certainty", "ai_confirmed", "technical_high", "technical_review"] = "technical_review"
    confidence: float = 0.0
    category_id: str = "altro"
    category_label: str = "Altro / Generico"
    master_uid: str
    member_uids: list[str]
    manual_master_override: bool = False
    pair_matches: list[PairMatch] = Field(default_factory=list)
    summary_reason: str = ""
    ai_checked: bool = False
    ai_summary: Optional[str] = None


class ClusterDecisionRequest(BaseModel):
    status: Optional[Literal["approved", "pending_review", "rejected"]] = None
    master_uid: Optional[str] = None
    remove_member_uid: Optional[str] = None


class BulkDecisionRequest(BaseModel):
    action: Literal["approve_math", "approve_high_confidence", "approve_ai_confirmed", "reset_pending"]
    min_confidence: float = 88.0


class CompanyUpdateRequest(BaseModel):
    name: Optional[str] = None
    prefix: Optional[str] = None
    priority: Optional[int] = None


class PriorityOrderRequest(BaseModel):
    priority_order: list[str]


class AITestRequest(BaseModel):
    provider: Literal["ollama", "openai_compatible"] = "ollama"
    base_url: str = "http://localhost:11434"
    model: str = ""
    strict_local_only: bool = True


class PortableSetupRequest(BaseModel):
    model_id: str = "qwen2.5-3b"
    download_engine: bool = True
    download_model: bool = True


class PortableImportRequest(BaseModel):
    source_path: str
    kind: Literal["model", "engine"] = "model"


class PortableStartRequest(BaseModel):
    model_filename: str = ""


class PortableSelfTestRequest(BaseModel):
    provider: Literal["ollama", "openai_compatible"] = "openai_compatible"
    base_url: str = "http://127.0.0.1:1234/v1"
    model: str = ""
    strict_local_only: bool = True

