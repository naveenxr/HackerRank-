"""Comprehensive unit and integration tests for Phase 5 Budget Optimization Engine."""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agents.recommendation_agent import RecommendationAgent
from campaigniq.config import DATASET_DIR
from campaigniq.models import AdLimit, SecondaryReport
from campaigniq.retrieval import RetrievalEngine
from engine.analyzer import analyze_case
from engine.budget_validator import AllocationDecision, validate_budget_plan
from engine.candidate_generator import generate_candidates
from engine.optimizer import optimize_budget


@pytest.fixture(scope="module")
def engine() -> RetrievalEngine:
    eng = RetrievalEngine()
    yield eng
    eng.close()


def test_normal_and_capped_allocations(engine: RetrievalEngine) -> None:
    samples = {r.case_id: r for r in engine.load_requests("sample_marketing_requests.csv")}

    # case_01: Boston ad_12 capped at $55, Seattle ad_13 capped at $110, $15 unallocated
    b01 = engine.retrieve_case(samples["case_01"])
    a01 = analyze_case(b01)
    p01 = optimize_budget(b01, a01)
    assert p01.validation_report.valid is True
    assert {(a.scope_id, a.ad_variant_id): a.allocation_usd for a in p01.allocations} == {
        ("scope_29", "ad_13"): 110.0,
        ("scope_110", "ad_12"): 55.0,
    }
    assert p01.unallocated_budget_usd == 15.0

    # case_16: ad_69 in scope_93 capped at $30, leaving $45 of scope_93's $75 cap for ad_70
    b16 = engine.retrieve_case(samples["case_16"])
    p16 = optimize_budget(b16, analyze_case(b16))
    assert {(a.scope_id, a.ad_variant_id): a.allocation_usd for a in p16.allocations} == {
        ("scope_93", "ad_69"): 30.0,
        ("scope_121", "ad_70"): 89.0,
        ("scope_93", "ad_70"): 45.0,
    }
    assert p16.unallocated_budget_usd == 36.0


def test_no_eligible_ads_and_zero_budget(engine: RetrievalEngine) -> None:
    samples = {r.case_id: r for r in engine.load_requests("sample_marketing_requests.csv")}

    # case_13: no eligible candidates -> entire $200 unallocated
    b13 = engine.retrieve_case(samples["case_13"])
    p13 = optimize_budget(b13, analyze_case(b13))
    assert p13.allocations == []
    assert p13.unallocated_budget_usd == 200.0
    assert p13.validation_report.valid is True

    # case_34: zero budget -> empty allocations, $0 unallocated
    b34 = engine.retrieve_case(samples["case_34"])
    p34 = optimize_budget(b34, analyze_case(b34))
    assert p34.allocations == []
    assert p34.unallocated_budget_usd == 0.0


def test_secondary_failure_insufficient_and_missing_evidence(engine: RetrievalEngine) -> None:
    samples = {r.case_id: r for r in engine.load_requests("sample_marketing_requests.csv")}
    b01 = engine.retrieve_case(samples["case_01"])

    # Simulate missing all deliveries -> missing historical evidence leaves full budget unallocated
    b_missing = b01.model_copy(deep=True)
    b_missing.deliveries = []
    p_missing = optimize_budget(b_missing, analyze_case(b_missing))
    assert p_missing.allocations == []
    assert p_missing.unallocated_budget_usd == b01.request.budget_usd

    # Verify insufficient evidence (pending Seattle ad_12) vs hard rejection (Boston ad_13) in case_01
    p01 = optimize_budget(b01, analyze_case(b01))
    by_pair = {(c.scope_id, c.ad_id): c for c in p01.candidates}
    assert by_pair[("scope_29", "ad_12")].status == "insufficient_evidence"
    assert by_pair[("scope_110", "ad_13")].status == "rejected"


def test_remaining_capacity_enforced(engine: RetrievalEngine) -> None:
    samples = {r.case_id: r for r in engine.load_requests("sample_marketing_requests.csv")}
    b01 = engine.retrieve_case(samples["case_01"])
    b_cap = b01.model_copy(deep=True)

    # Cap Seattle ad_13 remaining_capacity to 5 outcomes ($6 CPO * 5 = $30 max spend)
    b_cap.ad_limits_latest[("scope_29", "ad_13")] = AdLimit(
        limit_id="ad-limit_test_cap",
        scope_id="scope_29",
        ad_id="ad_13",
        max_spend_usd=110.0,
        remaining_capacity=5,
        effective_on=b_cap.request.as_of,
        reported_on=b_cap.request.as_of,
        reason="Test capacity cap of 5 orders.",
    )
    p_cap = optimize_budget(b_cap, analyze_case(b_cap))
    alloc_map = {(a.scope_id, a.ad_variant_id): a.allocation_usd for a in p_cap.allocations}
    assert alloc_map[("scope_29", "ad_13")] == 30.0


def test_incompatible_windows_prevent_funding(engine: RetrievalEngine) -> None:
    scored = {r.case_id: r for r in engine.load_requests("marketing_requests.csv")}
    # case_107 has 2 deliveries on ('scope_160', 'ad_156')
    b107 = engine.retrieve_case(scored["case_107"])
    b_incompat = b107.model_copy(deep=True)
    # Give the second delivery a different window_days
    d2_id = "delivery_575"
    old_rep = b_incompat.secondary_reports_latest[(d2_id, b_incompat.request.secondary_metric)]
    b_incompat.secondary_reports_latest[(d2_id, b_incompat.request.secondary_metric)] = SecondaryReport(
        report_id=old_rep.report_id,
        delivery_id=old_rep.delivery_id,
        metric=old_rep.metric,
        numerator=old_rep.numerator,
        denominator=old_rep.denominator,
        window_days=14,
        reported_on=old_rep.reported_on,
        settles_on=old_rep.settles_on,
    )
    p_incompat = optimize_budget(b_incompat, analyze_case(b_incompat))
    by_pair = {(c.scope_id, c.ad_id): c for c in p_incompat.candidates}
    assert by_pair[("scope_160", "ad_156")].status == "insufficient_evidence"
    assert all(a.ad_variant_id != "ad_156" or a.scope_id != "scope_160" for a in p_incompat.allocations)


def test_indivisible_blocks_and_full_budget_alternatives(engine: RetrievalEngine) -> None:
    scored = {r.case_id: r for r in engine.load_requests("marketing_requests.csv")}

    # case_54: indivisible block max_confirmed_outcomes -> ad_41 ($150 -> 11) beats ad_42 ($71 -> 7), $10 unallocated
    b54 = engine.retrieve_case(scored["case_54"])
    p54 = optimize_budget(b54, analyze_case(b54))
    assert p54.algorithm_used == "discrete_indivisible_selection"
    assert len(p54.allocations) == 1
    assert p54.allocations[0].ad_variant_id == "ad_41"
    assert p54.allocations[0].allocation_usd == 150.0
    assert p54.unallocated_budget_usd == 10.0

    # case_59: full-budget net_value alternative -> ad_101 ($46.65) beats ad_102 ($26.00)
    b59 = engine.retrieve_case(scored["case_59"])
    p59 = optimize_budget(b59, analyze_case(b59))
    assert len(p59.allocations) == 1
    assert p59.allocations[0].ad_variant_id == "ad_101"
    assert p59.allocations[0].allocation_usd == 135.0
    assert p59.unallocated_budget_usd == 0.0


def test_budget_validator_rejects_duplicates_overflow_and_ineligible(engine: RetrievalEngine) -> None:
    samples = {r.case_id: r for r in engine.load_requests("sample_marketing_requests.csv")}
    b01 = engine.retrieve_case(samples["case_01"])
    a01 = analyze_case(b01)
    cands = generate_candidates(b01, a01)

    # Duplicate allocation
    dup = [
        AllocationDecision(ad_variant_id="ad_13", scope_id="scope_29", allocation_usd=50.0),
        AllocationDecision(ad_variant_id="ad_13", scope_id="scope_29", allocation_usd=50.0),
    ]
    v_dup = validate_budget_plan(dup, 80.0, b01, a01, cands)
    assert v_dup.valid is False
    assert any("Duplicate" in v for v in v_dup.violations)

    # Overflow + wrong reconciliation
    ovf = [AllocationDecision(ad_variant_id="ad_13", scope_id="scope_29", allocation_usd=150.0)]
    v_ovf = validate_budget_plan(ovf, 30.0, b01, a01, cands)
    assert v_ovf.valid is False

    # Secondary failure candidate
    bad_sec = [AllocationDecision(ad_variant_id="ad_13", scope_id="scope_110", allocation_usd=50.0)]
    v_sec = validate_budget_plan(bad_sec, 130.0, b01, a01, cands)
    assert v_sec.valid is False


def test_all_37_sample_allocations_match_sample_output(engine: RetrievalEngine) -> None:
    with (DATASET_DIR / "sample_output.csv").open("r", encoding="utf-8", newline="") as f:
        sout = {r["case_id"]: r for r in csv.DictReader(f)}

    samples = engine.load_requests("sample_marketing_requests.csv")
    rec_agent = RecommendationAgent(llm=None, inspect_media=False)

    for req in samples:
        bundle = engine.retrieve_case(req)
        analytics = analyze_case(bundle)
        recs = rec_agent.run(bundle, analytics)
        plan = optimize_budget(bundle, analytics, recs)

        assert plan.validation_report.valid is True, f"{req.case_id}: {plan.validation_report.violations}"

        actual_allocs = {
            (a.scope_id, a.ad_variant_id): a.allocation_usd for a in plan.allocations
        }
        exp_allocs = {
            (x["scope"]["scope_id"], x["ad_variant_id"]): float(x["allocation_usd"])
            for x in json.loads(sout[req.case_id]["allocations_json"])
        }
        exp_unalloc = float(sout[req.case_id]["unallocated_budget_usd"])

        assert actual_allocs == exp_allocs, f"Allocation mismatch in {req.case_id}"
        assert plan.unallocated_budget_usd == pytest.approx(exp_unalloc, abs=1e-2), (
            f"Unallocated mismatch in {req.case_id}"
        )


def test_full_500_scored_cases_optimization_and_reconciliation(engine: RetrievalEngine) -> None:
    scored = engine.load_requests("marketing_requests.csv")
    rec_agent = RecommendationAgent(llm=None, inspect_media=False)
    total_ms = 0.0
    for req in scored:
        bundle = engine.retrieve_case(req)
        analytics = analyze_case(bundle)
        recs = rec_agent.run(bundle, analytics)
        plan = optimize_budget(bundle, analytics, recs)
        assert plan.validation_report.valid is True
        assert abs(
            plan.validation_report.allocated_budget_usd
            + plan.unallocated_budget_usd
            - req.budget_usd
        ) <= 1e-2
        total_ms += plan.optimization_time_ms
    assert total_ms >= 0.0

