"""Phase 5 Deterministic Budget Reconciliation and Constraint Validator."""

from __future__ import annotations

from collections import defaultdict

from pydantic import BaseModel, Field

from campaigniq.models import CaseEvidenceBundle
from engine.candidate_generator import CandidateOpportunity
from engine.models import CaseAnalyticsReport


class BudgetValidationError(ValueError):
    """Raised when an optimization output violates hard financial or eligibility invariants."""


class AllocationDecision(BaseModel):
    """Single validated budget allocation entry."""

    ad_variant_id: str
    scope_id: str
    allocation_usd: float
    is_estimated_outcome: bool = False
    objective_score_per_dollar: float = 0.0
    assumption_note: str = ""


class ValidationReport(BaseModel):
    """Result of deterministic budget & constraint verification."""

    valid: bool
    total_budget_usd: float
    allocated_budget_usd: float
    unallocated_budget_usd: float
    violations: list[str] = Field(default_factory=list)


def validate_budget_plan(
    allocations: list[AllocationDecision],
    unallocated_budget_usd: float,
    bundle: CaseEvidenceBundle,
    analytics: CaseAnalyticsReport,
    candidates: list[CandidateOpportunity],
    at_most_one: bool = False,
) -> ValidationReport:
    """Strictly verify budget reconciliation, caps, eligibility, secondary limits, and block rules."""
    req = bundle.request
    violations: list[str] = []
    tol = 1e-6

    cand_map = {(c.scope_id, c.ad_id): c for c in candidates}
    scope_map = {s.scope_id: s for s in bundle.scopes}
    seen_pairs: set[tuple[str, str]] = set()
    scope_totals: dict[str, float] = defaultdict(float)

    if unallocated_budget_usd < -tol:
        violations.append(f"Negative unallocated_budget_usd: {unallocated_budget_usd}")

    if at_most_one and len(allocations) > 1:
        violations.append(f"At-most-one constraint violated: {len(allocations)} allocations produced.")

    allocated_sum = 0.0
    for alloc in allocations:
        pair = (alloc.scope_id, alloc.ad_variant_id)
        if alloc.allocation_usd <= 0:
            violations.append(f"Non-positive allocation for {pair}: {alloc.allocation_usd}")
        if pair in seen_pairs:
            violations.append(f"Duplicate allocation for {pair}")
        seen_pairs.add(pair)

        cand = cand_map.get(pair)
        if cand is None:
            violations.append(f"Unknown candidate {pair} in allocations")
            continue
        if cand.status != "eligible":
            violations.append(
                f"Funded ineligible/insufficient candidate {pair}: status={cand.status}, reasons={cand.rejection_reasons}"
            )
        if not cand.scope_details.eligible:
            violations.append(f"Funded ineligible scope {alloc.scope_id}")
        if cand.secondary_constraint.status != "confirmed" or cand.secondary_constraint.meets_limit is not True:
            violations.append(
                f"Secondary constraint not passed for {pair}: "
                f"status={cand.secondary_constraint.status}, meets={cand.secondary_constraint.meets_limit}"
            )
        if alloc.allocation_usd > cand.max_eligible_spend_usd + tol:
            violations.append(
                f"Allocation {alloc.allocation_usd} exceeds max_eligible_spend_usd "
                f"{cand.max_eligible_spend_usd} for {pair}"
            )
        if cand.is_indivisible and cand.min_block_spend_usd is not None:
            if abs(alloc.allocation_usd - cand.min_block_spend_usd) > tol:
                violations.append(
                    f"Indivisible block violation for {pair}: allocated {alloc.allocation_usd}, "
                    f"required {cand.min_block_spend_usd}"
                )

        allocated_sum += alloc.allocation_usd
        scope_totals[alloc.scope_id] += alloc.allocation_usd

    allocated_sum = round(allocated_sum, 2)
    for sid, total in scope_totals.items():
        sc = scope_map.get(sid)
        if sc and sc.max_spend_usd is not None and total > sc.max_spend_usd + tol:
            violations.append(f"Scope {sid} total {total} exceeds max_spend_usd {sc.max_spend_usd}")

    if allocated_sum > req.budget_usd + tol:
        violations.append(f"Total allocated {allocated_sum} exceeds budget_usd {req.budget_usd}")

    if abs((allocated_sum + unallocated_budget_usd) - req.budget_usd) > 1e-2:
        violations.append(
            f"Budget reconciliation failed: {allocated_sum} + {unallocated_budget_usd} != {req.budget_usd}"
        )

    return ValidationReport(
        valid=len(violations) == 0,
        total_budget_usd=req.budget_usd,
        allocated_budget_usd=allocated_sum,
        unallocated_budget_usd=unallocated_budget_usd,
        violations=violations,
    )

