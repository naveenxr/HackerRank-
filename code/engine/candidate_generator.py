"""Phase 5 Candidate Generation for eligible ad-placement combinations."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from agents.models import (
    ABComparisonFinding,
    AgentRecommendationBundle,
    CreativeRecommendationDraft,
)
from campaigniq.models import CaseEvidenceBundle, CaseScope
from engine.models import (
    AdScopeAnalytics,
    CaseAnalyticsReport,
    MetricResult,
    SecondaryConstraintResult,
)


class CandidateOpportunity(BaseModel):
    """Structured ad-placement candidate with hard constraints and evidence completeness."""

    ad_id: str
    campaign_id: str
    scope_id: str
    placement: str
    scope_details: CaseScope
    primary_metric: MetricResult
    secondary_constraint: SecondaryConstraintResult
    spend_usd: float
    qualifying_outcomes: int | None = None
    observed_cpo_usd: float | None = None
    projected_outcomes: int | None = None
    projected_net_value_usd: float | None = None
    net_value_per_ad_dollar: float | None = None
    unit_contribution_usd: float | None = None
    incentive_cost_usd: float = 0.0
    delivery_ids: list[str] = Field(default_factory=list)
    creative_recommendations: list[CreativeRecommendationDraft] = Field(default_factory=list)
    ab_test_findings: list[ABComparisonFinding] = Field(default_factory=list)
    scope_max_spend_usd: float | None = None
    ad_limit_max_spend_usd: float | None = None
    remaining_capacity: int | None = None
    max_eligible_spend_usd: float
    min_block_spend_usd: float | None = None
    is_indivisible: bool = False
    data_completeness: Literal["complete", "pending", "partial", "missing"]
    status: Literal["eligible", "rejected", "insufficient_evidence"]
    rejection_reasons: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)


def _compute_max_eligible_spend(
    analytics_item: AdScopeAnalytics,
    scope: CaseScope,
    bundle: CaseEvidenceBundle,
    is_indivisible: bool,
) -> tuple[float, float | None, float | None, int | None, float | None]:
    """Compute (max_eligible_spend, scope_cap, ad_cap, remaining_cap, min_block_spend)."""
    budget = bundle.request.budget_usd
    scope_cap = scope.max_spend_usd
    lim = bundle.ad_limits_latest.get((scope.scope_id, analytics_item.ad_id))
    ad_cap = lim.max_spend_usd if lim is not None else None
    rem_cap = lim.remaining_capacity if lim is not None else None

    caps = [budget]
    if scope_cap is not None:
        caps.append(scope_cap)
    if ad_cap is not None:
        caps.append(ad_cap)
    if rem_cap is not None:
        if rem_cap <= 0:
            caps.append(0.0)
        elif analytics_item.observed_cpo_usd is not None and analytics_item.observed_cpo_usd > 0:
            caps.append(round(rem_cap * analytics_item.observed_cpo_usd, 2))

    max_spend = max(0.0, round(min(caps), 2))
    min_block: float | None = None
    if is_indivisible:
        if ad_cap is not None:
            min_block = round(ad_cap, 2)
        elif scope_cap is not None:
            min_block = round(scope_cap, 2)
        else:
            min_block = round(budget, 2)
        if min_block > budget or (scope_cap is not None and min_block > scope_cap):
            max_spend = 0.0

    return max_spend, scope_cap, ad_cap, rem_cap, min_block


def generate_candidates(
    bundle: CaseEvidenceBundle,
    analytics: CaseAnalyticsReport,
    recommendations: AgentRecommendationBundle | None = None,
) -> list[CandidateOpportunity]:
    """Build CandidateOpportunity records distinguishing eligible, rejected, and insufficient-evidence pairs."""
    scope_map = {s.scope_id: s for s in bundle.scopes}
    is_indivisible = analytics.is_block_reservation_mode or analytics.is_full_budget_alternative_mode
    if recommendations is not None:
        is_indivisible = (
            is_indivisible
            or recommendations.semantic_constraints.is_indivisible_block
            or recommendations.semantic_constraints.is_full_budget_alternative
        )

    crec_by_ad: dict[str, list[CreativeRecommendationDraft]] = {}
    ab_by_del: dict[str, list[ABComparisonFinding]] = {}
    if recommendations is not None:
        for cr in recommendations.creative_recommendations:
            if cr.ad_variant_id:
                crec_by_ad.setdefault(cr.ad_variant_id, []).append(cr)
        ab_del_lookup = {ab.comparison_id: ab.arms for ab in analytics.historical_summary.completed_ab_tests}
        for comp in recommendations.comparison_analysis.completed_comparisons:
            for arm in ab_del_lookup.get(comp.comparison_id, []):
                for did in arm.delivery_ids:
                    ab_by_del.setdefault(did, []).append(comp)

    candidates: list[CandidateOpportunity] = []
    for item in analytics.ad_scope_analytics:
        scope = scope_map[item.scope_id]
        placement = f"{scope.platform}/{scope.channel} ({scope.country}" + (
            f" - {scope.region})" if scope.region else ")"
        )
        max_spend, scope_cap, ad_cap, rem_cap, min_block = _compute_max_eligible_spend(
            item, scope, bundle, is_indivisible
        )

        # Distinguish hard rejections from insufficient/pending evidence
        reasons = list(item.ineligibility_reasons)
        if max_spend <= 0 and not any("cap" in r.lower() or "0" in r for r in reasons):
            reasons.append("Maximum eligible spend is $0.")

        has_hard_rejection = (
            not item.scope_eligible
            or item.ad_source != "campaign"
            or (scope_cap is not None and scope_cap <= 0)
            or (ad_cap is not None and ad_cap <= 0)
            or (rem_cap is not None and rem_cap <= 0)
            or (item.secondary_constraint.status == "confirmed" and item.secondary_constraint.meets_limit is False)
            or (is_indivisible and min_block is not None and min_block > bundle.request.budget_usd)
            or (
                bundle.request.objective == "net_value"
                and (
                    (analytics.is_full_budget_alternative_mode and (item.projected_net_value_usd or 0.0) <= 0)
                    or (not analytics.is_full_budget_alternative_mode and item.net_value_per_ad_dollar is not None and item.net_value_per_ad_dollar <= 0)
                )
            )
        )
        has_insufficient = (
            item.primary_metric.status in ("pending", "unavailable", "partial_window")
            or item.secondary_constraint.status in ("pending", "unavailable", "partial_window")
            or item.incompatible_window_warning is not None
        )

        if item.eligible_for_funding and max_spend > 0 and not has_hard_rejection and not has_insufficient:
            status: Literal["eligible", "rejected", "insufficient_evidence"] = "eligible"
        elif has_insufficient and not has_hard_rejection:
            status = "insufficient_evidence"
        else:
            status = "rejected"

        matched_abs: list[ABComparisonFinding] = []
        seen_comps: set[str] = set()
        for did in item.delivery_ids:
            for ab in ab_by_del.get(did, []):
                if ab.comparison_id not in seen_comps:
                    seen_comps.add(ab.comparison_id)
                    matched_abs.append(ab)

        candidates.append(
            CandidateOpportunity(
                ad_id=item.ad_id,
                campaign_id=bundle.request.campaign_id,
                scope_id=item.scope_id,
                placement=placement,
                scope_details=scope,
                primary_metric=item.primary_metric,
                secondary_constraint=item.secondary_constraint,
                spend_usd=item.spend_usd,
                qualifying_outcomes=item.qualifying_outcomes,
                observed_cpo_usd=item.observed_cpo_usd,
                projected_outcomes=item.projected_outcomes,
                projected_net_value_usd=item.projected_net_value_usd,
                net_value_per_ad_dollar=item.net_value_per_ad_dollar,
                unit_contribution_usd=item.unit_contribution_usd,
                incentive_cost_usd=item.incentive_cost_usd,
                delivery_ids=item.delivery_ids,
                creative_recommendations=crec_by_ad.get(item.ad_id, []),
                ab_test_findings=matched_abs,
                scope_max_spend_usd=scope_cap,
                ad_limit_max_spend_usd=ad_cap,
                remaining_capacity=rem_cap,
                max_eligible_spend_usd=max_spend,
                min_block_spend_usd=min_block,
                is_indivisible=is_indivisible,
                data_completeness=item.data_completeness,
                status=status,
                rejection_reasons=reasons,
                evidence_ids=item.evidence_ids,
            )
        )

    return candidates

