"""Phase 4 Semantic Constraint Analyzer."""

from __future__ import annotations

from pydantic import BaseModel, Field

from agents.llm_client import LLMClient
from agents.models import SemanticConstraintAnalysis
from campaigniq.models import CaseEvidenceBundle
from engine.objective_analyzer import (
    detect_allocation_modes,
    extract_limit_contribution_term,
    extract_question_contribution_terms,
)


class _LLMSemanticExtraction(BaseModel):
    """Structured natural-language constraint interpretation from Gemini."""

    per_ad_restrictions: list[str] = Field(default_factory=list)
    spending_conditions: list[str] = Field(default_factory=list)
    reporting_window_notes: list[str] = Field(default_factory=list)
    exclusions: list[str] = Field(default_factory=list)
    ambiguities: list[str] = Field(default_factory=list)


def _deterministic_semantic_constraints(bundle: CaseEvidenceBundle) -> SemanticConstraintAnalysis:
    req = bundle.request
    q_terms = extract_question_contribution_terms(req.question)
    is_block, is_full_budget = detect_allocation_modes(req.question, bundle.ad_limits_latest)
    at_most_one = "at most one" in req.question.lower() or is_full_budget or is_block

    signed_terms: dict[str, float] = dict(q_terms)
    per_ad_restrictions: list[str] = []
    spending_conditions: list[str] = []
    exclusions: list[str] = []
    reporting_notes: list[str] = []
    evidence_ids: list[str] = [req.case_id]

    for (scope_id, ad_id), lim in sorted(bundle.ad_limits_latest.items()):
        evidence_ids.append(lim.limit_id)
        term = extract_limit_contribution_term(lim)
        if term is not None and ad_id not in signed_terms:
            signed_terms[ad_id] = term
        reason_low = lim.reason.lower()
        if lim.max_spend_usd == 0.0 or (lim.remaining_capacity == 0):
            per_ad_restrictions.append(f"{ad_id} in {scope_id} blocked ({lim.limit_id}): {lim.reason}")
        elif lim.max_spend_usd is not None:
            per_ad_restrictions.append(
                f"{ad_id} in {scope_id} capped at ${lim.max_spend_usd:g} ({lim.limit_id}): {lim.reason}"
            )
        if "no partial" in reason_low or "indivisible" in reason_low:
            spending_conditions.append(f"{lim.limit_id}: {lim.reason}")

    for rep in bundle.outcome_reports_latest.values():
        if rep.measurement_definition:
            evidence_ids.append(rep.report_id)
            if "exclusion" in rep.measurement_definition.lower():
                exclusions.append(f"{rep.report_id}: {rep.measurement_definition}")
            else:
                reporting_notes.append(f"{rep.report_id}: {rep.measurement_definition}")
        if rep.settles_on and rep.count is None:
            evidence_ids.append(rep.report_id)
            reporting_notes.append(
                f"{rep.report_id} ({rep.event}) pending until {rep.settles_on.isoformat()}"
            )

    for rep in bundle.secondary_reports_latest.values():
        if rep.settles_on and rep.numerator is None:
            evidence_ids.append(rep.report_id)
            reporting_notes.append(
                f"{rep.report_id} ({rep.metric}) pending until {rep.settles_on.isoformat()}"
            )

    return SemanticConstraintAnalysis(
        case_id=req.case_id,
        signed_contribution_terms=signed_terms,
        per_ad_restrictions=per_ad_restrictions,
        spending_conditions=spending_conditions,
        reporting_window_notes=sorted(set(reporting_notes)),
        exclusions=sorted(set(exclusions)),
        is_indivisible_block=is_block,
        is_full_budget_alternative=is_full_budget,
        at_most_one_option=at_most_one,
        ambiguities=[],
        requires_manual_review=False,
        evidence_ids=sorted(set(evidence_ids)),
        used_llm=False,
    )


class SemanticConstraintAnalyzer:
    """Interprets natural-language constraints while keeping numeric caps deterministic."""

    def __init__(self, llm: LLMClient | None = None) -> None:
        self.llm = llm

    def run(self, bundle: CaseEvidenceBundle) -> SemanticConstraintAnalysis:
        base = _deterministic_semantic_constraints(bundle)
        if self.llm is None:
            return base

        limits_text = "\n".join(
            f"- {lim.limit_id} ({lim.scope_id}, {lim.ad_id}, max_spend={lim.max_spend_usd}, "
            f"cap={lim.remaining_capacity}, eff={lim.effective_on}): {lim.reason}"
            for lim in bundle.ad_limits_latest.values()
        ) or "None"
        defs_text = "\n".join(
            f"- {r.report_id} ({r.event}): {r.measurement_definition}"
            for r in bundle.outcome_reports_latest.values()
            if r.measurement_definition
        ) or "None"

        prompt = (
            "Interpret the semantic constraints, restrictions, and exclusions from these cutoff-verified records. "
            "Do NOT override numeric caps or invent values. Flag any ambiguity.\n"
            f"Question: {bundle.request.question}\n"
            f"Ad Limits (<= {bundle.request.as_of.isoformat()}):\n{limits_text}\n"
            f"Measurement Definitions:\n{defs_text}\n"
        )
        parsed = self.llm.generate_structured(
            prompt=prompt,
            response_schema=_LLMSemanticExtraction,
            agent_name="semantic_analyzer",
            case_id=bundle.request.case_id,
        )
        if parsed is None:
            return base

        merged_ambiguities = sorted(set(base.ambiguities + parsed.ambiguities))
        return base.model_copy(
            update={
                "per_ad_restrictions": base.per_ad_restrictions or parsed.per_ad_restrictions,
                "spending_conditions": sorted(set(base.spending_conditions + parsed.spending_conditions)),
                "reporting_window_notes": sorted(set(base.reporting_window_notes + parsed.reporting_window_notes)),
                "exclusions": sorted(set(base.exclusions + parsed.exclusions)),
                "ambiguities": merged_ambiguities,
                "requires_manual_review": len(merged_ambiguities) > 0,
                "used_llm": True,
            }
        )

