"""Phase 4/7 Recommendation Agent combining deterministic analytics with selective Option B Gemini reasoning."""

from __future__ import annotations

from pydantic import BaseModel, Field

from agents.comparison_agent import ComparisonAgent
from agents.creative_agent import CreativeAgent
from agents.grounding import validate_recommendation_grounding
from agents.llm_client import LLMClient
from agents.models import (
    AgentRecommendationBundle,
    CandidateAssessment,
    CreativeRecommendationDraft,
    EvidenceReference,
)
from agents.request_agent import RequestAgent
from agents.semantic_analyzer import SemanticConstraintAnalyzer
from campaigniq.models import CaseEvidenceBundle
from engine.models import CaseAnalyticsReport


class _LLMRecommendationSynthesis(BaseModel):
    creative_recommendations: list[CreativeRecommendationDraft] = Field(default_factory=list)
    confidence: str = "medium"
    uncertainty_notes: list[str] = Field(default_factory=list)
    reasoning: str = ""


class RecommendationAgent:
    """Orchestrates Phase 4 reasoning agents on top of Phase 2 retrieval and Phase 3 analytics."""

    def __init__(
        self,
        llm: LLMClient | None = None,
        inspect_media: bool = True,
        selective_llm: bool = True,
    ) -> None:
        self.llm = llm
        self.inspect_media = inspect_media
        self.selective_llm = selective_llm
        self.request_agent = RequestAgent(llm=llm)
        self.semantic_analyzer = SemanticConstraintAnalyzer(llm=llm)
        self.creative_agent = CreativeAgent(llm=llm)
        self.comparison_agent = ComparisonAgent(llm=llm)

    def _needs_llm_reasoning(
        self,
        bundle: CaseEvidenceBundle,
        analytics: CaseAnalyticsReport,
    ) -> bool:
        """Determine whether Option B selective Gemini reasoning/multimodal inspection is warranted."""
        if not self.selective_llm:
            return True
        det_req = RequestAgent(llm=None).run(bundle)
        det_sem = SemanticConstraintAnalyzer(llm=None).run(bundle)
        q_low = bundle.request.question.lower()
        has_peer_ref = "peer" in q_low or any(
            p.brand.lower() in q_low for p in bundle.peer_ads
        )
        return (
            det_req.asks_for_creative_edit
            or det_req.asks_for_new_creative
            or det_req.asks_for_proposed_test
            or bool(bundle.ab_test_rows)
            or bool(bundle.video_segments)
            or has_peer_ref
            or det_sem.requires_manual_review
            or bool(det_req.ambiguities)
            or bool(analytics.validation_issues)
        )

    def run(
        self,
        bundle: CaseEvidenceBundle,
        analytics: CaseAnalyticsReport,
    ) -> AgentRecommendationBundle:
        """Produce a grounded AgentRecommendationBundle using deterministic math + selective LLM reasoning."""
        start_idx = len(self.llm.tracker.records) if self.llm is not None else 0
        use_llm_here = (self.llm is not None) and self._needs_llm_reasoning(bundle, analytics)

        # In selective_llm mode, keep request/semantic deterministic (verified 37/37 & 500/500)
        # and direct LLM calls to multimodal CreativeAgent, ComparisonAgent, and Recommendation synthesis.
        if use_llm_here and not self.selective_llm:
            req_understanding = self.request_agent.run(bundle)
            sem_constraints = self.semantic_analyzer.run(bundle)
        else:
            req_understanding = RequestAgent(llm=None).run(bundle)
            sem_constraints = SemanticConstraintAnalyzer(llm=None).run(bundle)

        if use_llm_here:
            creative_report = self.creative_agent.run(
                bundle, analytics, inspect_media=self.inspect_media
            )
            comp_report = self.comparison_agent.run(
                bundle, analytics, req_understanding, creative_report
            )
        else:
            # Deterministic media metadata & A/B summary without spending LLM calls on pure numeric cases
            det_creative = CreativeAgent(
                llm=None,
                frame_cache_dir=self.creative_agent.frame_cache_dir,
                creative_cache_dir=self.creative_agent.creative_cache_dir,
                ffmpeg_exe=self.creative_agent.ffmpeg_exe,
                enable_cache=self.creative_agent.enable_cache,
            )
            creative_report = det_creative.run(
                bundle, analytics, inspect_media=False
            )
            comp_report = ComparisonAgent(llm=None).run(
                bundle, analytics, req_understanding, creative_report
            )

        assessments: list[CandidateAssessment] = []
        for item in analytics.ad_scope_analytics:
            notes = "; ".join(item.ineligibility_reasons) if item.ineligibility_reasons else "Eligible for funding."
            assessments.append(
                CandidateAssessment(
                    ad_id=item.ad_id,
                    scope_id=item.scope_id,
                    eligible_scope=item.scope_eligible,
                    primary_status=item.primary_metric.status,
                    primary_value=item.primary_metric.value,
                    secondary_status=item.secondary_constraint.status,
                    secondary_value_pct=item.secondary_constraint.value_pct,
                    secondary_meets_limit=item.secondary_constraint.meets_limit,
                    eligible_for_funding=item.eligible_for_funding,
                    notes=notes,
                )
            )

        cited_ids: list[str] = [bundle.request.case_id]
        for item in analytics.ad_scope_analytics:
            cited_ids.append(item.scope_id)
            cited_ids.extend(item.evidence_ids)
        cited_ids.extend(comp_report.evidence_ids)
        cited_ids.extend(creative_report.evidence_ids)

        evidence_refs = [
            EvidenceReference(
                source_id=sid,
                detail=analytics.evidence_provenance[sid],
            )
            for sid in dict.fromkeys(cited_ids)
            if sid in analytics.evidence_provenance
        ]

        creative_recs = list(creative_report.creative_recommendations)
        if (
            not creative_recs
            and (req_understanding.asks_for_creative_edit or req_understanding.asks_for_new_creative)
        ):
            target_ad = (
                analytics.ranked_eligible_candidates[0][1]
                if analytics.ranked_eligible_candidates
                else (bundle.campaign_ads[0].ad_id if bundle.campaign_ads else None)
            )
            if comp_report.causal_warnings and target_ad:
                creative_recs.append(
                    CreativeRecommendationDraft(
                        ad_variant_id=target_ad,
                        element="isolated creative element",
                        proposed_change=(
                            f"Create a matched variant of {target_ad} changing only one visual/creative element "
                            "while keeping copy, audience, placement, and spend fixed."
                        ),
                        reason=comp_report.causal_warnings[0],
                        source_id=comp_report.completed_comparisons[0].comparison_id
                        if comp_report.completed_comparisons
                        else target_ad,
                    )
                )
            elif bundle.peer_ads and target_ad:
                peer = bundle.peer_ads[0]
                creative_recs.append(
                    CreativeRecommendationDraft(
                        ad_variant_id=target_ad,
                        element="approved copy message",
                        proposed_change=(
                            f"Test adapting the approved messaging angle inspired by peer {peer.brand} ({peer.ad_id}) "
                            f"onto {target_ad} using only client-eligible offers."
                        ),
                        reason="Peer performance cannot benchmark directly across differing offers/audiences; test in controlled arms.",
                        source_id=peer.ad_id,
                    )
                )
            elif target_ad:
                ad_obj = next((a for a in bundle.campaign_ads if a.ad_id == target_ad), None)
                creative_recs.append(
                    CreativeRecommendationDraft(
                        ad_variant_id=target_ad,
                        element="primary copy",
                        reference=ad_obj.ad_copy if ad_obj else None,
                        proposed_change=(
                            f"Test a single-sentence copy refinement on {target_ad} specifying the exact qualifying action."
                        ),
                        reason="Isolate one copy change against the current control variant.",
                        source_id=target_ad,
                    )
                )

        uncertainty_notes: list[str] = list(comp_report.causal_warnings)
        for item in analytics.ad_scope_analytics:
            if item.data_completeness in ("pending", "partial", "missing"):
                uncertainty_notes.append(
                    f"({item.scope_id}, {item.ad_id}) has {item.data_completeness} reporting at cutoff."
                )
        if sem_constraints.requires_manual_review:
            uncertainty_notes.extend(sem_constraints.ambiguities)

        if analytics.ranked_eligible_candidates:
            top_scope, top_ad = analytics.ranked_eligible_candidates[0]
            reasoning = (
                f"Top eligible candidate is {top_ad} in {top_scope} under {bundle.request.objective} "
                f"while clearing {bundle.request.secondary_metric} {bundle.request.secondary_operator} "
                f"{bundle.request.secondary_limit_pct:g}%."
            )
        else:
            reasoning = (
                "No candidate satisfies both scope eligibility and confirmed secondary constraints at as_of; "
                "budget should remain unallocated."
            )

        confidence = "high" if not uncertainty_notes and analytics.ranked_eligible_candidates else "medium"
        if not analytics.ranked_eligible_candidates and sem_constraints.requires_manual_review:
            confidence = "low"

        if use_llm_here and self.llm is not None:
            cand_text = "\n".join(
                f"- ({c.scope_id}, {c.ad_id}): primary={c.primary_value} ({c.primary_status}), "
                f"secondary={c.secondary_value_pct}% (meets={c.secondary_meets_limit}), eligible={c.eligible_for_funding}"
                for c in assessments
            )
            valid_ids_sample = ", ".join(sorted(analytics.evidence_provenance.keys())[:30])
            crec_hints = "\n".join(
                f"- {r.ad_variant_id}: {r.element} ({r.reference}) -> {r.proposed_change} [source_id={r.source_id}]"
                for r in creative_recs
            ) or "None"
            img_obs = "\n".join(
                f"- {i.ad_id}: elements={i.visual_elements}, text={i.readable_text}, improvements={i.potential_improvements}"
                for i in creative_report.image_inspections if i.inspected_with_llm
            ) or "None"
            vid_obs = "\n".join(
                f"- {v.ad_id}: open={v.opening_observation}, mid={v.middle_observation}, edits={v.recommended_edits}"
                for v in creative_report.video_inspections if v.inspected_with_llm
            ) or "None"
            valid_ad_ids_str = ", ".join(sorted(a.ad_id for a in bundle.campaign_ads + bundle.peer_ads))
            prompt = (
                "Synthesize evidence-grounded recommendations and concise rationale for this marketing decision.\n"
                f"Question: {bundle.request.question}\n"
                f"Candidates:\n{cand_text}\n"
                f"Creative text notes:\n" + "\n".join(creative_report.text_comparisons) + "\n"
                f"Multimodal image observations:\n{img_obs}\n"
                f"Multimodal video observations:\n{vid_obs}\n"
                f"Video/creative evidence drafts:\n{crec_hints}\n"
                f"Comparisons:\n" + "\n".join(c.finding for c in comp_report.completed_comparisons) + "\n"
                f"Allowed ad_variant_id values (use exact existing ID or null, never invent new IDs): {valid_ad_ids_str}\n"
                f"Allowed source_id values (pick ONLY from these exact IDs, never arm_01/arm_02): {valid_ids_sample}\n"
                "Never invent numbers or causal claims."
            )
            synth = self.llm.generate_structured(
                prompt=prompt,
                response_schema=_LLMRecommendationSynthesis,
                agent_name="recommendation_agent",
                case_id=bundle.request.case_id,
            )
            if synth is not None:
                if synth.creative_recommendations and (
                    req_understanding.asks_for_creative_edit or req_understanding.asks_for_new_creative
                ):
                    valid_set = set(analytics.evidence_provenance.keys()) | {
                        a.ad_id for a in bundle.campaign_ads + bundle.peer_ads
                    }
                    valid_ad_set = {a.ad_id for a in bundle.campaign_ads + bundle.peer_ads}
                    filtered_synth = [
                        r for r in synth.creative_recommendations
                        if (r.source_id is None or r.source_id in valid_set)
                        and (r.ad_variant_id is None or r.ad_variant_id in valid_ad_set)
                    ]
                    if filtered_synth:
                        creative_recs = filtered_synth
                if synth.reasoning:
                    reasoning = synth.reasoning
                if synth.uncertainty_notes:
                    uncertainty_notes = sorted(set(uncertainty_notes + synth.uncertainty_notes))
                if synth.confidence in ("high", "medium", "low"):
                    confidence = synth.confidence

        token_records = (
            [r for r in self.llm.tracker.records[start_idx:] if r.case_id == bundle.request.case_id]
            if self.llm is not None
            else []
        )

        rec_bundle = AgentRecommendationBundle(
            case_id=bundle.request.case_id,
            request_understanding=req_understanding,
            semantic_constraints=sem_constraints,
            creative_inspection=creative_report,
            comparison_analysis=comp_report,
            candidate_assessments=assessments,
            creative_recommendations=creative_recs,
            proposed_experiments=comp_report.proposed_experiments,
            evidence_refs=evidence_refs,
            confidence=confidence,
            uncertainty_notes=uncertainty_notes,
            reasoning=reasoning,
            token_usage=token_records,
        )
        return validate_recommendation_grounding(rec_bundle, bundle, analytics)
