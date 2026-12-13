"""Phase 5 Objective Function evaluator for divisible and discrete budget optimization."""

from __future__ import annotations

from pydantic import BaseModel

from engine.candidate_generator import CandidateOpportunity
from engine.models import CaseAnalyticsReport


class ObjectiveEvaluation(BaseModel):
    """Scored objective value and assumptions for a single candidate."""

    ad_id: str
    scope_id: str
    objective_name: str
    score_per_dollar: float
    discrete_block_score: float
    is_estimated: bool
    assumption_note: str


def evaluate_candidate_objective(
    candidate: CandidateOpportunity,
    analytics: CaseAnalyticsReport,
) -> ObjectiveEvaluation:
    """Evaluate a candidate under the client's actual objective without conflating observed vs estimated values."""
    obj = analytics.objective

    if obj == "cost_per_outcome":
        cpo = candidate.observed_cpo_usd
        if cpo is None or cpo <= 0:
            return ObjectiveEvaluation(
                ad_id=candidate.ad_id,
                scope_id=candidate.scope_id,
                objective_name=obj,
                score_per_dollar=0.0,
                discrete_block_score=0.0,
                is_estimated=False,
                assumption_note="Undefined cost per outcome.",
            )
        outcomes_per_dollar = 1.0 / cpo
        return ObjectiveEvaluation(
            ad_id=candidate.ad_id,
            scope_id=candidate.scope_id,
            objective_name=obj,
            score_per_dollar=round(outcomes_per_dollar, 6),
            discrete_block_score=round(candidate.max_eligible_spend_usd * outcomes_per_dollar, 4),
            is_estimated=False,
            assumption_note=f"Observed historical CPO=${cpo:g} ({outcomes_per_dollar:.4f} outcomes/$).",
        )

    if obj == "max_confirmed_outcomes":
        if analytics.is_block_reservation_mode and candidate.projected_outcomes is not None:
            block_spend = candidate.min_block_spend_usd or candidate.max_eligible_spend_usd
            rate = candidate.projected_outcomes / block_spend if block_spend > 0 else 0.0
            return ObjectiveEvaluation(
                ad_id=candidate.ad_id,
                scope_id=candidate.scope_id,
                objective_name=obj,
                score_per_dollar=round(rate, 6),
                discrete_block_score=float(candidate.projected_outcomes),
                is_estimated=True,
                assumption_note=(
                    f"Estimated {candidate.projected_outcomes} whole outcomes for ${block_spend:g} block "
                    "assuming historical outcomes-per-dollar rate holds."
                ),
            )
        cpo = candidate.observed_cpo_usd
        if candidate.qualifying_outcomes is None or cpo is None or cpo <= 0:
            return ObjectiveEvaluation(
                ad_id=candidate.ad_id,
                scope_id=candidate.scope_id,
                objective_name=obj,
                score_per_dollar=0.0,
                discrete_block_score=float(candidate.qualifying_outcomes or 0),
                is_estimated=False,
                assumption_note="Qualifying outcomes or CPO pending/unavailable.",
            )
        rate = 1.0 / cpo
        q_obs = float(candidate.qualifying_outcomes)
        return ObjectiveEvaluation(
            ad_id=candidate.ad_id,
            scope_id=candidate.scope_id,
            objective_name=obj,
            score_per_dollar=round(rate, 6),
            discrete_block_score=q_obs,
            is_estimated=False,
            assumption_note=f"Observed {int(q_obs)} qualifying outcomes at CPO=${cpo:g}.",
        )

    # net_value
    if analytics.is_full_budget_alternative_mode and candidate.projected_net_value_usd is not None:
        block_spend = candidate.min_block_spend_usd or candidate.max_eligible_spend_usd
        rate = candidate.projected_net_value_usd / block_spend if block_spend > 0 else 0.0
        return ObjectiveEvaluation(
            ad_id=candidate.ad_id,
            scope_id=candidate.scope_id,
            objective_name=obj,
            score_per_dollar=round(rate, 6),
            discrete_block_score=candidate.projected_net_value_usd,
            is_estimated=True,
            assumption_note=(
                f"Estimated net value ${candidate.projected_net_value_usd:g} from {candidate.projected_outcomes} "
                f"projected outcomes at unit value ${candidate.unit_contribution_usd:g} minus "
                f"${candidate.incentive_cost_usd:g} incentive and ${block_spend:g} reservation."
            ),
        )

    nv_per_dollar = candidate.net_value_per_ad_dollar or 0.0
    return ObjectiveEvaluation(
        ad_id=candidate.ad_id,
        scope_id=candidate.scope_id,
        objective_name=obj,
        score_per_dollar=round(nv_per_dollar, 6),
        discrete_block_score=round(candidate.max_eligible_spend_usd * nv_per_dollar, 2),
        is_estimated=False,
        assumption_note=f"Observed net contribution ${nv_per_dollar:.4f} per ad dollar.",
    )

