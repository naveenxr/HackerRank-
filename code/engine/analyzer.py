"""Top-level Phase 3 analytics coordinator integrating metrics, constraints, and history."""

from __future__ import annotations

from collections import Counter

from campaigniq.models import CaseEvidenceBundle
from engine.historical_analyzer import analyze_history
from engine.models import CaseAnalyticsReport
from engine.objective_analyzer import analyze_objectives


def analyze_case(bundle: CaseEvidenceBundle) -> CaseAnalyticsReport:
    """Transform a retrieved CaseEvidenceBundle into a validated CaseAnalyticsReport."""
    ad_scope_analytics, ranked, is_block, is_full_budget = analyze_objectives(bundle)
    historical_summary, provenance, issues = analyze_history(bundle)

    for item in ad_scope_analytics:
        if item.incompatible_window_warning:
            issues.append(
                f"Incompatible reporting window for ({item.scope_id}, {item.ad_id}): "
                f"{item.incompatible_window_warning}"
            )

    completeness_counts = dict(Counter(item.data_completeness for item in ad_scope_analytics))

    return CaseAnalyticsReport(
        case_id=bundle.request.case_id,
        campaign_id=bundle.request.campaign_id,
        as_of=bundle.request.as_of,
        decision_deadline=bundle.request.decision_deadline,
        objective=bundle.request.objective,
        success_event=bundle.request.success_event,
        budget_usd=bundle.request.budget_usd,
        is_block_reservation_mode=is_block,
        is_full_budget_alternative_mode=is_full_budget,
        ad_scope_analytics=ad_scope_analytics,
        ranked_eligible_candidates=ranked,
        historical_summary=historical_summary,
        evidence_provenance=provenance,
        data_completeness_summary=completeness_counts,
        validation_issues=issues,
    )

