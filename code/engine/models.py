"""Validated Pydantic models for Phase 3 Analytics Engine outputs."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

MetricStatus = Literal["confirmed", "pending", "unavailable", "partial_window", "projected"]


class MetricResult(BaseModel):
    """Structured primary or derived metric result with provenance."""

    name: str
    value: float | None = None
    unit: str
    status: MetricStatus
    settles_on: date | None = None
    window_days: int | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    notes: str | None = None


class SecondaryConstraintResult(BaseModel):
    """Secondary metric value and deterministic threshold validation result."""

    metric_name: str
    value_pct: float | None = None
    unit: str = "percent"
    status: MetricStatus
    operator: Literal["<=", ">="]
    limit_pct: float
    meets_limit: bool | None = None
    numerator: int | None = None
    denominator: int | None = None
    window_days: int | None = None
    settles_on: date | None = None
    max_tolerable_numerator: int | None = None
    min_required_numerator: int | None = None
    gap_pct_points: float | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    reason: str = ""


class DeliveryMetrics(BaseModel):
    """Per-delivery metric calculations strictly grounded in retrieved records."""

    delivery_id: str
    scope_id: str
    ad_id: str
    delivery_date: date
    impressions: int
    clicks: int
    interactions: int | None = None
    video_starts: int | None = None
    spend_usd: float
    ctr_pct: float | None = None
    cpc_usd: float | None = None
    cpm_usd: float | None = None
    interaction_rate_pct: float | None = None
    funnel_events: dict[str, int | None] = Field(default_factory=dict)
    qualifying_outcomes: int | None = None
    conversion_rate_pct: float | None = None
    cost_per_outcome_usd: float | None = None
    outcome_status: MetricStatus
    outcome_settles_on: date | None = None
    measurement_definition: str | None = None
    secondary: SecondaryConstraintResult
    evidence_ids: list[str] = Field(default_factory=list)


class AdScopeAnalytics(BaseModel):
    """Pooled analytics for an (ad_id, scope_id) pair within a case."""

    case_id: str
    ad_id: str
    scope_id: str
    ad_source: Literal["campaign", "peer"]
    scope_eligible: bool
    delivery_ids: list[str] = Field(default_factory=list)
    reporting_window_start: date | None = None
    reporting_window_end: date | None = None
    secondary_window_days: int | None = None
    impressions: int = 0
    clicks: int = 0
    spend_usd: float = 0.0
    ctr_pct: float | None = None
    cpc_usd: float | None = None
    cpm_usd: float | None = None
    qualifying_outcomes: int | None = None
    conversion_rate_pct: float | None = None
    observed_cpo_usd: float | None = None
    unit_contribution_usd: float | None = None
    incentive_cost_usd: float = 0.0
    projected_outcomes: int | None = None
    projected_net_value_usd: float | None = None
    net_value_per_ad_dollar: float | None = None
    primary_metric: MetricResult
    secondary_constraint: SecondaryConstraintResult
    deliveries: list[DeliveryMetrics] = Field(default_factory=list)
    data_completeness: Literal["complete", "pending", "partial", "missing"]
    incompatible_window_warning: str | None = None
    eligible_for_funding: bool = False
    ineligibility_reasons: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)


class ABComparisonArmSummary(BaseModel):
    """Aggregated metrics for one arm of a completed A/B comparison."""

    arm_id: str
    delivery_ids: list[str]
    ad_ids: list[str]
    scope_ids: list[str]
    spend_usd: float
    impressions: int
    clicks: int
    ctr_pct: float | None = None
    qualifying_outcomes: int | None = None
    primary_metric: MetricResult
    secondary_constraint: SecondaryConstraintResult
    pooled_cleanly: bool = True
    pooling_warning: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)


class ABComparisonSummary(BaseModel):
    """Structured analysis of a completed A/B test available at as_of."""

    comparison_id: str
    reported_on: date
    assignment_method: str
    changed_element: str
    held_fixed: str
    arms: list[ABComparisonArmSummary]
    is_complete: bool
    passing_arm_ids: list[str] = Field(default_factory=list)
    best_passing_arm_id: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)


class VideoSegmentSummary(BaseModel):
    """Engagement rates and formatted timestamps for a video segment."""

    segment_report_id: str
    delivery_id: str
    ad_id: str
    segment_start_ms: int
    segment_end_ms: int
    timestamp_range: str
    playbacks_at_start: int
    playbacks_at_end: int
    retention_pct: float | None = None
    cta_clicks: int | None = None
    cta_per_100_starts: float | None = None
    reported_on: date


class PeerBenchmarkSummary(BaseModel):
    """Peer ad delivery summary with comparability caveats."""

    ad_id: str
    brand: str
    scope_id: str
    delivery_id: str
    delivery_date: date
    spend_usd: float
    impressions: int
    clicks: int
    ctr_pct: float | None = None
    qualifying_outcomes: int | None = None
    cost_per_outcome_usd: float | None = None
    secondary_value_pct: float | None = None
    secondary_window_days: int | None = None
    comparability_notes: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)


class SnapshotRevisionNote(BaseModel):
    """Audit note recording superseded snapshots or future revisions excluded by as_of."""

    record_type: Literal["outcome_report", "secondary_report", "ad_limit"]
    target_id: str
    chosen_id: str
    chosen_date: date
    superseded_ids: list[str] = Field(default_factory=list)


class HistoricalTrendSummary(BaseModel):
    """Cross-delivery trends, completed A/B tests, video segments, and peer benchmarks."""

    completed_ab_tests: list[ABComparisonSummary] = Field(default_factory=list)
    video_segment_insights: list[VideoSegmentSummary] = Field(default_factory=list)
    peer_benchmarks: list[PeerBenchmarkSummary] = Field(default_factory=list)
    snapshot_revisions: list[SnapshotRevisionNote] = Field(default_factory=list)
    ad_performance_spread: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class CaseAnalyticsReport(BaseModel):
    """Complete structured analytics output for a MarketingRequest."""

    case_id: str
    campaign_id: str
    as_of: date
    decision_deadline: date
    objective: Literal["cost_per_outcome", "net_value", "max_confirmed_outcomes"]
    success_event: str
    budget_usd: float
    is_block_reservation_mode: bool = False
    is_full_budget_alternative_mode: bool = False
    ad_scope_analytics: list[AdScopeAnalytics] = Field(default_factory=list)
    ranked_eligible_candidates: list[tuple[str, str]] = Field(default_factory=list)
    historical_summary: HistoricalTrendSummary
    evidence_provenance: dict[str, str] = Field(default_factory=dict)
    data_completeness_summary: dict[str, int] = Field(default_factory=dict)
    validation_issues: list[str] = Field(default_factory=list)

