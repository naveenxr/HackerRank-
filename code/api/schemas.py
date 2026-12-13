"""Pydantic schemas for CampaignIQ AI FastAPI endpoints."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    status: str
    gemini_api_configured: bool
    gemini_model: str
    scored_requests_count: int
    output_csv_ready: bool
    output_csv_rows: int


class UnsupportedMetricNote(BaseModel):
    metric: str
    status: Literal["unavailable_in_dataset"] = "unavailable_in_dataset"
    reason: str


class CampaignChartPoint(BaseModel):
    campaign_id: str
    brand: str
    title: str
    requests_count: int
    total_request_budget_usd: float
    allocated_budget_usd: float
    unallocated_budget_usd: float
    historical_spend_usd: float
    confirmed_outcomes: int
    avg_cpo_usd: float | None = None


class ObjectiveBreakdownItem(BaseModel):
    objective: str
    cases_count: int
    budget_usd: float
    allocated_usd: float
    unallocated_usd: float


class OverviewResponse(BaseModel):
    total_campaigns: int
    total_scored_requests: int
    total_request_budget_usd: float
    total_allocated_budget_usd: float
    total_unallocated_budget_usd: float
    total_historical_spend_usd: float
    total_confirmed_outcomes: int
    avg_cost_per_outcome_usd: float | None = None
    net_value_cases_count: int
    total_net_value_usd: float | None = None
    unsupported_metrics: list[UnsupportedMetricNote]
    by_campaign: list[CampaignChartPoint]
    by_objective: list[ObjectiveBreakdownItem]


class CampaignSummary(BaseModel):
    campaign_id: str
    brand: str
    title: str
    summary: str
    total_budget_usd: float | None = None
    testing_allowance_usd: float | None = None
    decision_deadline_desc: str
    ads_count: int
    peer_ads_count: int
    requests_count: int
    allocated_budget_usd: float
    unallocated_budget_usd: float


class CreativeAssetSummary(BaseModel):
    ad_id: str
    campaign_id: str
    brand: str
    ad_source: str
    media_type: str
    ad_copy: str | None = None
    cta: str | None = None
    media_urls: list[str] = Field(default_factory=list)
    inspected_with_llm: bool = False
    image_inspections: list[dict[str, Any]] = Field(default_factory=list)
    video_inspections: list[dict[str, Any]] = Field(default_factory=list)


class RequestListItem(BaseModel):
    case_id: str
    campaign_id: str
    brand: str
    as_of: str
    decision_deadline: str
    budget_usd: float
    objective: str
    success_event: str
    secondary_metric: str
    secondary_operator: str
    secondary_limit_pct: float
    question: str
    allocated_usd: float
    unallocated_usd: float


class CampaignDetailResponse(BaseModel):
    campaign: CampaignSummary
    brief_raw: str
    primary_metric_desc: str
    qualifying_outcome_desc: str
    ads: list[CreativeAssetSummary]
    requests: list[RequestListItem]


class CaseAnalysisResponse(BaseModel):
    request: RequestListItem
    brief_title: str
    brief_summary: str
    scopes: list[dict[str, Any]]
    ad_limits: list[dict[str, Any]]
    analytics: dict[str, Any]
    candidates: list[dict[str, Any]]
    confidence: dict[str, Any]
    saved_output: dict[str, Any] | None = None
    recommendation_bundle: dict[str, Any]
    evidence_provenance: dict[str, str]
    trace: dict[str, Any] | None = None


class OptimizeRequest(BaseModel):
    case_id: str
    use_llm: bool = False
    inspect_media: bool = True
    selective_llm: bool = True


class OptimizeJobResponse(BaseModel):
    job_id: str
    case_id: str
    status: Literal["queued", "running", "completed", "failed"]
    use_llm: bool
    inspect_media: bool
    created_at: str
    completed_at: str | None = None
    error: str | None = None
    result: dict[str, Any] | None = None
    output_record: dict[str, Any] | None = None
    csv_download_url: str | None = None


class ReportsSummaryResponse(BaseModel):
    output_csv_exists: bool
    output_csv_rows: int
    evaluation_summary: dict[str, Any]
    usage_summary: dict[str, Any]
    verdict_preview: list[dict[str, str]]

