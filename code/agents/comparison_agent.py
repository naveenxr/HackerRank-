"""Phase 4 A/B Comparison & Experiment Design Agent."""

from __future__ import annotations

import re

from pydantic import BaseModel, Field

from agents.llm_client import LLMClient
from agents.models import (
    ABComparisonFinding,
    ComparisonAnalysisReport,
    CreativeInspectionReport,
    ProposedExperimentDesign,
    RequestUnderstanding,
)
from campaigniq.models import CaseEvidenceBundle
from engine.models import ABComparisonSummary, CaseAnalyticsReport


class _LLMProposedTest(BaseModel):
    arms: list[str] = Field(default_factory=list)
    varied: list[str] = Field(default_factory=list)
    held_fixed: list[str] = Field(default_factory=list)
    decision_rule: str = ""
    rationale: str = ""


def _detect_confounded_change(changed_element: str) -> tuple[bool, list[str]]:
    """Detect whether an A/B test changed multiple elements simultaneously."""
    low = changed_element.lower()
    # Extract only the single sentence immediately following "Arm B contains the change."
    m = re.search(r"arm b contains the change\.\s*([^|.]+)", low)
    change_desc = m.group(1) if m else low.split("|", 1)[0]
    if "both " in change_desc or (" and " in change_desc and "changed" in change_desc):
        return True, ["multiple elements changed simultaneously"]
    return False, []


def _summarize_ab_deterministically(
    ab: ABComparisonSummary,
    request_objective: str,
) -> tuple[ABComparisonFinding, str | None]:
    confounded, _ = _detect_confounded_change(ab.changed_element)
    incompatible = any(not a.pooled_cleanly for a in ab.arms)
    inconclusive = (not ab.is_complete) or incompatible

    arm_clauses: list[str] = []
    for arm in ab.arms:
        p_val = f"{arm.primary_metric.value:g}" if arm.primary_metric.value is not None else arm.primary_metric.status
        s_val = (
            f"{arm.secondary_constraint.value_pct:g}%"
            if arm.secondary_constraint.value_pct is not None
            else arm.secondary_constraint.status
        )
        sec_tag = (
            "passes limit"
            if arm.secondary_constraint.meets_limit is True
            else ("fails limit" if arm.secondary_constraint.meets_limit is False else "limit status unresolved")
        )
        arm_clauses.append(
            f"{arm.arm_id} ({','.join(arm.ad_ids)}): spend ${arm.spend_usd:g}, "
            f"outcomes={arm.qualifying_outcomes}, {request_objective}={p_val}, "
            f"secondary={s_val} ({sec_tag})"
        )

    finding = "; ".join(arm_clauses) + "."
    warning: str | None = None
    if confounded:
        warning = (
            f"{ab.comparison_id} changed multiple elements simultaneously; "
            "results compare full variants only and do not isolate a single element."
        )
        finding += " Multiple elements varied together, so single-element causality cannot be claimed."
    if inconclusive:
        finding += " Comparison is incomplete or spans incompatible windows."

    return (
        ABComparisonFinding(
            comparison_id=ab.comparison_id,
            arms=[a.arm_id for a in ab.arms],
            varied=[ab.changed_element],
            held_fixed=[ab.held_fixed],
            finding=finding,
            causal_claim_valid=not confounded and not inconclusive,
            inconclusive=inconclusive,
            incompatible_windows=incompatible,
            evidence_ids=ab.evidence_ids,
        ),
        warning,
    )


class ComparisonAgent:
    """Evaluates completed A/B comparisons and proposes controlled follow-up tests."""

    def __init__(self, llm: LLMClient | None = None) -> None:
        self.llm = llm

    def run(
        self,
        bundle: CaseEvidenceBundle,
        analytics: CaseAnalyticsReport,
        req_understanding: RequestUnderstanding,
        creative: CreativeInspectionReport,
    ) -> ComparisonAnalysisReport:
        findings: list[ABComparisonFinding] = []
        warnings: list[str] = []
        ev_ids: list[str] = []

        for ab in analytics.historical_summary.completed_ab_tests:
            finding, warn = _summarize_ab_deterministically(ab, bundle.request.objective)
            findings.append(finding)
            ev_ids.extend(ab.evidence_ids)
            if warn:
                warnings.append(warn)

        proposed: list[ProposedExperimentDesign] = []
        should_propose = req_understanding.asks_for_proposed_test or any(
            not f.causal_claim_valid or f.inconclusive for f in findings
        )

        if should_propose:
            est_cost = None
            if req_understanding.test_budget_per_arm_usd is not None:
                est_cost = round(
                    2.0 * req_understanding.test_budget_per_arm_usd
                    + (req_understanding.test_one_time_fee_usd or 0.0),
                    2,
                )

            if self.llm is not None:
                rec_context = "\n".join(
                    f"- {r.ad_variant_id}: {r.element} -> {r.proposed_change} (ref={r.reference}, src={r.source_id})"
                    for r in creative.creative_recommendations
                ) or "None"
                ab_context = "\n".join(f"- {f.comparison_id}: {f.finding}" for f in findings) or "None"
                prompt = (
                    "Design ONE controlled follow-up A/B test grounded strictly in the client request and evidence.\n"
                    f"Question: {bundle.request.question}\n"
                    f"Objective: {bundle.request.objective} | Secondary: {bundle.request.secondary_metric} "
                    f"{bundle.request.secondary_operator} {bundle.request.secondary_limit_pct}%\n"
                    f"Completed A/B findings:\n{ab_context}\n"
                    f"Creative recommendations:\n{rec_context}\n"
                    "Isolate ONE variable in `varied` and hold audience, placement, offer, and equal arm spend fixed. "
                    "Do not claim statistical significance."
                )
                llm_prop = self.llm.generate_structured(
                    prompt=prompt,
                    response_schema=_LLMProposedTest,
                    agent_name="comparison_agent",
                    case_id=bundle.request.case_id,
                )
                if llm_prop is not None and llm_prop.arms and llm_prop.varied:
                    proposed.append(
                        ProposedExperimentDesign(
                            arms=llm_prop.arms,
                            varied=llm_prop.varied,
                            held_fixed=llm_prop.held_fixed,
                            decision_rule=llm_prop.decision_rule,
                            estimated_cost_usd=est_cost,
                            rationale=llm_prop.rationale,
                            evidence_ids=sorted(set(ev_ids + creative.evidence_ids)),
                        )
                    )

            if not proposed:
                # Deterministic fallback test proposal grounded in creative/AB observations
                if creative.creative_recommendations:
                    rec = creative.creative_recommendations[0]
                    arms = [f"Control ({rec.ad_variant_id or 'current'})", f"Treatment ({rec.element} edit)"]
                    varied = [rec.element]
                    rationale = rec.reason or rec.proposed_change
                else:
                    arms = ["Current control variant", "Single-variable treatment variant"]
                    varied = ["isolated creative or copy variable"]
                    rationale = "Isolate one creative change to verify impact on primary objective and secondary limit."

                proposed.append(
                    ProposedExperimentDesign(
                        arms=arms,
                        varied=varied,
                        held_fixed=["target audience", "placement", "offer", "equal spend per arm"],
                        decision_rule=(
                            f"Switch only if the treatment improves {bundle.request.objective} while keeping "
                            f"{bundle.request.secondary_metric} {bundle.request.secondary_operator} "
                            f"{bundle.request.secondary_limit_pct:g}% once both arms settle."
                        ),
                        estimated_cost_usd=est_cost,
                        rationale=rationale,
                        evidence_ids=sorted(set(ev_ids + creative.evidence_ids)),
                    )
                )

        return ComparisonAnalysisReport(
            case_id=bundle.request.case_id,
            completed_comparisons=findings,
            proposed_experiments=proposed,
            causal_warnings=warnings,
            evidence_ids=sorted(set(ev_ids)),
        )
