"""Primary objective analyzer, per-ad contribution extractor, and candidate ranker."""

from __future__ import annotations

import re
from datetime import date

from campaigniq.models import (
    AdLimit,
    CaseEvidenceBundle,
    CaseScope,
    DeliveryRecord,
    MarketingRequest,
    OutcomeReport,
    SecondaryReport,
)
from engine.constraint_checker import evaluate_secondary_constraint
from engine.metrics import (
    calc_conversion_rate_pct,
    calc_cost_per_outcome_usd,
    calc_cpc_usd,
    calc_cpm_usd,
    calc_ctr_pct,
    calc_interaction_rate_pct,
    calc_net_value_usd,
    calc_projected_outcomes,
    check_window_compatibility,
    validate_delivery_record,
    validate_non_negative,
)
from engine.models import (
    AdScopeAnalytics,
    DeliveryMetrics,
    MetricResult,
    MetricStatus,
)


def extract_question_contribution_terms(question: str) -> dict[str, float]:
    """Parse per-ad signed contribution terms explicitly stated in request question text."""
    lower = question.lower()
    marker = "signed contribution"
    idx = lower.find(marker)
    if idx == -1:
        return {}
    tail = question[idx:]
    matches = re.findall(
        r"\$(\d+(?:\.\d+)?)\s*(?:per\s+qualifying\s+\w+\s+)?for\s+(ad_\d+)",
        tail,
        flags=re.IGNORECASE,
    )
    return {ad_id: float(amount) for amount, ad_id in matches}


def extract_limit_contribution_term(limit: AdLimit | None) -> float | None:
    """Parse signed per-qualifying-order contribution from an eligible AdLimit reason."""
    if limit is None:
        return None
    m = re.search(
        r"Contribution is \$(\d+(?:\.\d+)?)\s+per qualifying",
        limit.reason,
        flags=re.IGNORECASE,
    )
    return float(m.group(1)) if m else None


def detect_allocation_modes(question: str, limits: dict[tuple[str, str], AdLimit]) -> tuple[bool, bool]:
    """Detect (is_block_reservation_mode, is_full_budget_alternative_mode) from request & limits."""
    q_low = question.lower()
    is_full_budget = "full-budget alternatives" in q_low
    is_block = (
        "no partial blocks" in q_low
        or "signed block quotes" in q_low
        or any("no partial placement" in lim.reason.lower() for lim in limits.values())
    )
    return is_block, is_full_budget


def _build_delivery_metrics(
    delivery: DeliveryRecord,
    bundle: CaseEvidenceBundle,
    request: MarketingRequest,
) -> DeliveryMetrics:
    validate_delivery_record(delivery)

    funnel_events: dict[str, int | None] = {}
    for (did, evt), rep in bundle.outcome_reports_latest.items():
        if did == delivery.delivery_id and rep.stage == "funnel":
            funnel_events[evt] = rep.count

    out_rep: OutcomeReport | None = bundle.outcome_reports_latest.get(
        (delivery.delivery_id, request.success_event)
    )
    sec_rep: SecondaryReport | None = bundle.secondary_reports_latest.get(
        (delivery.delivery_id, request.secondary_metric)
    )

    ev_ids = [delivery.delivery_id]
    if out_rep is not None:
        ev_ids.append(out_rep.report_id)
    if sec_rep is not None:
        ev_ids.append(sec_rep.report_id)

    if out_rep is None:
        out_status: MetricStatus = "unavailable"
        qualifying_outcomes = None
        out_settles = None
        mdef = None
    elif out_rep.count is None:
        out_status = "pending"
        qualifying_outcomes = None
        out_settles = out_rep.settles_on
        mdef = out_rep.measurement_definition
    else:
        validate_non_negative(out_rep.count, "outcome_count")
        out_status = "confirmed"
        qualifying_outcomes = out_rep.count
        out_settles = None
        mdef = out_rep.measurement_definition

    sec_check = evaluate_secondary_constraint(
        metric_name=request.secondary_metric,
        operator=request.secondary_operator,
        limit_pct=request.secondary_limit_pct,
        reports=[sec_rep],
        as_of=request.as_of,
    )

    return DeliveryMetrics(
        delivery_id=delivery.delivery_id,
        scope_id=delivery.scope_id,
        ad_id=delivery.ad_id,
        delivery_date=delivery.delivery_date,
        impressions=delivery.impressions,
        clicks=delivery.clicks,
        interactions=delivery.interactions,
        video_starts=delivery.video_starts,
        spend_usd=delivery.spend_usd,
        ctr_pct=calc_ctr_pct(delivery.clicks, delivery.impressions),
        cpc_usd=calc_cpc_usd(delivery.spend_usd, delivery.clicks),
        cpm_usd=calc_cpm_usd(delivery.spend_usd, delivery.impressions),
        interaction_rate_pct=calc_interaction_rate_pct(delivery.interactions, delivery.impressions),
        funnel_events=funnel_events,
        qualifying_outcomes=qualifying_outcomes,
        conversion_rate_pct=calc_conversion_rate_pct(qualifying_outcomes, delivery.clicks),
        cost_per_outcome_usd=calc_cost_per_outcome_usd(delivery.spend_usd, qualifying_outcomes),
        outcome_status=out_status,
        outcome_settles_on=out_settles,
        measurement_definition=mdef,
        secondary=sec_check,
        evidence_ids=ev_ids,
    )


def analyze_objectives(bundle: CaseEvidenceBundle) -> tuple[list[AdScopeAnalytics], list[tuple[str, str]], bool, bool]:
    """Compute primary & secondary analytics per (scope_id, ad_id) and rank eligible candidates."""
    req = bundle.request
    scope_map: dict[str, CaseScope] = {s.scope_id: s for s in bundle.scopes}
    ad_map = {a.ad_id: a for a in bundle.campaign_ads + bundle.peer_ads}
    q_terms = extract_question_contribution_terms(req.question)
    is_block, is_full_budget = detect_allocation_modes(req.question, bundle.ad_limits_latest)
    incentive = req.incentive_cost_usd or 0.0

    grouped_deliveries: dict[tuple[str, str], list[DeliveryRecord]] = {}
    for d in bundle.deliveries:
        grouped_deliveries.setdefault((d.scope_id, d.ad_id), []).append(d)

    analytics_list: list[AdScopeAnalytics] = []
    for (scope_id, ad_id), dels in sorted(grouped_deliveries.items()):
        scope = scope_map[scope_id]
        ad = ad_map[ad_id]
        lim = bundle.ad_limits_latest.get((scope_id, ad_id))

        del_metrics = [_build_delivery_metrics(d, bundle, req) for d in dels]
        out_reps = [bundle.outcome_reports_latest.get((d.delivery_id, req.success_event)) for d in dels]
        sec_reps = [bundle.secondary_reports_latest.get((d.delivery_id, req.secondary_metric)) for d in dels]

        window_warn = check_window_compatibility(sec_reps, out_reps)
        sec_check = evaluate_secondary_constraint(
            metric_name=req.secondary_metric,
            operator=req.secondary_operator,
            limit_pct=req.secondary_limit_pct,
            reports=sec_reps,
            as_of=req.as_of,
            incompatible_window_warning=window_warn,
        )

        total_imp = sum(d.impressions for d in dels)
        total_clicks = sum(d.clicks for d in dels)
        total_spend = round(sum(d.spend_usd for d in dels), 2)
        del_dates = [d.delivery_date for d in dels]

        # Determine outcome status across pooled deliveries
        if window_warn:
            out_status: MetricStatus = "unavailable"
            total_outcomes: int | None = None
            out_settles: date | None = None
        elif any(dm.outcome_status == "pending" for dm in del_metrics):
            out_status = "pending"
            total_outcomes = None
            settles_list = [dm.outcome_settles_on for dm in del_metrics if dm.outcome_settles_on]
            out_settles = max(settles_list) if settles_list else None
        elif any(dm.outcome_status == "unavailable" or dm.qualifying_outcomes is None for dm in del_metrics):
            out_status = "unavailable"
            total_outcomes = None
            out_settles = None
        else:
            out_status = "confirmed"
            total_outcomes = sum(dm.qualifying_outcomes for dm in del_metrics if dm.qualifying_outcomes is not None)
            out_settles = None

        observed_cpo = calc_cost_per_outcome_usd(total_spend, total_outcomes)
        unit_val = (
            req.outcome_value_usd
            if req.outcome_value_usd is not None
            else (q_terms.get(ad_id) or extract_limit_contribution_term(lim))
        )

        # Target block/reservation budget when evaluating projected bookings
        target_block_budget: float | None = None
        if is_full_budget:
            target_block_budget = lim.max_spend_usd if (lim and lim.max_spend_usd is not None) else req.budget_usd
        elif is_block and lim and lim.max_spend_usd is not None:
            target_block_budget = lim.max_spend_usd

        projected_outcomes = (
            calc_projected_outcomes(target_block_budget, total_spend, total_outcomes)
            if (target_block_budget is not None and out_status == "confirmed")
            else None
        )
        projected_net_val = (
            calc_net_value_usd(projected_outcomes, unit_val, target_block_budget, incentive)
            if (projected_outcomes is not None and target_block_budget is not None)
            else None
        )

        # Primary MetricResult
        ev_ids = [d.delivery_id for d in dels] + [r.report_id for r in out_reps if r is not None]
        if lim is not None:
            ev_ids.append(lim.limit_id)

        if req.objective == "cost_per_outcome":
            if out_status != "confirmed":
                primary = MetricResult(
                    name="cost_per_outcome",
                    value=None,
                    unit="USD",
                    status=out_status,
                    settles_on=out_settles,
                    evidence_ids=ev_ids,
                )
            elif observed_cpo is None:
                primary = MetricResult(
                    name="cost_per_outcome",
                    value=None,
                    unit="USD",
                    status="unavailable",
                    evidence_ids=ev_ids,
                    notes="Zero qualifying outcomes; cost per outcome undefined.",
                )
            else:
                primary = MetricResult(
                    name="cost_per_outcome",
                    value=observed_cpo,
                    unit="USD",
                    status="confirmed",
                    evidence_ids=ev_ids,
                )
        elif req.objective == "max_confirmed_outcomes":
            if is_block and projected_outcomes is not None and target_block_budget is not None:
                primary = MetricResult(
                    name="max_confirmed_outcomes",
                    value=float(projected_outcomes),
                    unit="count",
                    status="projected",
                    evidence_ids=ev_ids,
                    notes=(
                        f"Projected floor({target_block_budget} * {total_outcomes} / {total_spend}) "
                        f"from confirmed historical {total_outcomes} outcomes."
                    ),
                )
            else:
                primary = MetricResult(
                    name="max_confirmed_outcomes",
                    value=float(total_outcomes) if total_outcomes is not None else None,
                    unit="count",
                    status=out_status,
                    settles_on=out_settles,
                    evidence_ids=ev_ids,
                )
        else:  # net_value
            if is_full_budget and projected_net_val is not None:
                primary = MetricResult(
                    name="net_value",
                    value=projected_net_val,
                    unit="USD",
                    status="projected",
                    evidence_ids=ev_ids,
                    notes=(
                        f"Projected {projected_outcomes} whole outcomes * "
                        f"(${unit_val} - ${incentive}) - ${target_block_budget}."
                    ),
                )
            else:
                hist_nv = (
                    calc_net_value_usd(total_outcomes, unit_val, total_spend, incentive)
                    if out_status == "confirmed"
                    else None
                )
                p_status: MetricStatus = (
                    "unavailable" if (out_status == "confirmed" and hist_nv is None) else out_status
                )
                primary = MetricResult(
                    name="net_value",
                    value=hist_nv,
                    unit="USD",
                    status=p_status,
                    settles_on=out_settles,
                    evidence_ids=ev_ids,
                )

        # Net value per dollar of observed ad spend (used to rank divisible net_value buys, e.g., case_12)
        nv_per_dollar: float | None = None
        if out_status == "confirmed" and total_spend > 0 and unit_val is not None and total_outcomes is not None:
            hist_nv = calc_net_value_usd(total_outcomes, unit_val, total_spend, incentive)
            if hist_nv is not None:
                nv_per_dollar = round(hist_nv / total_spend, 4)

        # Completeness & funding eligibility
        if window_warn:
            completeness = "partial"
        elif out_status == "confirmed" and sec_check.status == "confirmed":
            completeness = "complete"
        elif out_status == "pending" or sec_check.status == "pending":
            completeness = "pending"
        elif out_status == "unavailable" and sec_check.status == "unavailable":
            completeness = "missing"
        else:
            completeness = "partial"

        reasons: list[str] = []
        if ad.ad_source != "campaign":
            reasons.append("Peer ad cannot receive client spend.")
        if scope.eligible != 1:
            reasons.append(f"Scope {scope_id} is ineligible.")
        if scope.max_spend_usd is not None and scope.max_spend_usd <= 0:
            reasons.append(f"Scope {scope_id} max_spend_usd is 0.")
        if lim is not None and lim.max_spend_usd is not None and lim.max_spend_usd <= 0:
            reasons.append(f"Ad limit {lim.limit_id} caps spend at 0.")
        if lim is not None and lim.remaining_capacity is not None and lim.remaining_capacity <= 0:
            reasons.append(f"Ad limit {lim.limit_id} remaining_capacity is 0.")
        if primary.status not in ("confirmed", "projected") or primary.value is None:
            reasons.append(f"Primary metric status is {primary.status}.")
        if sec_check.status != "confirmed" or sec_check.meets_limit is not True:
            reasons.append(f"Secondary constraint not cleared (status={sec_check.status}, meets_limit={sec_check.meets_limit}).")
        if is_full_budget and (projected_net_val is None or projected_net_val <= 0):
            reasons.append("Full-budget alternative does not offer positive projected net value.")
        if req.objective == "net_value" and not is_full_budget and nv_per_dollar is not None and nv_per_dollar <= 0:
            reasons.append("Non-positive net value per ad dollar.")

        analytics_list.append(
            AdScopeAnalytics(
                case_id=req.case_id,
                ad_id=ad_id,
                scope_id=scope_id,
                ad_source=ad.ad_source,
                scope_eligible=bool(scope.eligible == 1),
                delivery_ids=[d.delivery_id for d in dels],
                reporting_window_start=min(del_dates),
                reporting_window_end=max(del_dates),
                secondary_window_days=sec_check.window_days,
                impressions=total_imp,
                clicks=total_clicks,
                spend_usd=total_spend,
                ctr_pct=calc_ctr_pct(total_clicks, total_imp),
                cpc_usd=calc_cpc_usd(total_spend, total_clicks),
                cpm_usd=calc_cpm_usd(total_spend, total_imp),
                qualifying_outcomes=total_outcomes,
                conversion_rate_pct=calc_conversion_rate_pct(total_outcomes, total_clicks),
                observed_cpo_usd=observed_cpo,
                unit_contribution_usd=unit_val,
                incentive_cost_usd=incentive,
                projected_outcomes=projected_outcomes,
                projected_net_value_usd=projected_net_val,
                net_value_per_ad_dollar=nv_per_dollar,
                primary_metric=primary,
                secondary_constraint=sec_check,
                deliveries=del_metrics,
                data_completeness=completeness,
                incompatible_window_warning=window_warn,
                eligible_for_funding=len(reasons) == 0,
                ineligibility_reasons=reasons,
                evidence_ids=sorted(set(ev_ids + sec_check.evidence_ids)),
            )
        )

    # Rank strictly eligible candidates
    eligible = [a for a in analytics_list if a.eligible_for_funding]

    def _rank_key(item: AdScopeAnalytics) -> tuple:
        cpo = item.observed_cpo_usd if item.observed_cpo_usd is not None else float("inf")
        if req.objective == "cost_per_outcome":
            return (cpo, -(item.qualifying_outcomes or 0), item.scope_id, item.ad_id)
        if req.objective == "max_confirmed_outcomes":
            score = item.projected_outcomes if (is_block and item.projected_outcomes is not None) else (item.qualifying_outcomes or 0)
            return (-score, cpo, item.scope_id, item.ad_id)
        # net_value
        if is_full_budget:
            nv = item.projected_net_value_usd if item.projected_net_value_usd is not None else float("-inf")
            return (-nv, cpo, item.scope_id, item.ad_id)
        nv_rate = item.net_value_per_ad_dollar if item.net_value_per_ad_dollar is not None else float("-inf")
        return (-nv_rate, cpo, item.scope_id, item.ad_id)

    ranked = [(a.scope_id, a.ad_id) for a in sorted(eligible, key=_rank_key)]
    return analytics_list, ranked, is_block, is_full_budget

