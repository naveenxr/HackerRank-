"""Phase 5 Deterministic Budget Optimizer integrating Phase 2, 3, and 4."""

from __future__ import annotations

import time

from pydantic import BaseModel, Field

from agents.models import AgentRecommendationBundle
from campaigniq.models import CaseEvidenceBundle
from engine.allocation_explainer import AllocationExplanation, build_allocation_explanation
from engine.budget_validator import (
    AllocationDecision,
    BudgetValidationError,
    ValidationReport,
    validate_budget_plan,
)
from engine.candidate_generator import CandidateOpportunity, generate_candidates
from engine.confidence import EvidenceConfidenceReport, evaluate_confidence
from engine.models import CaseAnalyticsReport
from engine.objective_function import ObjectiveEvaluation, evaluate_candidate_objective


class OptimizationPlan(BaseModel):
    """Complete Phase 5 optimization result ready for Phase 6/7 evaluation and CSV serialization."""

    case_id: str
    algorithm_used: str
    allocations: list[AllocationDecision] = Field(default_factory=list)
    unallocated_budget_usd: float
    candidates: list[CandidateOpportunity] = Field(default_factory=list)
    objective_evaluations: list[ObjectiveEvaluation] = Field(default_factory=list)
    confidence_report: EvidenceConfidenceReport
    validation_report: ValidationReport
    explanation: AllocationExplanation
    optimization_time_ms: float = 0.0


def optimize_budget(
    bundle: CaseEvidenceBundle,
    analytics: CaseAnalyticsReport,
    recommendations: AgentRecommendationBundle | None = None,
) -> OptimizationPlan:
    """Deterministically allocate budget across eligible ad-scope candidates and validate reconciliation."""
    t0 = time.perf_counter()
    req = bundle.request

    candidates = generate_candidates(bundle, analytics, recommendations)
    eligible = [c for c in candidates if c.status == "eligible"]
    eval_map: dict[tuple[str, str], ObjectiveEvaluation] = {}
    all_evals: list[ObjectiveEvaluation] = []
    for c in candidates:
        ev = evaluate_candidate_objective(c, analytics)
        eval_map[(c.scope_id, c.ad_id)] = ev
        all_evals.append(ev)

    at_most_one = (
        analytics.is_block_reservation_mode
        or analytics.is_full_budget_alternative_mode
        or (recommendations is not None and recommendations.semantic_constraints.at_most_one_option)
    )

    allocations: list[AllocationDecision] = []

    if req.budget_usd <= 0 or not eligible:
        algorithm_used = "no_eligible_spend"
    elif at_most_one:
        algorithm_used = "discrete_indivisible_selection"
        # Exact enumeration over single eligible block/reservation choices
        feasible = [
            c
            for c in eligible
            if (c.min_block_spend_usd or c.max_eligible_spend_usd) <= req.budget_usd
            and (c.min_block_spend_usd or c.max_eligible_spend_usd) > 0
        ]
        if feasible:
            best = max(
                feasible,
                key=lambda c: (
                    eval_map[(c.scope_id, c.ad_id)].discrete_block_score,
                    eval_map[(c.scope_id, c.ad_id)].score_per_dollar,
                    -(c.observed_cpo_usd or 0.0),
                ),
            )
            best_ev = eval_map[(best.scope_id, best.ad_id)]
            block_amt = round(best.min_block_spend_usd or best.max_eligible_spend_usd, 2)
            allocations.append(
                AllocationDecision(
                    ad_variant_id=best.ad_id,
                    scope_id=best.scope_id,
                    allocation_usd=block_amt,
                    is_estimated_outcome=best_ev.is_estimated,
                    objective_score_per_dollar=best_ev.score_per_dollar,
                    assumption_note=best_ev.assumption_note,
                )
            )
    else:
        algorithm_used = "constrained_greedy_lp"
        # Sort by descending objective value per dollar; tie-break by observed outcomes and deterministic IDs
        ranked = sorted(
            eligible,
            key=lambda c: (
                -eval_map[(c.scope_id, c.ad_id)].score_per_dollar,
                -(c.qualifying_outcomes or 0),
                c.scope_id,
                c.ad_id,
            ),
        )
        rem_budget = round(req.budget_usd, 2)
        scope_rem: dict[str, float] = {
            s.scope_id: (round(s.max_spend_usd, 2) if s.max_spend_usd is not None else rem_budget)
            for s in bundle.scopes
        }
        for c in ranked:
            if rem_budget <= 0:
                break
            avail_scope = scope_rem.get(c.scope_id, 0.0)
            amt = round(min(rem_budget, avail_scope, c.max_eligible_spend_usd), 2)
            if amt <= 0:
                continue
            ev = eval_map[(c.scope_id, c.ad_id)]
            allocations.append(
                AllocationDecision(
                    ad_variant_id=c.ad_id,
                    scope_id=c.scope_id,
                    allocation_usd=amt,
                    is_estimated_outcome=ev.is_estimated,
                    objective_score_per_dollar=ev.score_per_dollar,
                    assumption_note=ev.assumption_note,
                )
            )
            rem_budget = round(rem_budget - amt, 2)
            scope_rem[c.scope_id] = round(avail_scope - amt, 2)

    allocated_total = round(sum(a.allocation_usd for a in allocations), 2)
    unallocated = round(req.budget_usd - allocated_total, 2)

    confidence_report = evaluate_confidence(analytics, candidates, recommendations)
    validation = validate_budget_plan(
        allocations=allocations,
        unallocated_budget_usd=unallocated,
        bundle=bundle,
        analytics=analytics,
        candidates=candidates,
        at_most_one=at_most_one,
    )
    if not validation.valid:
        raise BudgetValidationError(
            f"Budget validation failed for {req.case_id}: {validation.violations}"
        )

    explanation = build_allocation_explanation(
        allocations=allocations,
        unallocated_budget_usd=unallocated,
        bundle=bundle,
        analytics=analytics,
        candidates=candidates,
        recommendations=recommendations,
    )

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    return OptimizationPlan(
        case_id=req.case_id,
        algorithm_used=algorithm_used,
        allocations=allocations,
        unallocated_budget_usd=unallocated,
        candidates=candidates,
        objective_evaluations=all_evals,
        confidence_report=confidence_report,
        validation_report=validation,
        explanation=explanation,
        optimization_time_ms=elapsed_ms,
    )

