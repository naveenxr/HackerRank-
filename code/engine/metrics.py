"""Deterministic metric calculator with safe division and strict numeric validation."""

from __future__ import annotations

import math
from typing import Iterable

from campaigniq.models import DeliveryRecord, OutcomeReport, SecondaryReport


def validate_non_negative(value: float | int | None, field_name: str) -> float | int | None:
    """Validate that a numeric measurement is finite and non-negative."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"Invalid non-numeric value for {field_name}: {value!r}")
    if math.isnan(value) or math.isinf(value):
        raise ValueError(f"Non-finite value for {field_name}: {value!r}")
    if value < 0:
        raise ValueError(f"Negative value not allowed for {field_name}: {value}")
    return value


def safe_divide(
    numerator: float | int | None,
    denominator: float | int | None,
    scale: float = 1.0,
    ndigits: int = 2,
) -> float | None:
    """Safely compute round(scale * numerator / denominator, ndigits), returning None when undefined."""
    if numerator is None or denominator is None:
        return None
    validate_non_negative(numerator, "numerator")
    validate_non_negative(denominator, "denominator")
    if denominator <= 0:
        return None
    return round(scale * (float(numerator) / float(denominator)), ndigits)


def calc_ctr_pct(clicks: int, impressions: int) -> float | None:
    """Click-through rate (%) = 100 * clicks / impressions."""
    return safe_divide(clicks, impressions, scale=100.0, ndigits=2)


def calc_cpc_usd(spend_usd: float, clicks: int) -> float | None:
    """Cost per click (USD) = spend_usd / clicks."""
    return safe_divide(spend_usd, clicks, scale=1.0, ndigits=2)


def calc_cpm_usd(spend_usd: float, impressions: int) -> float | None:
    """Cost per thousand impressions (USD) = 1000 * spend_usd / impressions."""
    return safe_divide(spend_usd, impressions, scale=1000.0, ndigits=2)


def calc_interaction_rate_pct(interactions: int | None, impressions: int) -> float | None:
    """Interaction rate (%) = 100 * interactions / impressions."""
    return safe_divide(interactions, impressions, scale=100.0, ndigits=2)


def calc_conversion_rate_pct(outcomes: int | None, clicks: int) -> float | None:
    """Click-to-outcome conversion rate (%) = 100 * outcomes / clicks."""
    return safe_divide(outcomes, clicks, scale=100.0, ndigits=2)


def calc_cost_per_outcome_usd(spend_usd: float, outcomes: int | None) -> float | None:
    """Cost per qualifying outcome (USD) = spend_usd / outcomes."""
    return safe_divide(spend_usd, outcomes, scale=1.0, ndigits=2)


def calc_net_value_usd(
    outcomes: int | None,
    unit_value_usd: float | None,
    spend_usd: float,
    incentive_cost_usd: float = 0.0,
) -> float | None:
    """Net value (USD) = outcomes * (unit_value_usd - incentive_cost_usd) - spend_usd."""
    if outcomes is None or unit_value_usd is None:
        return None
    validate_non_negative(outcomes, "outcomes")
    validate_non_negative(spend_usd, "spend_usd")
    validate_non_negative(incentive_cost_usd, "incentive_cost_usd")
    if math.isnan(unit_value_usd) or math.isinf(unit_value_usd):
        raise ValueError(f"Non-finite unit_value_usd: {unit_value_usd!r}")
    return round(outcomes * (unit_value_usd - incentive_cost_usd) - spend_usd, 2)


def calc_projected_outcomes(
    target_budget_usd: float,
    historical_spend_usd: float,
    historical_outcomes: int | None,
) -> int | None:
    """Project whole qualifying outcomes = floor(target_budget_usd * historical_outcomes / historical_spend_usd)."""
    if historical_outcomes is None:
        return None
    validate_non_negative(target_budget_usd, "target_budget_usd")
    validate_non_negative(historical_spend_usd, "historical_spend_usd")
    validate_non_negative(historical_outcomes, "historical_outcomes")
    if historical_spend_usd <= 0:
        return None
    return math.floor((target_budget_usd * historical_outcomes) / historical_spend_usd)


def calc_secondary_rate_pct(numerator: int | None, denominator: int | None) -> float | None:
    """Secondary metric rate (%) = 100 * numerator / denominator."""
    if numerator is None or denominator is None:
        return None
    validate_non_negative(numerator, "secondary_numerator")
    validate_non_negative(denominator, "secondary_denominator")
    if numerator > denominator:
        raise ValueError(
            f"Secondary numerator ({numerator}) cannot exceed denominator ({denominator})"
        )
    return safe_divide(numerator, denominator, scale=100.0, ndigits=2)


def calc_video_retention_pct(playbacks_at_start: int, playbacks_at_end: int) -> float | None:
    """Segment retention (%) = 100 * playbacks_at_end / playbacks_at_start."""
    validate_non_negative(playbacks_at_start, "playbacks_at_start")
    validate_non_negative(playbacks_at_end, "playbacks_at_end")
    if playbacks_at_end > playbacks_at_start:
        raise ValueError(
            f"playbacks_at_end ({playbacks_at_end}) cannot exceed playbacks_at_start ({playbacks_at_start})"
        )
    return safe_divide(playbacks_at_end, playbacks_at_start, scale=100.0, ndigits=2)


def calc_cta_per_100_starts(cta_clicks: int | None, playbacks_at_start: int) -> float | None:
    """CTA clicks per 100 segment starts = 100 * cta_clicks / playbacks_at_start."""
    return safe_divide(cta_clicks, playbacks_at_start, scale=100.0, ndigits=2)


def check_window_compatibility(
    secondary_reports: Iterable[SecondaryReport | None],
    outcome_reports: Iterable[OutcomeReport | None],
) -> str | None:
    """Return a warning string if pooled reports mix incompatible windows or definitions."""
    windows = {r.window_days for r in secondary_reports if r is not None}
    if len(windows) > 1:
        return f"Incompatible secondary reporting windows in pool: {sorted(windows)} days"
    defs = {
        r.measurement_definition
        for r in outcome_reports
        if r is not None and r.measurement_definition is not None
    }
    if len(defs) > 1:
        return "Incompatible outcome measurement definitions across pooled deliveries"
    return None


def validate_delivery_record(delivery: DeliveryRecord) -> None:
    """Sanity-check numeric fields on a DeliveryRecord."""
    validate_non_negative(delivery.impressions, "impressions")
    validate_non_negative(delivery.clicks, "clicks")
    validate_non_negative(delivery.spend_usd, "spend_usd")
    validate_non_negative(delivery.interactions, "interactions")
    validate_non_negative(delivery.video_starts, "video_starts")

