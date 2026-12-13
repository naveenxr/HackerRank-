"""Phase 5 Allocation Explainer and Test Feasibility Calculator."""

from __future__ import annotations

import re
from datetime import timedelta

from pydantic import BaseModel, Field

from agents.models import AgentRecommendationBundle
from campaigniq.models import CaseEvidenceBundle
from engine.budget_validator import AllocationDecision
from engine.candidate_generator import CandidateOpportunity
from engine.models import CaseAnalyticsReport


class TestFeasibility(BaseModel):
    """Budget and deadline feasibility for a proposed follow-up A/B test."""

    estimated_cost_usd: float | None = None
    available_for_test_usd: float
    fits_budget: bool | None = None
    fits_deadline: bool | None = None
    timing_note: str = ""


class AllocationExplanation(BaseModel):
    """Human-readable, evidence-cited explanation of funded, zero-funded, and unallocated budget."""

    per_allocation_reasons: list[str] = Field(default_factory=list)
    zero_funded_reasons: list[str] = Field(default_factory=list)
    unallocated_reason: str = ""
    test_feasibility: TestFeasibility | None = None
    summary_rationale: str = ""


def _parse_test_timing(question: str, analytics: CaseAnalyticsReport) -> tuple[int | None, int | None]:
    """Extract (required_days, deadline_days) if the question specifies test turnaround timing."""
    q = question.lower()
    req_days = None
    dl_days = None

    m_del = re.search(r"(\d+)\s*-?\s*day\s+(?:delivery|flight|run)", q)
    m_rep = re.search(r"(\d+)\s*-?\s*day\s+(?:reporting|review|measurement|window)", q)
    if m_del or m_rep:
        d1 = int(m_del.group(1)) if m_del else 0
        d2 = int(m_rep.group(1)) if m_rep else 0
        if d2 == 0 and analytics.ad_scope_analytics:
            win = analytics.ad_scope_analytics[0].secondary_window_days
            d2 = win or 0
        req_days = d1 + d2

    m_dl = re.search(r"(?:within|in|before)\s+(\d+)\s+days", q)
    if m_dl:
        dl_days = int(m_dl.group(1))
    return req_days, dl_days


def build_allocation_explanation(
    allocations: list[AllocationDecision],
    unallocated_budget_usd: float,
    bundle: CaseEvidenceBundle,
    analytics: CaseAnalyticsReport,
    candidates: list[CandidateOpportunity],
    recommendations: AgentRecommendationBundle | None = None,
) -> AllocationExplanation:
    """Explain every funded placement, excluded candidate, unallocated balance, and test feasibility."""
    cand_map = {(c.scope_id, c.ad_id): c for c in candidates}
    funded_keys = {(a.scope_id, a.ad_variant_id) for a in allocations}

    per_alloc: list[str] = []
    for a in allocations:
        c = cand_map[(a.scope_id, a.ad_variant_id)]
        p_val = c.primary_metric.value
        s_val = c.secondary_constraint.value_pct
        per_alloc.append(
            f"Funded {a.ad_variant_id} in {a.scope_id} ({c.placement}) with ${a.allocation_usd:g}: "
            f"{c.primary_metric.name}={p_val} ({c.primary_metric.status}), "
            f"{c.secondary_constraint.metric_name}={s_val}% "
            f"({c.secondary_constraint.operator} {c.secondary_constraint.limit_pct:g}% passed), "
            f"cap=${c.max_eligible_spend_usd:g}. Evidence: {', '.join(c.evidence_ids)}."
        )

    zero_reasons: list[str] = []
    for c in candidates:
        if (c.scope_id, c.ad_id) not in funded_keys:
            if c.rejection_reasons:
                zero_reasons.append(f"{c.ad_id} in {c.scope_id}: {'; '.join(c.rejection_reasons)}")
            else:
                zero_reasons.append(
                    f"{c.ad_id} in {c.scope_id}: ranked below funded alternatives or scope/budget filled."
                )

    if unallocated_budget_usd == 0:
        unalloc_reason = "Entire request budget allocated to eligible top-performing placements."
    elif not allocations:
        unalloc_reason = (
            f"Left all ${unallocated_budget_usd:g} unallocated because no candidate satisfied "
            "eligibility, confirmed reporting, and secondary limit constraints."
        )
    else:
        unalloc_reason = (
            f"Left ${unallocated_budget_usd:g} unallocated after reaching eligible scope/ad spend caps "
            "or reserving indivisible block boundaries."
        )

    test_feasibility: TestFeasibility | None = None
    if recommendations and recommendations.comparison_analysis.proposed_experiments:
        prop = recommendations.comparison_analysis.proposed_experiments[0]
        est_cost = prop.estimated_cost_usd
        fits_budget = (unallocated_budget_usd >= est_cost) if est_cost is not None else None
        req_days, dl_days = _parse_test_timing(bundle.request.question, analytics)
        fits_deadline = None
        timing_note = ""
        if recommendations.request_understanding.test_result_deadline is not None and req_days is not None:
            settle_dt = bundle.request.as_of + timedelta(days=req_days)
            fits_deadline = settle_dt <= recommendations.request_understanding.test_result_deadline
            timing_note = (
                f"Estimated settlement {settle_dt.isoformat()} vs deadline "
                f"{recommendations.request_understanding.test_result_deadline.isoformat()}."
            )
        elif req_days is not None and dl_days is not None:
            fits_deadline = req_days <= dl_days
            timing_note = f"Needs {req_days} days vs {dl_days}-day window."

        if est_cost is not None or fits_deadline is not None:
            test_feasibility = TestFeasibility(
                estimated_cost_usd=est_cost,
                available_for_test_usd=unallocated_budget_usd,
                fits_budget=fits_budget,
                fits_deadline=fits_deadline,
                timing_note=timing_note,
            )

    if per_alloc:
        summary = " ".join(per_alloc[:2])
        if unallocated_budget_usd > 0:
            summary += f" {unalloc_reason}"
    else:
        summary = unalloc_reason

    return AllocationExplanation(
        per_allocation_reasons=per_alloc,
        zero_funded_reasons=zero_reasons,
        unallocated_reason=unalloc_reason,
        test_feasibility=test_feasibility,
        summary_rationale=summary,
    )

