"""Historical trend, A/B test, video segment, peer benchmark, and cutoff provenance analyzer."""

from __future__ import annotations

from collections import defaultdict

from campaigniq.models import ABTestArmRow, CaseEvidenceBundle
from engine.constraint_checker import evaluate_secondary_constraint
from engine.metrics import (
    calc_cost_per_outcome_usd,
    calc_cta_per_100_starts,
    calc_ctr_pct,
    calc_net_value_usd,
    calc_video_retention_pct,
    check_window_compatibility,
)
from engine.models import (
    ABComparisonArmSummary,
    ABComparisonSummary,
    HistoricalTrendSummary,
    MetricResult,
    MetricStatus,
    PeerBenchmarkSummary,
    SnapshotRevisionNote,
    VideoSegmentSummary,
)
from engine.objective_analyzer import extract_question_contribution_terms


def _format_ms(ms: int) -> str:
    """Format milliseconds into MM:SS or MM:SS.d matching sample_output.csv style."""
    total_sec = ms / 1000.0
    mins = int(total_sec // 60)
    rem = total_sec - mins * 60
    if abs(rem - round(rem)) < 1e-6:
        return f"{mins:02d}:{int(round(rem)):02d}"
    return f"{mins:02d}:{rem:04.1f}"


def validate_cutoff_and_provenance(
    bundle: CaseEvidenceBundle,
) -> tuple[dict[str, str], list[SnapshotRevisionNote], list[str]]:
    """Verify as_of cutoffs on retrieved records, capture provenance, and record snapshot revisions."""
    as_of = bundle.request.as_of
    provenance: dict[str, str] = {
        bundle.request.case_id: f"Request as_of={as_of.isoformat()}, budget=${bundle.request.budget_usd}"
    }
    issues: list[str] = []

    for s in bundle.scopes:
        provenance[s.scope_id] = (
            f"Scope ({s.country}/{s.region or 'N/A'}, {s.channel}, eligible={s.eligible}, max_spend={s.max_spend_usd})"
        )
    for d in bundle.deliveries + bundle.peer_deliveries:
        if d.delivery_date > as_of:
            issues.append(f"Cutoff violation: delivery {d.delivery_id} date {d.delivery_date} > {as_of}")
        provenance[d.delivery_id] = (
            f"Delivery {d.ad_id} in {d.scope_id} on {d.delivery_date.isoformat()} (spend=${d.spend_usd}, imp={d.impressions}, clicks={d.clicks})"
        )
    for r in bundle.outcome_reports_latest.values():
        if r.reported_on > as_of:
            issues.append(f"Cutoff violation: outcome {r.report_id} reported {r.reported_on} > {as_of}")
        provenance[r.report_id] = (
            f"Outcome {r.event}={r.count} (status={'pending' if r.count is None else 'confirmed'}, reported {r.reported_on.isoformat()})"
        )
    for r in bundle.secondary_reports_latest.values():
        if r.reported_on > as_of:
            issues.append(f"Cutoff violation: secondary {r.report_id} reported {r.reported_on} > {as_of}")
        provenance[r.report_id] = (
            f"Secondary {r.metric}={r.numerator}/{r.denominator} over {r.window_days}d (reported {r.reported_on.isoformat()})"
        )
    for lim in bundle.ad_limits_latest.values():
        if lim.effective_on > as_of or lim.reported_on > as_of:
            issues.append(f"Cutoff violation: ad_limit {lim.limit_id} > {as_of}")
        provenance[lim.limit_id] = f"Ad limit ({lim.scope_id}, {lim.ad_id}): max_spend={lim.max_spend_usd}, cap={lim.remaining_capacity}"
    for ab in bundle.ab_test_rows:
        if ab.reported_on > as_of:
            issues.append(f"Cutoff violation: ab_test {ab.comparison_id} > {as_of}")
        provenance[ab.comparison_id] = f"A/B test {ab.comparison_id} reported {ab.reported_on.isoformat()}"
    for vs in bundle.video_segments:
        if vs.reported_on > as_of:
            issues.append(f"Cutoff violation: video_segment {vs.segment_report_id} > {as_of}")
        provenance[vs.segment_report_id] = (
            f"Video segment {_format_ms(vs.segment_start_ms)}–{_format_ms(vs.segment_end_ms)} on {vs.delivery_id}"
        )

    # Detect superseded snapshots before as_of
    revisions: list[SnapshotRevisionNote] = []

    out_groups = defaultdict(list)
    for r in bundle.outcome_reports_history:
        out_groups[(r.delivery_id, r.event)].append(r)
    for key, hist in out_groups.items():
        if len(hist) > 1 and key in bundle.outcome_reports_latest:
            chosen = bundle.outcome_reports_latest[key]
            revisions.append(
                SnapshotRevisionNote(
                    record_type="outcome_report",
                    target_id=f"{key[0]}:{key[1]}",
                    chosen_id=chosen.report_id,
                    chosen_date=chosen.reported_on,
                    superseded_ids=[h.report_id for h in hist if h.report_id != chosen.report_id],
                )
            )

    sec_groups = defaultdict(list)
    for r in bundle.secondary_reports_history:
        sec_groups[(r.delivery_id, r.metric)].append(r)
    for key, hist in sec_groups.items():
        if len(hist) > 1 and key in bundle.secondary_reports_latest:
            chosen = bundle.secondary_reports_latest[key]
            revisions.append(
                SnapshotRevisionNote(
                    record_type="secondary_report",
                    target_id=f"{key[0]}:{key[1]}",
                    chosen_id=chosen.report_id,
                    chosen_date=chosen.reported_on,
                    superseded_ids=[h.report_id for h in hist if h.report_id != chosen.report_id],
                )
            )

    lim_groups = defaultdict(list)
    for l in bundle.ad_limits_history:
        lim_groups[(l.scope_id, l.ad_id)].append(l)
    for key, hist in lim_groups.items():
        if len(hist) > 1 and key in bundle.ad_limits_latest:
            chosen = bundle.ad_limits_latest[key]
            revisions.append(
                SnapshotRevisionNote(
                    record_type="ad_limit",
                    target_id=f"{key[0]}:{key[1]}",
                    chosen_id=chosen.limit_id,
                    chosen_date=chosen.effective_on,
                    superseded_ids=[h.limit_id for h in hist if h.limit_id != chosen.limit_id],
                )
            )

    return provenance, revisions, issues


def analyze_ab_tests(bundle: CaseEvidenceBundle) -> list[ABComparisonSummary]:
    """Summarize completed A/B tests available at as_of without conflating incompatible windows."""
    req = bundle.request
    del_map = {d.delivery_id: d for d in bundle.deliveries + bundle.peer_deliveries}
    q_terms = extract_question_contribution_terms(req.question)

    by_comp: dict[str, list[ABTestArmRow]] = defaultdict(list)
    for row in bundle.ab_test_rows:
        by_comp[row.comparison_id].append(row)

    summaries: list[ABComparisonSummary] = []
    for comp_id, rows in sorted(by_comp.items()):
        by_arm: dict[str, list[ABTestArmRow]] = defaultdict(list)
        for r in rows:
            by_arm[r.arm_id].append(r)

        arm_summaries: list[ABComparisonArmSummary] = []
        ev_ids = [comp_id]
        for arm_id, arm_rows in sorted(by_arm.items()):
            dids = [r.delivery_id for r in arm_rows]
            dels = [del_map[did] for did in dids if did in del_map]
            out_reps = [bundle.outcome_reports_latest.get((did, req.success_event)) for did in dids]
            sec_reps = [bundle.secondary_reports_latest.get((did, req.secondary_metric)) for did in dids]

            pool_warn = check_window_compatibility(sec_reps, out_reps)
            sec_check = evaluate_secondary_constraint(
                metric_name=req.secondary_metric,
                operator=req.secondary_operator,
                limit_pct=req.secondary_limit_pct,
                reports=sec_reps,
                as_of=req.as_of,
                incompatible_window_warning=pool_warn,
            )

            spend = round(sum(d.spend_usd for d in dels), 2)
            imp = sum(d.impressions for d in dels)
            clicks = sum(d.clicks for d in dels)
            ad_ids = sorted({d.ad_id for d in dels})
            scope_ids = sorted({d.scope_id for d in dels})
            arm_ev = dids + [o.report_id for o in out_reps if o] + sec_check.evidence_ids

            if pool_warn or any(o is None for o in out_reps) or not out_reps:
                q_total = None
                p_status: MetricStatus = "unavailable"
            elif any(o.count is None for o in out_reps if o):
                q_total = None
                p_status = "pending"
            else:
                q_total = sum(o.count for o in out_reps if o and o.count is not None)
                p_status = "confirmed"

            if req.objective == "cost_per_outcome":
                p_val = calc_cost_per_outcome_usd(spend, q_total) if p_status == "confirmed" else None
                primary = MetricResult(
                    name="cost_per_outcome",
                    value=p_val,
                    unit="USD",
                    status="unavailable" if (p_status == "confirmed" and p_val is None) else p_status,
                    evidence_ids=arm_ev,
                )
            elif req.objective == "max_confirmed_outcomes":
                primary = MetricResult(
                    name="max_confirmed_outcomes",
                    value=float(q_total) if q_total is not None else None,
                    unit="count",
                    status=p_status,
                    evidence_ids=arm_ev,
                )
            else:
                unit_val = req.outcome_value_usd or (q_terms.get(ad_ids[0]) if len(ad_ids) == 1 else None)
                nv = calc_net_value_usd(q_total, unit_val, spend, req.incentive_cost_usd or 0.0) if p_status == "confirmed" else None
                primary = MetricResult(
                    name="net_value",
                    value=nv,
                    unit="USD",
                    status="unavailable" if (p_status == "confirmed" and nv is None) else p_status,
                    evidence_ids=arm_ev,
                )

            ev_ids.extend(arm_ev)
            arm_summaries.append(
                ABComparisonArmSummary(
                    arm_id=arm_id,
                    delivery_ids=dids,
                    ad_ids=ad_ids,
                    scope_ids=scope_ids,
                    spend_usd=spend,
                    impressions=imp,
                    clicks=clicks,
                    ctr_pct=calc_ctr_pct(clicks, imp),
                    qualifying_outcomes=q_total,
                    primary_metric=primary,
                    secondary_constraint=sec_check,
                    pooled_cleanly=pool_warn is None,
                    pooling_warning=pool_warn,
                    evidence_ids=sorted(set(arm_ev)),
                )
            )

        is_complete = all(
            a.primary_metric.status == "confirmed" and a.secondary_constraint.status == "confirmed"
            for a in arm_summaries
        )
        passing = [a.arm_id for a in arm_summaries if a.secondary_constraint.meets_limit is True]
        best_arm = None
        if passing:
            passing_arms = [a for a in arm_summaries if a.arm_id in passing and a.primary_metric.value is not None]
            if passing_arms:
                if req.objective == "cost_per_outcome":
                    best_arm = min(passing_arms, key=lambda a: a.primary_metric.value or float("inf")).arm_id
                else:
                    best_arm = max(passing_arms, key=lambda a: a.primary_metric.value or float("-inf")).arm_id

        # Combine descriptive fields across arm rows cleanly
        rep_row = rows[0]
        changed_texts = " | ".join(dict.fromkeys(r.changed_element for r in rows))
        summaries.append(
            ABComparisonSummary(
                comparison_id=comp_id,
                reported_on=max(r.reported_on for r in rows),
                assignment_method=" | ".join(dict.fromkeys(r.assignment_method for r in rows)),
                changed_element=changed_texts,
                held_fixed=rep_row.held_fixed,
                arms=arm_summaries,
                is_complete=is_complete,
                passing_arm_ids=passing,
                best_passing_arm_id=best_arm,
                evidence_ids=sorted(set(ev_ids)),
            )
        )

    return summaries


def analyze_history(bundle: CaseEvidenceBundle) -> tuple[HistoricalTrendSummary, dict[str, str], list[str]]:
    """Build historical trends, A/B summaries, video segment insights, peer benchmarks, and provenance."""
    provenance, revisions, issues = validate_cutoff_and_provenance(bundle)
    ab_tests = analyze_ab_tests(bundle)

    del_map = {d.delivery_id: d for d in bundle.deliveries + bundle.peer_deliveries}
    ad_map = {a.ad_id: a for a in bundle.campaign_ads + bundle.peer_ads}
    req = bundle.request

    vsm_summaries = []
    for vs in bundle.video_segments:
        d = del_map.get(vs.delivery_id)
        if d is None:
            continue
        vsm_summaries.append(
            VideoSegmentSummary(
                segment_report_id=vs.segment_report_id,
                delivery_id=vs.delivery_id,
                ad_id=d.ad_id,
                segment_start_ms=vs.segment_start_ms,
                segment_end_ms=vs.segment_end_ms,
                timestamp_range=f"{_format_ms(vs.segment_start_ms)}–{_format_ms(vs.segment_end_ms)}",
                playbacks_at_start=vs.playbacks_at_start,
                playbacks_at_end=vs.playbacks_at_end,
                retention_pct=calc_video_retention_pct(vs.playbacks_at_start, vs.playbacks_at_end),
                cta_clicks=vs.cta_clicks,
                cta_per_100_starts=calc_cta_per_100_starts(vs.cta_clicks, vs.playbacks_at_start),
                reported_on=vs.reported_on,
            )
        )

    peer_summaries = []
    for pd in bundle.peer_deliveries:
        ad = ad_map[pd.ad_id]
        out = bundle.outcome_reports_latest.get((pd.delivery_id, req.success_event))
        sec = bundle.secondary_reports_latest.get((pd.delivery_id, req.secondary_metric))
        q_cnt = out.count if out else None
        sec_val = None
        if sec and sec.numerator is not None and sec.denominator and sec.denominator > 0:
            sec_val = round(100.0 * sec.numerator / sec.denominator, 2)
        notes = ["Peer ad on non-client scope (case_id IS NULL); cannot receive client budget."]
        if out is None:
            notes.append("Peer outcome event differs from client success_event; not directly comparable.")
        peer_summaries.append(
            PeerBenchmarkSummary(
                ad_id=pd.ad_id,
                brand=ad.brand,
                scope_id=pd.scope_id,
                delivery_id=pd.delivery_id,
                delivery_date=pd.delivery_date,
                spend_usd=pd.spend_usd,
                impressions=pd.impressions,
                clicks=pd.clicks,
                ctr_pct=calc_ctr_pct(pd.clicks, pd.impressions),
                qualifying_outcomes=q_cnt,
                cost_per_outcome_usd=calc_cost_per_outcome_usd(pd.spend_usd, q_cnt),
                secondary_value_pct=sec_val,
                secondary_window_days=sec.window_days if sec else None,
                comparability_notes=notes,
                evidence_ids=[pd.delivery_id]
                + ([out.report_id] if out else [])
                + ([sec.report_id] if sec else []),
            )
        )

    warnings: list[str] = []
    for ab in ab_tests:
        for arm in ab.arms:
            if arm.pooling_warning:
                warnings.append(f"{ab.comparison_id}/{arm.arm_id}: {arm.pooling_warning}")

    summary = HistoricalTrendSummary(
        completed_ab_tests=ab_tests,
        video_segment_insights=vsm_summaries,
        peer_benchmarks=peer_summaries,
        snapshot_revisions=revisions,
        warnings=warnings,
    )
    return summary, provenance, issues

