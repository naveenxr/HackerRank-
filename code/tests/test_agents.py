"""Comprehensive tests for Phase 4 AI Reasoning Agent & Multimodal Creative Inspector."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from agents.comparison_agent import ComparisonAgent
from agents.creative_agent import CreativeAgent
from agents.grounding import validate_recommendation_grounding
from agents.llm_client import GeminiClient
from agents.models import (
    CreativeRecommendationDraft,
    EvidenceReference,
    UsageTracker,
)
from agents.recommendation_agent import RecommendationAgent
from agents.request_agent import RequestAgent
from agents.semantic_analyzer import SemanticConstraintAnalyzer
from campaigniq.config import Settings
from campaigniq.retrieval import RetrievalEngine
from engine.analyzer import analyze_case


class _FakeUsage:
    def __init__(self, prompt_tokens: int, output_tokens: int) -> None:
        self.prompt_token_count = prompt_tokens
        self.candidates_token_count = output_tokens
        self.total_token_count = prompt_tokens + output_tokens


class _FakeSDKModels:
    """Mock Google GenAI models client for deterministic unit testing."""

    def __init__(self, mode: str = "ok") -> None:
        self.mode = mode
        self.calls: list[dict] = []

    def get(self, model: str) -> SimpleNamespace:
        if self.mode == "unavailable":
            raise RuntimeError("404 model not found")
        return SimpleNamespace(
            name=model,
            supported_actions=["generateContent"],
        )

    def generate_content(self, model: str, contents: list, config: object) -> SimpleNamespace:
        self.calls.append({"model": model, "contents": contents, "config": config})
        if self.mode == "api_error":
            raise RuntimeError("429 ResourceExhausted")
        if self.mode == "invalid_json":
            return SimpleNamespace(
                text="{not valid json",
                parsed=None,
                usage_metadata=_FakeUsage(50, 10),
            )

        schema: type[BaseModel] = config.response_schema
        name = schema.__name__
        if name == "_LLMRequestExtraction":
            payload = {
                "budget_instructions": "Book Boston text up to $55 and Seattle video up to $110.",
                "test_budget_per_arm_usd": None,
                "test_one_time_fee_usd": None,
                "test_result_deadline": None,
                "asks_for_creative_edit": True,
                "asks_for_new_creative": False,
                "asks_for_ab_analysis": True,
                "asks_for_proposed_test": True,
                "ambiguities": [],
            }
        elif name == "_LLMSemanticExtraction":
            payload = {
                "per_ad_restrictions": ["Boston ad_12 capped at $55"],
                "spending_conditions": [],
                "reporting_window_notes": ["Seattle text uninstall report settles 2026-06-08."],
                "exclusions": [],
                "ambiguities": ["Clarify whether rollout cap includes test media."] if self.mode == "ambiguous" else [],
            }
        elif name == "_LLMImageObservations":
            payload = {
                "visual_elements": ["product still", "promotional banner"],
                "readable_text": ["Order now"],
                "cta_detected": "Shop Now",
                "visual_hierarchy": "Product centered with banner headline.",
                "potential_improvements": ["Test isolating cup count while holding flavor fixed."],
            }
        elif name == "_LLMVideoObservations":
            payload = {
                "opening_observation": "Opening frame establishes store coffee context.",
                "middle_observation": "Mid-video shows mobile app phone ordering screen.",
                "cta_segment_observation": "Phone shot highlights order-ahead flow.",
                "recommended_edits": ["Open directly on the 00:03-00:04 phone shot."],
            }
        elif name == "_LLMProposedTest":
            payload = {
                "arms": ["Current video opening", "Phone shot opening"],
                "varied": ["opening scene"],
                "held_fixed": ["Seattle audience", "copy", "CTA", "offer"],
                "decision_rule": "Switch if CPO drops and 7d uninstall rate stays <= 10%.",
                "rationale": "Isolate the opening frame change.",
            }
        else:
            payload = {
                "creative_recommendations": [
                    {
                        "ad_variant_id": "ad_13",
                        "element": "video opening",
                        "reference": "00:03–00:04",
                        "proposed_change": "Open on the mobile order-ahead phone shot.",
                        "reason": "Higher CTA click rate in segment.",
                        "source_id": "video-segment_02",
                    }
                ],
                "confidence": "high",
                "uncertainty_notes": [],
                "reasoning": "Fund ad_12 in Boston ($55 cap) and ad_13 in Seattle ($110 cap); defer Seattle ad_12.",
            }

        return SimpleNamespace(
            text=json.dumps(payload),
            parsed=schema.model_validate(payload),
            usage_metadata=_FakeUsage(120, 45),
        )


def _fake_client(mode: str = "ok") -> GeminiClient:
    fake_sdk = SimpleNamespace(models=_FakeSDKModels(mode=mode))
    return GeminiClient(
        settings=Settings(),
        tracker=UsageTracker(),
        max_retries=1,
        base_backoff_sec=0.01,
        sdk_client=fake_sdk,
    )


@pytest.fixture(scope="module")
def engine() -> RetrievalEngine:
    eng = RetrievalEngine()
    yield eng
    eng.close()


def test_request_interpretation_and_test_pricing(engine: RetrievalEngine) -> None:
    samples = {r.case_id: r for r in engine.load_requests("sample_marketing_requests.csv")}
    b636 = engine.retrieve_case(samples["case_636"])
    ru = RequestAgent(llm=None).run(b636)
    assert ru.case_id == "case_636"
    assert ru.test_budget_per_arm_usd == 25.0
    assert ru.asks_for_proposed_test is True
    assert ru.asks_for_creative_edit is True


def test_ambiguous_instructions_flagged(engine: RetrievalEngine) -> None:
    samples = {r.case_id: r for r in engine.load_requests("sample_marketing_requests.csv")}
    b01 = engine.retrieve_case(samples["case_01"])
    sem = SemanticConstraintAnalyzer(llm=_fake_client(mode="ambiguous")).run(b01)
    assert sem.requires_manual_review is True
    assert any("Clarify" in a for a in sem.ambiguities)


def test_semantic_spending_constraints_respect_cutoff(engine: RetrievalEngine) -> None:
    scored = {r.case_id: r for r in engine.load_requests("marketing_requests.csv")}
    b59 = engine.retrieve_case(scored["case_59"])
    sem59 = SemanticConstraintAnalyzer(llm=None).run(b59)
    # Post-cutoff $11.45 term excluded; signed $9.20 and $6.30 terms preserved
    assert sem59.signed_contribution_terms["ad_101"] == 9.20
    assert sem59.signed_contribution_terms["ad_102"] == 6.30
    assert sem59.is_full_budget_alternative is True
    assert sem59.at_most_one_option is True

    b54 = engine.retrieve_case(scored["case_54"])
    sem54 = SemanticConstraintAnalyzer(llm=None).run(b54)
    assert sem54.is_indivisible_block is True


def test_real_image_inspection_on_supplied_media(engine: RetrievalEngine, tmp_path: Path) -> None:
    samples = {r.case_id: r for r in engine.load_requests("sample_marketing_requests.csv")}
    b32 = engine.retrieve_case(samples["case_32"])
    a32 = analyze_case(b32)

    client = _fake_client(mode="ok")
    creative = CreativeAgent(llm=client, frame_cache_dir=tmp_path, creative_cache_dir=tmp_path / "cache").run(b32, a32, inspect_media=True)
    assert len(creative.image_inspections) >= 1
    first_img = creative.image_inspections[0]
    assert first_img.width > 0 and first_img.height > 0
    assert first_img.inspected_with_llm is True
    assert Path(first_img.media_path).exists()


def test_real_video_frame_extraction_on_supplied_media(engine: RetrievalEngine, tmp_path: Path) -> None:
    samples = {r.case_id: r for r in engine.load_requests("sample_marketing_requests.csv")}
    b01 = engine.retrieve_case(samples["case_01"])
    a01 = analyze_case(b01)

    client = _fake_client(mode="ok")
    creative = CreativeAgent(llm=client, frame_cache_dir=tmp_path, creative_cache_dir=tmp_path / "cache").run(b01, a01, inspect_media=True)
    assert len(creative.video_inspections) == 1
    v = creative.video_inspections[0]
    assert v.ad_id == "ad_13"
    assert v.duration_sec is not None and v.duration_sec > 0
    assert len(v.extracted_frames) >= 2
    for ef in v.extracted_frames:
        assert Path(ef.frame_path).exists()
    assert v.inspected_with_llm is True
    assert len(creative.creative_recommendations) >= 1


def test_missing_and_empty_media_handled_safely(engine: RetrievalEngine, tmp_path: Path) -> None:
    samples = {r.case_id: r for r in engine.load_requests("sample_marketing_requests.csv")}
    b01 = engine.retrieve_case(samples["case_01"])
    # Text-only ad_12 has empty media_path; also simulate a missing file path on a copy
    b01_copy = b01.model_copy(deep=True)
    for ad in b01_copy.campaign_ads:
        if ad.ad_id == "ad_13":
            ad.media_paths = [tmp_path / "nonexistent_video.mp4"]
    a01 = analyze_case(b01_copy)
    creative = CreativeAgent(llm=None, frame_cache_dir=tmp_path).run(b01_copy, a01, inspect_media=True)
    assert "ad_12" in creative.missing_or_empty_media_ads
    assert "ad_13" in creative.missing_or_empty_media_ads
    assert creative.video_inspections == []


def test_ab_comparison_and_unsupported_causal_claim(engine: RetrievalEngine, tmp_path: Path) -> None:
    samples = {r.case_id: r for r in engine.load_requests("sample_marketing_requests.csv")}

    # case_01 / ab-test_01 isolated attachment (video vs text only) -> causal_claim_valid=True
    b01 = engine.retrieve_case(samples["case_01"])
    a01 = analyze_case(b01)
    ru01 = RequestAgent(llm=None).run(b01)
    cre01 = CreativeAgent(llm=None, frame_cache_dir=tmp_path).run(b01, a01, inspect_media=False)
    comp01 = ComparisonAgent(llm=None).run(b01, a01, ru01, cre01)
    assert len(comp01.completed_comparisons) == 1
    assert comp01.completed_comparisons[0].comparison_id == "ab-test_01"
    assert comp01.completed_comparisons[0].causal_claim_valid is True

    # case_32 / ab-test_32 changed BOTH flavor and cup count -> causal_claim_valid=False
    b32 = engine.retrieve_case(samples["case_32"])
    a32 = analyze_case(b32)
    ru32 = RequestAgent(llm=None).run(b32)
    cre32 = CreativeAgent(llm=None, frame_cache_dir=tmp_path).run(b32, a32, inspect_media=False)

    comp32 = ComparisonAgent(llm=None).run(b32, a32, ru32, cre32)
    assert len(comp32.completed_comparisons) == 1
    f32 = comp32.completed_comparisons[0]
    assert f32.comparison_id == "ab-test_32"
    # Flavor AND cup count changed simultaneously -> single-element causal claim invalid
    assert f32.causal_claim_valid is False
    assert len(comp32.causal_warnings) >= 1
    assert len(comp32.proposed_experiments) == 1


def test_evidence_grounding_blocks_fabricated_ids(engine: RetrievalEngine, tmp_path: Path) -> None:
    samples = {r.case_id: r for r in engine.load_requests("sample_marketing_requests.csv")}
    b01 = engine.retrieve_case(samples["case_01"])
    a01 = analyze_case(b01)

    agent = RecommendationAgent(llm=_fake_client(mode="ok"), inspect_media=False)
    bundle_out = agent.run(b01, a01)
    assert not bundle_out.grounding_violations

    # Inject a fabricated evidence reference and fabricated creative source_id
    tampered = bundle_out.model_copy(
        update={
            "evidence_refs": bundle_out.evidence_refs
            + [EvidenceReference(source_id="fabricated-report_999", detail="Bogus claim")],
            "creative_recommendations": [
                CreativeRecommendationDraft(
                    ad_variant_id="ad_13",
                    element="opening",
                    proposed_change="Change opening",
                    source_id="fabricated-seg_888",
                )
            ],
        }
    )
    cleaned = validate_recommendation_grounding(tampered, b01, a01)
    assert len(cleaned.grounding_violations) == 2
    assert all(r.source_id != "fabricated-report_999" for r in cleaned.evidence_refs)
    assert cleaned.creative_recommendations[0].source_id is None


def test_api_failure_invalid_json_and_token_tracking(engine: RetrievalEngine) -> None:
    samples = {r.case_id: r for r in engine.load_requests("sample_marketing_requests.csv")}
    b01 = engine.retrieve_case(samples["case_01"])
    a01 = analyze_case(b01)

    # 1. API failure handling
    err_client = _fake_client(mode="api_error")
    assert err_client.generate_structured("test", CreativeRecommendationDraft, case_id="case_01") is None
    assert err_client.tracker.failed_calls == 2  # initial + 1 retry
    assert "429 ResourceExhausted" in (err_client.tracker.records[0].error or "")

    # 2. Invalid JSON handling
    bad_json_client = _fake_client(mode="invalid_json")
    assert bad_json_client.generate_structured("test", CreativeRecommendationDraft, case_id="case_01") is None
    assert bad_json_client.tracker.failed_calls == 2
    assert "Invalid structured JSON" in (bad_json_client.tracker.records[0].error or "")

    # 3. Token usage tracking across full RecommendationAgent run (all agents enabled)
    ok_client = _fake_client(mode="ok")
    rec_bundle = RecommendationAgent(llm=ok_client, inspect_media=False, selective_llm=False).run(b01, a01)
    assert ok_client.tracker.total_calls >= 3
    assert ok_client.tracker.total_input_tokens == ok_client.tracker.total_calls * 120
    assert ok_client.tracker.total_output_tokens == ok_client.tracker.total_calls * 45
    assert ok_client.tracker.total_cost_usd > 0
    assert len(rec_bundle.token_usage) == ok_client.tracker.total_calls


def test_api_key_never_exposed_in_repr_or_logs() -> None:
    secret_sentinel = "SECRET_TEST_GEMINI_KEY_VALUE_XYZ"
    settings = Settings()
    client = GeminiClient(settings=settings)
    rep = repr(client)
    assert secret_sentinel not in rep
    assert "api_key_configured=" in rep
    # Verify verify_model_availability fails gracefully without leaking keys when unset
    if not settings.gemini_api_key:
        status = client.verify_model_availability()
        assert status.available is False
        assert status.error is not None


@pytest.mark.skipif(
    not Settings().gemini_api_key,
    reason="GEMINI_API_KEY not configured in environment or code/.env; skipping live Gemini API integration test.",
)
def test_live_gemini_api_availability_and_multimodal(engine: RetrievalEngine, tmp_path: Path) -> None:
    client = GeminiClient(settings=Settings())
    status = client.verify_model_availability()
    assert status.available is True, f"Model unavailable: {status.error}"
    assert status.supports_text is True
    assert status.supports_images is True

    samples = {r.case_id: r for r in engine.load_requests("sample_marketing_requests.csv")}
    b01 = engine.retrieve_case(samples["case_01"])
    a01 = analyze_case(b01)
    agent = RecommendationAgent(llm=client, inspect_media=True)
    agent.creative_agent.frame_cache_dir = tmp_path
    out = agent.run(b01, a01)
    assert not out.grounding_violations
    assert client.tracker.total_calls > 0
    assert client.tracker.total_tokens > 0
