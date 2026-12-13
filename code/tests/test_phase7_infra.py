"""Tests for Phase 7 creative caching, Gemini retry classification, and resumable checkpoints."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agents.creative_agent import CreativeAgent, compute_ad_content_hash
from agents.llm_client import (
    DailyQuotaExhaustedError,
    GeminiClient,
    is_daily_quota_error,
    is_transient_api_error,
    parse_retry_delay_seconds,
)
from agents.models import UsageTracker
from campaigniq.config import Settings
from campaigniq.retrieval import RetrievalEngine
from engine.analyzer import analyze_case
from main import PipelineRunner, _load_checkpoint, run_pre_run_audit


class _SimpleOut(BaseModel):
    visual_elements: list[str]
    readable_text: list[str]
    cta_detected: str | None = None
    visual_hierarchy: str = ""
    potential_improvements: list[str] = []


def test_creative_cache_hit_miss_invalidation_and_corruption(tmp_path: Path) -> None:
    with RetrievalEngine() as eng:
        samples = {r.case_id: r for r in eng.load_requests("sample_marketing_requests.csv")}
        b32 = eng.retrieve_case(samples["case_32"])
        a32 = analyze_case(b32)
        ad = next(a for a in b32.campaign_ads if a.ad_id == "ad_101")

        # 1. Miss on first inspection, hit on second inspection (disk + memory)
        agent1 = CreativeAgent(llm=None, frame_cache_dir=tmp_path / "f", creative_cache_dir=tmp_path / "c")
        r1 = agent1.inspect_image_ad(ad, "case_32", "test")
        assert agent1.cache_misses == 1 and agent1.cache_hits == 0

        agent2 = CreativeAgent(llm=None, frame_cache_dir=tmp_path / "f", creative_cache_dir=tmp_path / "c")
        r2 = agent2.inspect_image_ad(ad, "case_32", "test")
        assert agent2.cache_hits == 1 and agent2.cache_misses == 0
        assert r1[0].width == r2[0].width

        # 2. Corrupted cache file recovers cleanly without crashing
        h = compute_ad_content_hash(ad)
        cache_file = (tmp_path / "c") / f"img_{ad.ad_id}_{h}_v1.json"
        cache_file.write_text("{corrupt json", encoding="utf-8")
        agent3 = CreativeAgent(llm=None, frame_cache_dir=tmp_path / "f", creative_cache_dir=tmp_path / "c")
        r3 = agent3.inspect_image_ad(ad, "case_32", "test")
        assert agent3.cache_misses == 1
        assert len(r3) == len(r1)

        # 3. Changed ad copy changes hash -> cache miss
        ad_mod = ad.model_copy(update={"ad_copy": "Modified copy triggers new hash"})
        agent4 = CreativeAgent(llm=None, frame_cache_dir=tmp_path / "f", creative_cache_dir=tmp_path / "c")
        agent4.inspect_image_ad(ad_mod, "case_32", "test")
        assert agent4.cache_misses == 1 and agent4.cache_hits == 0


def test_transient_vs_permanent_error_classification() -> None:
    assert is_transient_api_error(RuntimeError("503 UNAVAILABLE")) is True
    assert is_transient_api_error(RuntimeError("429 ResourceExhausted")) is True
    assert is_transient_api_error(TimeoutError("Request timed out")) is True
    assert is_transient_api_error(RuntimeError("401 UNAUTHENTICATED")) is False
    assert is_transient_api_error(RuntimeError("404 NOT_FOUND")) is False
    assert is_daily_quota_error(RuntimeError("429 GenerateRequestsPerDayPerProjectPerModel-FreeTier")) is True
    assert parse_retry_delay_seconds(RuntimeError("Please retry in 16.432s.")) == 16.432

    # Verify daily quota error stops immediately and raises DailyQuotaExhaustedError
    def _fail_daily(**_: object) -> None:
        raise RuntimeError("429 RESOURCE_EXHAUSTED GenerateRequestsPerDayPerProjectPerModel-FreeTier")

    sdk_daily = SimpleNamespace(models=SimpleNamespace(generate_content=_fail_daily))
    client_daily = GeminiClient(settings=Settings(), tracker=UsageTracker(), max_retries=3, base_backoff_sec=0.01, sdk_client=sdk_daily)
    with pytest.raises(DailyQuotaExhaustedError):
        client_daily.generate_structured("hi", _SimpleOut, case_id="c_daily")

    # Verify permanent 404 stops after 1 attempt (no retries)
    calls = {"n": 0}

    def _fail_404(**_: object) -> None:
        calls["n"] += 1
        raise RuntimeError("404 NOT_FOUND")

    sdk = SimpleNamespace(models=SimpleNamespace(generate_content=_fail_404))
    client = GeminiClient(settings=Settings(), tracker=UsageTracker(), max_retries=3, base_backoff_sec=0.01, sdk_client=sdk)
    assert client.generate_structured("hi", _SimpleOut, case_id="c1") is None
    assert calls["n"] == 1
    assert client.tracker.retry_count == 0


def test_resumable_checkpoint_skips_completed_and_ignores_corrupt_line(tmp_path: Path) -> None:
    with RetrievalEngine() as eng:
        samples = eng.load_requests("sample_marketing_requests.csv")[:3]
        ckpt = tmp_path / "ckpt.jsonl"
        out_csv = tmp_path / "out.csv"
        traces = tmp_path / "traces"

        runner1 = PipelineRunner(use_llm=False, inspect_media=False, max_workers=1)
        # Run first 2 cases into checkpoint
        runner1.run_requests(samples[:2], eng, tmp_path / "part.csv", checkpoint_path=ckpt, traces_dir=traces, resume=False)
        # Append a corrupted trailing line to simulate interrupted write
        with ckpt.open("a", encoding="utf-8") as f:
            f.write("{corrupt_trailing_line\n")

        loaded = _load_checkpoint(ckpt)
        assert set(loaded.keys()) == {samples[0].case_id, samples[1].case_id}

        # Resume all 3 cases -> should resume 2 and process only 1 new
        runner2 = PipelineRunner(use_llm=False, inspect_media=False, max_workers=1)
        records, stats = runner2.run_requests(samples, eng, out_csv, checkpoint_path=ckpt, traces_dir=traces, resume=True)
        assert len(records) == 3
        assert stats["resumed_from_checkpoint"] == 2
        assert stats["newly_processed"] == 1
        for r in samples:
            assert (traces / f"{r.case_id}.json").exists()


def test_pre_run_audit_passes() -> None:
    with RetrievalEngine() as eng:
        audit = run_pre_run_audit(eng)
    assert audit["scored_count"] == 500
    assert audit["unique_scored_ids"] == 500
    assert audit["sample_scored_overlap"] == 0
    assert audit["disk_free_gb"] > 0

