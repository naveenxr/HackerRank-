"""Comprehensive unit and integration tests for Phase 3 Analytics Engine."""

from __future__ import annotations

import csv
import json
import math
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from campaigniq.config import DATASET_DIR
from campaigniq.models import OutcomeReport, SecondaryReport
from campaigniq.retrieval import RetrievalEngine
from engine.analyzer import analyze_case
from engine.constraint_checker import evaluate_secondary_constraint
from engine.metrics import (
    calc_conversion_rate_pct,
    calc_cost_per_outcome_usd,
    calc_cpc_usd,
    calc_cpm_usd,
    calc_cta_per_100_starts,
    calc_ctr_pct,
    calc_net_value_usd,
    calc_projected_outcomes,
    calc_secondary_rate_pct,
    calc_video_retention_pct,
    check_window_compatibility,
)


@pytest.fixture(scope="module")
def engine() -> RetrievalEngine:
    eng = RetrievalEngine()
    yield eng
    eng.close()


def test_normal_metric_calculations() -> None:
    assert calc_ctr_pct(168, 6400) == 2.62
    assert calc_cpc_usd(72.0, 168) == 0.43
    assert calc_cpm_usd(72.0, 6400) == 11.25
    assert calc_conversion_rate_pct(12, 168) == 7.14
    assert calc_cost_per_outcome_usd(72.0, 12) == 6.0
    assert calc_net_value_usd(16, 42.0, 52.0) == 620.0
    assert calc_net_value_usd(10, 9.20, 135.0, incentive_cost_usd=0.55) == -48.5
    assert calc_projected_outcomes(135.0, 1024.2, 160) == 21
    assert calc_secondary_rate_pct(1, 30) == 3.33
    assert calc_video_retention_pct(1180, 690) == 58.47
    assert calc_cta_per_100_starts(29, 549) == 5.28


def test_zero_impressions_clicks_and_outcomes() -> None:
    assert calc_ctr_pct(0, 0) is None
    assert calc_cpm_usd(10.0, 0) is None
    assert calc_cpc_usd(10.0, 0) is None
    assert calc_conversion_rate_pct(5, 0) is None
    assert calc_cost_per_outcome_usd(72.0, 0) is None
    assert calc_secondary_rate_pct(0, 0) is None
    assert calc_cta_per_100_starts(0, 0) is None


def test_missing_and_pending_secondary_reports() -> None:
    as_of = date(2026, 6, 5)

    # Missing secondary report -> unavailable, meets_limit=None (never True)
    res_missing = evaluate_secondary_constraint("uninstall_rate", "<=", 10.0, [None], as_of)
    assert res_missing.status == "unavailable"
    assert res_missing.meets_limit is None

    # Pending secondary report -> pending, meets_limit=None
    pending_rep = SecondaryReport(
        report_id="secondary-report_04",
        delivery_id="delivery_04",
        metric="seven_day_uninstall_rate",
        numerator=None,
        denominator=28,
        window_days=7,
        reported_on=date(2026, 6, 5),
        settles_on=date(2026, 6, 8),
    )
    res_pending = evaluate_secondary_constraint("seven_day_uninstall_rate", "<=", 10.0, [pending_rep], as_of)
    assert res_pending.status == "pending"
    assert res_pending.meets_limit is None
    assert res_pending.settles_on == date(2026, 6, 8)


def test_future_dated_evidence_rejected() -> None:
    future_rep = SecondaryReport(
        report_id="secondary-report_999",
        delivery_id="delivery_1",
        metric="return_rate",
        numerator=1,
        denominator=50,
        window_days=7,
        reported_on=date(2026, 6, 10),
        settles_on=None,
    )
    with pytest.raises(ValueError, match="exceeds as_of"):
        evaluate_secondary_constraint("return_rate", "<=", 10.0, [future_rep], date(2026, 6, 5))


def test_incompatible_reporting_periods() -> None:
    r3 = SecondaryReport(
        report_id="sr_1",
        delivery_id="d_1",
        metric="return_rate",
        numerator=1,
        denominator=20,
        window_days=3,
        reported_on=date(2026, 6, 1),
    )
    r7 = SecondaryReport(
        report_id="sr_2",
        delivery_id="d_2",
        metric="return_rate",
        numerator=1,
        denominator=20,
        window_days=7,
        reported_on=date(2026, 6, 1),
    )
    warn = check_window_compatibility([r3, r7], [None, None])
    assert warn is not None
    res = evaluate_secondary_constraint("return_rate", "<=", 10.0, [r3, r7], date(2026, 6, 5), warn)
    assert res.status == "unavailable"
    assert res.meets_limit is None

    o1 = OutcomeReport(
        report_id="or_1",
        delivery_id="d_1",
        event="order",
        stage="outcome",
        count=10,
        reported_on=date(2026, 6, 1),
        measurement_definition="Def A",
    )
    o2 = OutcomeReport(
        report_id="or_2",
        delivery_id="d_2",
        event="order",
        stage="outcome",
        count=10,
        reported_on=date(2026, 6, 1),
        measurement_definition="Def B",
    )
    assert check_window_compatibility([r7, r7], [o1, o2]) is not None


def test_invalid_numerical_values_raise() -> None:
    with pytest.raises(ValueError):
        calc_ctr_pct(-1, 100)
    with pytest.raises(ValueError):
        calc_cpc_usd(float("nan"), 10)
    with pytest.raises(ValueError):
        calc_net_value_usd(5, float("inf"), 10.0)
    with pytest.raises(ValueError):
        calc_secondary_rate_pct(15, 10)
    with pytest.raises(ValueError):
        calc_video_retention_pct(50, 60)


def test_latest_snapshot_and_secondary_thresholds(engine: RetrievalEngine) -> None:
    samples = {r.case_id: r for r in engine.load_requests("sample_marketing_requests.csv")}
    scored = {r.case_id: r for r in engine.load_requests("marketing_requests.csv")}

    # case_01: Boston video fails <= 10% (12%), Boston text passes (4%), Seattle video passes (3.33%), Seattle text pending
    rep01 = analyze_case(engine.retrieve_case(samples["case_01"]))
    by_key01 = {(a.scope_id, a.ad_id): a for a in rep01.ad_scope_analytics}
    assert by_key01[("scope_110", "ad_13")].secondary_constraint.meets_limit is False
    assert by_key01[("scope_110", "ad_12")].secondary_constraint.meets_limit is True
    assert by_key01[("scope_29", "ad_13")].secondary_constraint.meets_limit is True
    assert by_key01[("scope_29", "ad_12")].secondary_constraint.status == "pending"
    assert by_key01[("scope_29", "ad_12")].secondary_constraint.meets_limit is None
    assert len(rep01.historical_summary.completed_ab_tests) == 1
    assert rep01.historical_summary.completed_ab_tests[0].best_passing_arm_id == "arm_02"

    # case_11: >= 92% floor violation (ad_48 20/25 = 80%, gap = -12.0 pp)
    rep11 = analyze_case(engine.retrieve_case(samples["case_11"]))
    by_key11 = {(a.scope_id, a.ad_id): a for a in rep11.ad_scope_analytics}
    assert by_key11[("scope_17", "ad_48")].secondary_constraint.value_pct == 80.0
    assert by_key11[("scope_17", "ad_48")].secondary_constraint.gap_pct_points == -12.0
    assert by_key11[("scope_17", "ad_48")].secondary_constraint.meets_limit is False

    # case_25: exact boundary 47/50 = 94.0% >= 94.0% passes
    rep25 = analyze_case(engine.retrieve_case(samples["case_25"]))
    by_key25 = {(a.scope_id, a.ad_id): a for a in rep25.ad_scope_analytics}
    assert by_key25[("scope_94", "ad_113")].secondary_constraint.meets_limit is True

    # case_54: snapshot revision tracked & block projection uses latest count=108
    rep54 = analyze_case(engine.retrieve_case(scored["case_54"]))
    assert len(rep54.historical_summary.snapshot_revisions) >= 1
    assert rep54.is_block_reservation_mode is True


def test_all_37_sample_decision_metrics_match_sample_output(engine: RetrievalEngine) -> None:
    with (DATASET_DIR / "sample_output.csv").open("r", encoding="utf-8", newline="") as f:
        sout = {r["case_id"]: r for r in csv.DictReader(f)}

    samples = engine.load_requests("sample_marketing_requests.csv")
    for req in samples:
        report = analyze_case(engine.retrieve_case(req))
        assert not report.validation_issues, f"Validation issues in {req.case_id}: {report.validation_issues}"
        by_key = {(a.scope_id, a.ad_id): a for a in report.ad_scope_analytics}

        expected_dms = json.loads(sout[req.case_id]["decision_metrics_json"])
        for dm in expected_dms:
            key = (dm["scope"]["scope_id"], dm["ad_variant_id"])
            actual = by_key[key]
            exp_p = dm["primary"]
            exp_s = dm["secondary"]

            assert actual.primary_metric.status == exp_p["status"], f"{req.case_id} {key} primary status"
            if exp_p["value"] is not None:
                assert actual.primary_metric.value == pytest.approx(exp_p["value"], abs=1e-2)
            else:
                assert actual.primary_metric.value is None

            assert actual.secondary_constraint.status == exp_s["status"], f"{req.case_id} {key} secondary status"
            assert actual.secondary_constraint.meets_limit is exp_s["meets_limit"]
            if exp_s["value"] is not None:
                assert actual.secondary_constraint.value_pct == pytest.approx(exp_s["value"], abs=1e-2)
            else:
                assert actual.secondary_constraint.value_pct is None


def test_full_500_scored_cases_analytics_integration(engine: RetrievalEngine) -> None:
    scored = engine.load_requests("marketing_requests.csv")
    assert len(scored) == 500
    for req in scored:
        report = analyze_case(engine.retrieve_case(req))
        assert report.case_id == req.case_id
        assert not report.validation_issues, f"Unexpected issues in {req.case_id}: {report.validation_issues}"
        # Verify net_value cases always resolve unit_contribution_usd on eligible scopes
        if req.objective == "net_value":
            for item in report.ad_scope_analytics:
                if item.scope_eligible:
                    assert item.unit_contribution_usd is not None, (
                        f"Missing unit contribution in {req.case_id} ({item.scope_id}, {item.ad_id})"
                    )
