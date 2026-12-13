"""Unit and integration tests for Phase 2 RetrievalEngine."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from campaigniq.retrieval import RetrievalEngine


@pytest.fixture(scope="module")
def engine() -> RetrievalEngine:
    eng = RetrievalEngine()
    yield eng
    eng.close()


def test_load_all_briefs_and_requests(engine: RetrievalEngine) -> None:
    briefs = engine.load_briefs()
    assert len(briefs) == 30
    assert "campaign_01" in briefs and "campaign_30" in briefs

    scored = engine.load_requests("marketing_requests.csv")
    samples = engine.load_requests("sample_marketing_requests.csv")
    assert len(scored) == 500
    assert len(samples) == 37
    assert len({r.case_id for r in scored} & {r.case_id for r in samples}) == 0


def test_media_paths_all_resolve(engine: RetrievalEngine) -> None:
    briefs = engine.load_briefs()
    total_ads = 0
    carousel_ads = 0
    text_only_ads = 0
    for cid in briefs:
        camp_ads, peer_ads = engine.get_ads_for_campaign(cid)
        for ad in camp_ads + peer_ads:
            total_ads += 1
            if ad.media_type == "none":
                text_only_ads += 1
            elif ad.media_type == "carousel":
                carousel_ads += 1
            for path in ad.media_paths:
                assert path.exists(), f"Missing media asset for {ad.ad_id}: {path}"
    assert total_ads == 221
    assert text_only_ads == 8
    assert carousel_ads == 6


def test_case_01_retrieval_and_pending_cutoff(engine: RetrievalEngine) -> None:
    samples = {r.case_id: r for r in engine.load_requests("sample_marketing_requests.csv")}
    bundle = engine.retrieve_case(samples["case_01"])

    assert bundle.brief.campaign_id == "campaign_03"
    assert {s.scope_id for s in bundle.scopes} == {"scope_29", "scope_110"}
    assert ("scope_110", "ad_12") in bundle.ad_limits_latest
    assert bundle.ad_limits_latest[("scope_110", "ad_12")].max_spend_usd == 55.0
    assert bundle.ad_limits_latest[("scope_110", "ad_12")].remaining_capacity == 12

    # Seattle text (delivery_04) secondary report settles 2026-06-08 > as_of 2026-06-05 -> pending (None)
    sec_d04 = bundle.secondary_reports_latest[("delivery_04", "seven_day_uninstall_rate")]
    assert sec_d04.numerator is None
    assert str(sec_d04.settles_on) == "2026-06-08"

    # Boston A/B test ab-test_01 retrieved cleanly
    assert {r.comparison_id for r in bundle.ab_test_rows} == {"ab-test_01"}
    assert len(bundle.video_segments) >= 1


def test_cutoff_excludes_future_revisions_and_picks_latest_snapshot(
    engine: RetrievalEngine,
) -> None:
    scored = {r.case_id: r for r in engine.load_requests("marketing_requests.csv")}

    # case_59: as_of=2026-07-24 must exclude ad-limit_738 (effective 2026-07-25)
    # and outcome-report_1669 (reported 2026-07-25)
    b59 = engine.retrieve_case(scored["case_59"])
    lim = b59.ad_limits_latest[("scope_340", "ad_101")]
    assert lim.limit_id == "ad-limit_737"
    out_d831 = b59.outcome_reports_latest[("delivery_831", "fulfilled_paid_featured_tiramisu_drink_order")]
    assert out_d831.report_id == "outcome-report_1666"
    assert out_d831.count == 220

    # case_54: delivery_825 has 2 snapshots before as_of=2026-03-26; latest (2026-03-18) is 108
    b54 = engine.retrieve_case(scored["case_54"])
    out_d825 = b54.outcome_reports_latest[("delivery_825", "retained_eligible_fold8_switcher_order")]
    assert out_d825.report_id == "outcome-report_1654"
    assert out_d825.count == 108

    # case_189: delivery_947 has preliminary 85/98 (2026-11-09) superseded by pending None/98 (2026-11-12) <= as_of (2026-11-13)
    b189 = engine.retrieve_case(scored["case_189"])
    sec_d947 = b189.secondary_reports_latest[
        ("delivery_947", "correct_practice_org_share_of_workflow_starts")
    ]
    assert sec_d947.numerator is None
    assert str(sec_d947.settles_on) == "2026-11-18"


def test_peer_retrieval_for_case_33(engine: RetrievalEngine) -> None:
    samples = {r.case_id: r for r in engine.load_requests("sample_marketing_requests.csv")}
    b33 = engine.retrieve_case(samples["case_33"])
    assert len(b33.peer_ads) >= 1
    assert any(a.brand == "Meesho" for a in b33.peer_ads)
    assert all(s.case_id is None for s in b33.peer_scopes)
    assert len(b33.peer_deliveries) >= 1


def test_retrieve_all_500_scored_and_37_sample_cases(engine: RetrievalEngine) -> None:
    for fname in ("sample_marketing_requests.csv", "marketing_requests.csv"):
        requests = engine.load_requests(fname)
        for req in requests:
            bundle = engine.retrieve_case(req)
            assert bundle.request.case_id == req.case_id
            assert len(bundle.scopes) >= 1
            for d in bundle.deliveries:
                assert d.delivery_date <= req.as_of
            for rep in bundle.outcome_reports_latest.values():
                assert rep.reported_on <= req.as_of
            for rep in bundle.secondary_reports_latest.values():
                assert rep.reported_on <= req.as_of
            for lim in bundle.ad_limits_latest.values():
                assert lim.effective_on <= req.as_of
                assert lim.reported_on <= req.as_of

