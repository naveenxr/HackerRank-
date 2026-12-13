"""Deterministic secondary metric constraint checker."""

from __future__ import annotations

import math
from datetime import date
from typing import Literal

from campaigniq.models import SecondaryReport
from engine.metrics import calc_secondary_rate_pct, validate_non_negative
from engine.models import MetricStatus, SecondaryConstraintResult


def evaluate_secondary_constraint(
    metric_name: str,
    operator: Literal["<=", ">="],
    limit_pct: float,
    reports: list[SecondaryReport | None],
    as_of: date,
    incompatible_window_warning: str | None = None,
) -> SecondaryConstraintResult:
    """Evaluate one or more SecondaryReports against the client's secondary threshold.

    Missing, pending, zero-denominator, or incompatible-window reports always yield
    meets_limit=None (never treated as a pass).
    """
    validate_non_negative(limit_pct, "secondary_limit_pct")
    present = [r for r in reports if r is not None]
    evidence_ids = [r.report_id for r in present]

    if not present or len(present) < len(reports):
        return SecondaryConstraintResult(
            metric_name=metric_name,
            value_pct=None,
            status="unavailable",
            operator=operator,
            limit_pct=limit_pct,
            meets_limit=None,
            evidence_ids=evidence_ids,
            reason="Missing secondary report at as_of cutoff.",
        )

    for rep in present:
        if rep.reported_on > as_of:
            raise ValueError(
                f"Secondary report {rep.report_id} reported_on={rep.reported_on} exceeds as_of={as_of}"
            )

    if incompatible_window_warning:
        return SecondaryConstraintResult(
            metric_name=metric_name,
            value_pct=None,
            status="unavailable",
            operator=operator,
            limit_pct=limit_pct,
            meets_limit=None,
            evidence_ids=evidence_ids,
            reason=incompatible_window_warning,
        )

    window_days = present[0].window_days

    pending_rows = [r for r in present if r.numerator is None]
    if pending_rows:
        settles_dates = [r.settles_on for r in pending_rows if r.settles_on is not None]
        settles_on = max(settles_dates) if settles_dates else None
        den_sum = sum(r.denominator for r in present if r.denominator is not None)
        return SecondaryConstraintResult(
            metric_name=metric_name,
            value_pct=None,
            status="pending",
            operator=operator,
            limit_pct=limit_pct,
            meets_limit=None,
            numerator=None,
            denominator=den_sum if den_sum > 0 else None,
            window_days=window_days,
            settles_on=settles_on,
            evidence_ids=evidence_ids,
            reason=(
                f"Secondary metric pending until {settles_on.isoformat()}."
                if settles_on
                else "Secondary metric pending."
            ),
        )

    if any(r.denominator is None or r.denominator <= 0 for r in present):
        return SecondaryConstraintResult(
            metric_name=metric_name,
            value_pct=None,
            status="unavailable",
            operator=operator,
            limit_pct=limit_pct,
            meets_limit=None,
            window_days=window_days,
            evidence_ids=evidence_ids,
            reason="Zero or missing denominator in secondary report.",
        )

    total_num = sum(r.numerator for r in present if r.numerator is not None)
    total_den = sum(r.denominator for r in present if r.denominator is not None)
    rate_pct = calc_secondary_rate_pct(total_num, total_den)
    if rate_pct is None:
        status: MetricStatus = "unavailable"
        return SecondaryConstraintResult(
            metric_name=metric_name,
            value_pct=None,
            status=status,
            operator=operator,
            limit_pct=limit_pct,
            meets_limit=None,
            numerator=total_num,
            denominator=total_den,
            window_days=window_days,
            evidence_ids=evidence_ids,
            reason="Unable to compute secondary rate.",
        )

    if operator == "<=":
        meets = rate_pct <= limit_pct
    else:
        meets = rate_pct >= limit_pct

    max_tol = math.floor((limit_pct / 100.0) * total_den) if operator == "<=" else None
    min_req = math.ceil((limit_pct / 100.0) * total_den) if operator == ">=" else None
    gap = round(rate_pct - limit_pct, 2)

    return SecondaryConstraintResult(
        metric_name=metric_name,
        value_pct=rate_pct,
        status="confirmed",
        operator=operator,
        limit_pct=limit_pct,
        meets_limit=meets,
        numerator=total_num,
        denominator=total_den,
        window_days=window_days,
        max_tolerable_numerator=max_tol,
        min_required_numerator=min_req,
        gap_pct_points=gap,
        evidence_ids=evidence_ids,
        reason=(
            f"{total_num}/{total_den} ({rate_pct:.2f}%) "
            f"{'meets' if meets else 'violates'} {operator} {limit_pct:.2f}%."
        ),
    )

