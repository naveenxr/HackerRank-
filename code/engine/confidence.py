"""Phase 5 Evidence & Confidence Evaluator (observed vs estimated separation)."""

from __future__ import annotations

from pydantic import BaseModel, Field

from agents.models import AgentRecommendationBundle
from engine.candidate_generator import CandidateOpportunity
from engine.models import CaseAnalyticsReport


class EvidenceConfidenceReport(BaseModel):
    """Structured evidence quality assessment without fabricated statistical confidence."""

    case_id: str
    completeness_level: str
    total_impressions: int
    total_clicks: int
    total_qualifying_outcomes: int
    secondary_denominators: list[int] = Field(default_factory=list)
    windows_compatible: bool = True
    snapshot_revisions_count: int = 0
    ab_tests_analyzed: int = 0
    ab_tests_isolating: int = 0
    ab_tests_inconclusive: int = 0
    observed_metrics_labels: list[str] = Field(default_factory=list)
    estimated_metrics_labels: list[str] = Field(default_factory=list)
    uncertainty_factors: list[str] = Field(default_factory=list)


def evaluate_confidence(
    analytics: CaseAnalyticsReport,
    candidates: list[CandidateOpportunity],
    recommendations: AgentRecommendationBundle | None = None,
) -> EvidenceConfidenceReport:
    """Summarize evidence completeness, sample sizes, A/B quality, and observed vs estimated separation."""
    total_imp = sum(a.impressions for a in analytics.ad_scope_analytics)
    total_clicks = sum(a.clicks for a in analytics.ad_scope_analytics)
    total_q = sum(a.qualifying_outcomes or 0 for a in analytics.ad_scope_analytics)
    sec_dens = [
        a.secondary_constraint.denominator
        for a in analytics.ad_scope_analytics
        if a.secondary_constraint.denominator is not None
    ]

    windows_compat = all(a.incompatible_window_warning is None for a in analytics.ad_scope_analytics)
    observed_labels = [
        f"{c.scope_id}/{c.ad_id}: {c.primary_metric.name}={c.primary_metric.value}"
        for c in candidates
        if c.primary_metric.status == "confirmed"
    ]
    estimated_labels = [
        f"{c.scope_id}/{c.ad_id}: {c.primary_metric.name}={c.primary_metric.value} (projected)"
        for c in candidates
        if c.primary_metric.status == "projected"
    ]

    uncertainty: list[str] = []
    for c in candidates:
        if c.status == "insufficient_evidence":
            uncertainty.append(
                f"{c.ad_id} in {c.scope_id} has incomplete reporting ({c.data_completeness})."
            )
    if not windows_compat:
        uncertainty.append("Incompatible reporting windows detected across pooled deliveries.")

    ab_total = len(analytics.historical_summary.completed_ab_tests)
    ab_isolating = 0
    ab_inconclusive = 0
    if recommendations is not None:
        ab_isolating = sum(
            1 for ab in recommendations.comparison_analysis.completed_comparisons if ab.causal_claim_valid
        )
        ab_inconclusive = sum(
            1 for ab in recommendations.comparison_analysis.completed_comparisons if ab.inconclusive
        )
        uncertainty.extend(recommendations.comparison_analysis.causal_warnings)

    pending_or_missing = any(
        a.data_completeness in ("pending", "partial", "missing") for a in analytics.ad_scope_analytics
    )
    if not analytics.ad_scope_analytics:
        level = "missing"
    elif pending_or_missing or not windows_compat:
        level = "partial_or_pending"
    else:
        level = "complete"

    return EvidenceConfidenceReport(
        case_id=analytics.case_id,
        completeness_level=level,
        total_impressions=total_imp,
        total_clicks=total_clicks,
        total_qualifying_outcomes=total_q,
        secondary_denominators=sec_dens,
        windows_compatible=windows_compat,
        snapshot_revisions_count=len(analytics.historical_summary.snapshot_revisions),
        ab_tests_analyzed=ab_total,
        ab_tests_isolating=ab_isolating,
        ab_tests_inconclusive=ab_inconclusive,
        observed_metrics_labels=observed_labels,
        estimated_metrics_labels=estimated_labels,
        uncertainty_factors=sorted(set(uncertainty)),
    )

