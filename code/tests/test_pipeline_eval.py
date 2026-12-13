"""Phase 6 tests for output serialization, CSV validation, evaluator, error handling, and sample benchmark."""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from campaigniq.config import DATASET_DIR, Settings
from campaigniq.retrieval import RetrievalEngine
from engine.output_serializer import (
    OUTPUT_COLUMNS,
    OutputRecord,
    serialize_output_csv,
    validate_csv_file,
)
from evaluation.evaluate import evaluate_output_csv, render_evaluation_markdown
from evaluation.sample_benchmark import compare_against_sample_output
from main import PipelineRunner


@pytest.fixture(scope="module")
def engine() -> RetrievalEngine:
    eng = RetrievalEngine()
    yield eng
    eng.close()


def test_serializer_preserves_unicode_null_zero_and_lf(tmp_path: Path) -> None:
    rec = OutputRecord(
        case_id="case_01",
        allocations=[],
        unallocated_budget_usd=0,
        decision_metrics=[
            {
                "ad_variant_id": "ad_12",
                "scope": {"scope_id": "scope_110"},
                "primary": {"name": "cost_per_outcome", "value": None, "unit": "USD", "status": "pending"},
                "secondary": {
                    "name": "rate",
                    "value": 0,
                    "unit": "percent",
                    "status": "confirmed",
                    "operator": "<=",
                    "limit": 10,
                    "meets_limit": True,
                },
            }
        ],
        creative_recommendations=[
            {
                "ad_variant_id": "ad_13",
                "element": "video opening",
                "reference": "00:03–00:04",
                "proposed_change": "Open with “Order ahead in the app.”",
            }
        ],
        comparisons=[],
        evidence_refs=[{"source_id": "case_01", "detail": "Checked"}],
        rationale="Zero spent; preserved Unicode “—” and numeric 0.",
    )
    out_path = tmp_path / "out.csv"
    serialize_output_csv([rec], out_path)

    raw = out_path.read_bytes()
    assert b"\r\n" not in raw
    errors = validate_csv_file(out_path, ["case_01"])
    assert errors == []

    with out_path.open("r", encoding="utf-8", newline="") as f:
        row = next(csv.DictReader(f))
    assert tuple(row.keys()) == OUTPUT_COLUMNS
    assert '"value":null' in row["decision_metrics_json"]
    assert '"value":0' in row["decision_metrics_json"]
    assert "00:03–00:04" in row["creative_recommendations_json"]


def test_csv_validator_catches_crlf_duplicates_and_bad_json(tmp_path: Path) -> None:
    bad = tmp_path / "bad.csv"
    bad.write_bytes(
        b"case_id,allocations_json,unallocated_budget_usd,decision_metrics_json,"
        b"creative_recommendations_json,comparisons_json,evidence_refs_json,rationale\r\n"
        b"case_01,{bad,10,[],[],[],[],ok\r\n"
        b"case_01,[],10,[],[],[],[],ok\r\n"
    )
    errs = validate_csv_file(bad, ["case_01", "case_02"])
    assert any("CRLF" in e for e in errs)
    assert any("Duplicate" in e for e in errs)
    assert any("invalid JSON" in e for e in errs)
    assert any("Missing case_ids" in e for e in errs)


def test_evaluator_flags_ungrounded_and_overflow_rows(engine: RetrievalEngine, tmp_path: Path) -> None:
    samples = engine.load_requests("sample_marketing_requests.csv")
    sample_one = [r for r in samples if r.case_id == "case_01"]

    # Fabricate an invalid CSV row for case_01 (overflow allocation + bogus evidence ID)
    bad_rec = OutputRecord(
        case_id="case_01",
        allocations=[{"ad_variant_id": "ad_13", "scope": {"scope_id": "scope_29"}, "allocation_usd": 500}],
        unallocated_budget_usd=-320,
        decision_metrics=[],
        creative_recommendations=[],
        comparisons=[],
        evidence_refs=[{"source_id": "bogus_999", "detail": "Fake"}],
        rationale="Invalid test row",
    )
    csv_p = tmp_path / "bad_eval.csv"
    serialize_output_csv([bad_rec], csv_p)

    summary = evaluate_output_csv(csv_p, sample_one, engine)
    assert summary.failed_cases == 1
    v = summary.verdicts[0]
    assert v.passed is False
    assert v.allocation_valid is False
    assert v.evidence_grounded is False
    md = render_evaluation_markdown(summary)
    assert "| `case_01` | FAIL |" in md


def test_sample_output_passes_evaluator(engine: RetrievalEngine) -> None:
    samples = engine.load_requests("sample_marketing_requests.csv")
    summary = evaluate_output_csv(DATASET_DIR / "sample_output.csv", samples, engine)
    # Windows git checkout may convert dataset/sample_output.csv line endings to CRLF;
    # all generated output.csv files still strictly enforce LF in validate_csv_file().
    non_crlf_errors = [e for e in summary.schema_errors if "CRLF" not in e]
    assert non_crlf_errors == []
    assert summary.passed_cases == 37
    assert summary.failed_cases == 0


def test_error_handling_refuses_partial_output(engine: RetrievalEngine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Unset key must raise loudly when use_llm=True rather than fabricating LLM output
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="LLM unavailable"):
        PipelineRunner(use_llm=True, inspect_media=False)

    # Failing case inside run_requests must not write partial CSV
    runner = PipelineRunner(use_llm=False, inspect_media=False)
    samples = engine.load_requests("sample_marketing_requests.csv")[:2]
    bad_req = samples[1].model_copy(update={"campaign_id": "nonexistent_campaign"})
    out_p = tmp_path / "should_not_exist.csv"
    with pytest.raises(RuntimeError, match="refusing to emit partial CSV"):
        runner.run_requests([samples[0], bad_req], engine, out_p)
    assert not out_p.exists()


def test_end_to_end_37_sample_benchmark_deterministic(engine: RetrievalEngine, tmp_path: Path) -> None:
    samples = engine.load_requests("sample_marketing_requests.csv")
    out_csv = tmp_path / "sample_pred.csv"
    runner = PipelineRunner(use_llm=False, inspect_media=True)
    runner.run_requests(samples, engine, out_csv)

    bench = compare_against_sample_output(out_csv, engine)
    assert bench.evaluation_summary.schema_errors == []
    assert bench.evaluator_passed_cases == 37, f"Mismatches: {bench.mismatches}"
    assert bench.exact_allocation_matches == 37
    assert bench.exact_unallocated_matches == 37
    assert bench.exact_decision_metrics_matches == 37
    assert bench.completed_ab_id_matches == 37
    assert bench.proposed_test_presence_matches == 37
    assert bench.creative_rec_presence_matches == 37
    assert bench.evidence_citation_valid_cases == 37
    assert bench.rationale_non_empty_cases == 37


@pytest.mark.skipif(
    not Settings().gemini_api_key,
    reason="GEMINI_API_KEY not configured; skipping live Gemini sample subset benchmark.",
)
def test_end_to_end_live_gemini_sample_subset(engine: RetrievalEngine, tmp_path: Path) -> None:
    samples = {r.case_id: r for r in engine.load_requests("sample_marketing_requests.csv")}
    subset = [samples["case_01"], samples["case_32"], samples["case_636"]]
    out_csv = tmp_path / "sample_live_subset.csv"
    runner = PipelineRunner(use_llm=True, inspect_media=True)
    runner.run_requests(subset, engine, out_csv)

    summary = evaluate_output_csv(out_csv, subset, engine)
    assert summary.schema_errors == []
    assert summary.passed_cases == 3
    assert runner.tracker.total_calls > 0
    assert runner.tracker.total_tokens > 0

