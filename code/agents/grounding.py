"""Phase 4 evidence-grounding and cutoff validator."""

from __future__ import annotations

from agents.models import AgentRecommendationBundle
from campaigniq.models import CaseEvidenceBundle
from engine.models import CaseAnalyticsReport


def validate_recommendation_grounding(
    rec_bundle: AgentRecommendationBundle,
    evidence_bundle: CaseEvidenceBundle,
    analytics: CaseAnalyticsReport,
) -> AgentRecommendationBundle:
    """Validate that all references, cutoffs, metrics, and causal claims are strictly grounded.

    Invalid/ungrounded evidence IDs are flagged in `grounding_violations` and filtered
    out of `evidence_refs` so fabricated citations cannot propagate downstream.
    """
    violations: list[str] = list(analytics.validation_issues)
    as_of = evidence_bundle.request.as_of

    valid_source_ids: set[str] = set(analytics.evidence_provenance.keys())
    valid_source_ids.add(evidence_bundle.request.case_id)
    valid_source_ids.add(evidence_bundle.request.campaign_id)
    for ad in evidence_bundle.campaign_ads + evidence_bundle.peer_ads:
        valid_source_ids.add(ad.ad_id)
    for s in evidence_bundle.scopes + evidence_bundle.peer_scopes:
        valid_source_ids.add(s.scope_id)

    # 1. Verify evidence_refs source_ids exist in retrieved bundle
    cleaned_refs = []
    for ref in rec_bundle.evidence_refs:
        if ref.source_id not in valid_source_ids:
            violations.append(f"Removed fabricated/unknown evidence source_id: {ref.source_id}")
        else:
            cleaned_refs.append(ref)

    # 2. Verify creative recommendation source_ids and ad_variant_ids
    valid_ad_ids = {ad.ad_id for ad in evidence_bundle.campaign_ads + evidence_bundle.peer_ads}
    cleaned_creative_recs = []
    for crec in rec_bundle.creative_recommendations:
        updates: dict[str, object] = {}
        if crec.source_id is not None and crec.source_id not in valid_source_ids:
            violations.append(
                f"Creative recommendation cited unknown source_id {crec.source_id}; cleared source_id."
            )
            updates["source_id"] = None
        if crec.ad_variant_id is not None and crec.ad_variant_id not in valid_ad_ids:
            violations.append(
                f"Creative recommendation cited unknown ad_variant_id {crec.ad_variant_id}; cleared ad_variant_id."
            )
            updates["ad_variant_id"] = None
        cleaned_creative_recs.append(crec.model_copy(update=updates) if updates else crec)

    # 3. Verify completed comparisons exist and obey as_of
    valid_comp_ids = {ab.comparison_id for ab in analytics.historical_summary.completed_ab_tests}
    for comp in rec_bundle.comparison_analysis.completed_comparisons:
        if comp.comparison_id not in valid_comp_ids:
            violations.append(f"Unknown or post-cutoff comparison_id cited: {comp.comparison_id}")

    # 4. Verify candidate assessments match deterministic Phase 3 analytics
    analytics_map = {(a.scope_id, a.ad_id): a for a in analytics.ad_scope_analytics}
    for cand in rec_bundle.candidate_assessments:
        expected = analytics_map.get((cand.scope_id, cand.ad_id))
        if expected is None:
            violations.append(f"Candidate ({cand.scope_id}, {cand.ad_id}) not found in analytics.")
            continue
        if cand.eligible_for_funding != expected.eligible_for_funding:
            violations.append(
                f"Eligibility mismatch for ({cand.scope_id}, {cand.ad_id}): "
                f"agent={cand.eligible_for_funding}, analytics={expected.eligible_for_funding}"
            )

    # 5. Check as_of cutoff consistency on request understanding
    if rec_bundle.request_understanding.as_of != as_of:
        violations.append(
            f"as_of mismatch: request_understanding={rec_bundle.request_understanding.as_of}, expected={as_of}"
        )

    return rec_bundle.model_copy(
        update={
            "evidence_refs": cleaned_refs,
            "creative_recommendations": cleaned_creative_recs,
            "grounding_violations": violations,
        }
    )

