"""Pydantic domain models for CampaignIQ AI retrieval and planning."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field


class MarketingRequest(BaseModel):
    """Single row from marketing_requests.csv or sample_marketing_requests.csv."""

    case_id: str
    campaign_id: str
    question: str
    as_of: date
    decision_deadline: date
    budget_usd: float
    objective: Literal["cost_per_outcome", "net_value", "max_confirmed_outcomes"]
    success_event: str
    outcome_value_usd: float | None = None
    incentive_cost_usd: float | None = None
    secondary_metric: str
    secondary_operator: Literal["<=", ">="]
    secondary_limit_pct: float


class CampaignBrief(BaseModel):
    """Parsed campaign brief markdown from dataset/campaign_briefs/."""

    campaign_id: str
    title: str
    file_path: Path
    summary: str = ""
    primary_metric_desc: str = ""
    qualifying_outcome_desc: str = ""
    total_budget_usd: float | None = None
    testing_allowance_usd: float | None = None
    decision_deadline_desc: str = ""
    raw_text: str


class AdCreative(BaseModel):
    """Row from ads.sqlite with resolved local media asset paths."""

    ad_id: str
    campaign_id: str
    ad_copy: str | None = None
    cta: str | None = None
    raw_media_path: str = ""
    media_paths: list[Path] = Field(default_factory=list)
    media_type: Literal["none", "image", "carousel", "video"] = "none"
    ad_source: Literal["campaign", "peer"]
    brand: str


class CaseScope(BaseModel):
    """Row from case_scopes.sqlite."""

    scope_id: str
    case_id: str | None = None
    country: str
    region: str | None = None
    audience: str
    platform: str
    channel: str
    device: str | None = None
    os: str | None = None
    language: str | None = None
    age_band: str | None = None
    eligible: int | None = None
    max_spend_usd: float | None = None


class AdLimit(BaseModel):
    """Row from ad_limits.sqlite."""

    limit_id: str
    scope_id: str
    ad_id: str
    max_spend_usd: float | None = None
    remaining_capacity: int | None = None
    effective_on: date
    reported_on: date
    reason: str


class DeliveryRecord(BaseModel):
    """Row from delivery_report.sqlite."""

    delivery_id: str
    scope_id: str
    delivery_date: date
    impressions: int
    clicks: int
    interactions: int | None = None
    video_starts: int | None = None
    spend_usd: float
    ad_id: str


class OutcomeReport(BaseModel):
    """Row from outcome_reports.sqlite."""

    report_id: str
    delivery_id: str
    event: str
    stage: Literal["funnel", "outcome"]
    count: int | None = None
    reported_on: date
    settles_on: date | None = None
    measurement_definition: str | None = None


class SecondaryReport(BaseModel):
    """Row from secondary_reports.sqlite."""

    report_id: str
    delivery_id: str
    metric: str
    numerator: int | None = None
    denominator: int | None = None
    window_days: int
    reported_on: date
    settles_on: date | None = None


class ABTestArmRow(BaseModel):
    """Row from ab_tests.sqlite."""

    comparison_id: str
    arm_id: str
    delivery_id: str
    assignment_method: str
    changed_element: str
    held_fixed: str
    reported_on: date


class VideoSegmentMetric(BaseModel):
    """Row from video_segment_metrics.sqlite."""

    segment_report_id: str
    delivery_id: str
    segment_start_ms: int
    segment_end_ms: int
    playbacks_at_start: int
    playbacks_at_end: int
    cta_clicks: int | None = None
    reported_on: date


class CaseEvidenceBundle(BaseModel):
    """Complete cutoff-filtered evidence bundle retrieved for a MarketingRequest."""

    request: MarketingRequest
    brief: CampaignBrief
    campaign_ads: list[AdCreative]
    peer_ads: list[AdCreative]
    scopes: list[CaseScope]
    peer_scopes: list[CaseScope]
    ad_limits_latest: dict[tuple[str, str], AdLimit]
    ad_limits_history: list[AdLimit]
    deliveries: list[DeliveryRecord]
    peer_deliveries: list[DeliveryRecord]
    outcome_reports_latest: dict[tuple[str, str], OutcomeReport]
    outcome_reports_history: list[OutcomeReport]
    secondary_reports_latest: dict[tuple[str, str], SecondaryReport]
    secondary_reports_history: list[SecondaryReport]
    ab_test_rows: list[ABTestArmRow]
    video_segments: list[VideoSegmentMetric]

