"""Pydantic models for Phase 4 AI agents, multimodal inspection, and token tracking."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from engine.models import MetricStatus


class TokenUsageRecord(BaseModel):
    """Single LLM API call telemetry record."""

    provider: str
    model: str
    agent_name: str
    case_id: str
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0
    success: bool = True
    is_retry: bool = False
    error: str | None = None


class UsageTracker(BaseModel):
    """Thread-safe accumulator for actual LLM calls, token counts, retries, and errors."""

    records: list[TokenUsageRecord] = Field(default_factory=list)

    def add(self, record: TokenUsageRecord) -> None:
        self.records.append(record)

    @property
    def total_calls(self) -> int:
        return len(self.records)

    @property
    def failed_calls(self) -> int:
        return sum(1 for r in self.records if not r.success)

    @property
    def retry_count(self) -> int:
        return sum(1 for r in self.records if r.is_retry)

    @property
    def http_429_count(self) -> int:
        return sum(1 for r in self.records if r.error and "429" in r.error)

    @property
    def http_503_count(self) -> int:
        return sum(1 for r in self.records if r.error and "503" in r.error)

    @property
    def total_input_tokens(self) -> int:
        return sum(r.input_tokens for r in self.records)

    @property
    def total_output_tokens(self) -> int:
        return sum(r.output_tokens for r in self.records)

    @property
    def total_tokens(self) -> int:
        return sum(r.total_tokens for r in self.records)

    @property
    def total_cost_usd(self) -> float:
        return round(sum(r.estimated_cost_usd for r in self.records), 6)


class ModelAvailabilityStatus(BaseModel):
    """Result of checking Gemini API connectivity and model capabilities."""

    available: bool
    provider: str
    model: str
    supports_text: bool = False
    supports_images: bool = False
    error: str | None = None


class RequestUnderstanding(BaseModel):
    """Structured interpretation of a client MarketingRequest and CampaignBrief."""

    case_id: str
    objective: Literal["cost_per_outcome", "net_value", "max_confirmed_outcomes"]
    primary_metric_name: str
    qualifying_outcome: str
    secondary_metric_name: str
    secondary_operator: Literal["<=", ">="]
    secondary_limit_pct: float
    budget_usd: float
    budget_instructions: str = ""
    as_of: date
    decision_deadline: date
    test_budget_per_arm_usd: float | None = None
    test_one_time_fee_usd: float | None = None
    test_result_deadline: date | None = None
    asks_for_creative_edit: bool = False
    asks_for_new_creative: bool = False
    asks_for_ab_analysis: bool = False
    asks_for_proposed_test: bool = False
    ambiguities: list[str] = Field(default_factory=list)
    used_llm: bool = False


class SemanticConstraintAnalysis(BaseModel):
    """Semantic interpretation of ad_limits, measurement definitions, and question rules."""

    case_id: str
    signed_contribution_terms: dict[str, float] = Field(default_factory=dict)
    per_ad_restrictions: list[str] = Field(default_factory=list)
    spending_conditions: list[str] = Field(default_factory=list)
    reporting_window_notes: list[str] = Field(default_factory=list)
    exclusions: list[str] = Field(default_factory=list)
    is_indivisible_block: bool = False
    is_full_budget_alternative: bool = False
    at_most_one_option: bool = False
    ambiguities: list[str] = Field(default_factory=list)
    requires_manual_review: bool = False
    evidence_ids: list[str] = Field(default_factory=list)
    used_llm: bool = False


class ImageInspectionResult(BaseModel):
    """Inspection result for a static or carousel ad image."""

    ad_id: str
    media_path: str
    width: int
    height: int
    image_format: str
    visual_elements: list[str] = Field(default_factory=list)
    readable_text: list[str] = Field(default_factory=list)
    cta_detected: str | None = None
    visual_hierarchy: str = ""
    potential_improvements: list[str] = Field(default_factory=list)
    inspected_with_llm: bool = False
    inspection_note: str = ""
    evidence_ids: list[str] = Field(default_factory=list)


class ExtractedFrameInfo(BaseModel):
    """Metadata for a frame extracted from an ad video via FFmpeg."""

    timestamp_sec: float
    timestamp_label: str
    segment_report_id: str | None = None
    frame_path: str


class VideoInspectionResult(BaseModel):
    """Inspection result combining FFmpeg frames and video_segment_metrics."""

    ad_id: str
    media_path: str
    duration_sec: float | None = None
    extracted_frames: list[ExtractedFrameInfo] = Field(default_factory=list)
    opening_observation: str = ""
    middle_observation: str = ""
    cta_segment_observation: str = ""
    segment_engagement_comparison: str = ""
    recommended_edits: list[str] = Field(default_factory=list)
    inspected_with_llm: bool = False
    inspection_note: str = ""
    evidence_ids: list[str] = Field(default_factory=list)


class CreativeRecommendationDraft(BaseModel):
    """Evidence-grounded creative edit, keep, or new-brief proposal."""

    ad_variant_id: str | None = None
    element: str
    reference: str | None = None
    proposed_change: str
    reason: str = ""
    source_id: str | None = None


class CreativeInspectionReport(BaseModel):
    """Combined image, video, and copy inspection report for a case."""

    case_id: str
    image_inspections: list[ImageInspectionResult] = Field(default_factory=list)
    video_inspections: list[VideoInspectionResult] = Field(default_factory=list)
    missing_or_empty_media_ads: list[str] = Field(default_factory=list)
    text_comparisons: list[str] = Field(default_factory=list)
    creative_recommendations: list[CreativeRecommendationDraft] = Field(default_factory=list)
    cache_hits: int = 0
    cache_misses: int = 0
    evidence_ids: list[str] = Field(default_factory=list)


class ABComparisonFinding(BaseModel):
    """Analyzed completed A/B test with causal validity assessment."""

    comparison_id: str
    arms: list[str]
    varied: list[str]
    held_fixed: list[str]
    finding: str
    causal_claim_valid: bool
    inconclusive: bool
    incompatible_windows: bool = False
    evidence_ids: list[str] = Field(default_factory=list)


class ProposedExperimentDesign(BaseModel):
    """Follow-up A/B test design grounded in observed gaps or creative hypotheses."""

    arms: list[str]
    varied: list[str]
    held_fixed: list[str]
    decision_rule: str
    estimated_cost_usd: float | None = None
    rationale: str = ""
    evidence_ids: list[str] = Field(default_factory=list)


class ComparisonAnalysisReport(BaseModel):
    """Completed A/B findings, causal warnings, and proposed future experiments."""

    case_id: str
    completed_comparisons: list[ABComparisonFinding] = Field(default_factory=list)
    proposed_experiments: list[ProposedExperimentDesign] = Field(default_factory=list)
    causal_warnings: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)


class CandidateAssessment(BaseModel):
    """Summary of one (ad_id, scope_id) candidate's observed performance and eligibility."""

    ad_id: str
    scope_id: str
    eligible_scope: bool
    primary_status: MetricStatus
    primary_value: float | None = None
    secondary_status: MetricStatus
    secondary_value_pct: float | None = None
    secondary_meets_limit: bool | None = None
    eligible_for_funding: bool
    notes: str = ""


class EvidenceReference(BaseModel):
    """Cited evidence source ID and what claim it supports."""

    source_id: str
    detail: str


class AgentRecommendationBundle(BaseModel):
    """Full Phase 4 recommendation package prior to Phase 5 budget optimization."""

    case_id: str
    request_understanding: RequestUnderstanding
    semantic_constraints: SemanticConstraintAnalysis
    creative_inspection: CreativeInspectionReport
    comparison_analysis: ComparisonAnalysisReport
    candidate_assessments: list[CandidateAssessment] = Field(default_factory=list)
    creative_recommendations: list[CreativeRecommendationDraft] = Field(default_factory=list)
    proposed_experiments: list[ProposedExperimentDesign] = Field(default_factory=list)
    evidence_refs: list[EvidenceReference] = Field(default_factory=list)
    confidence: Literal["high", "medium", "low"] = "medium"
    uncertainty_notes: list[str] = Field(default_factory=list)
    reasoning: str = ""
    grounding_violations: list[str] = Field(default_factory=list)
    token_usage: list[TokenUsageRecord] = Field(default_factory=list)

