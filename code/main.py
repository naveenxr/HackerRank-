"""End-to-end CampaignIQ AI pipeline CLI with caching, retries, checkpointing, traces, and evaluation."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

CODE_DIR = (
    Path(__file__).resolve().parent.parent / "code"
    if Path(__file__).resolve().parent.name != "code"
    else Path(__file__).resolve().parent
)
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from agents.llm_client import DailyQuotaExhaustedError, GeminiClient
from agents.models import TokenUsageRecord, UsageTracker
from agents.recommendation_agent import RecommendationAgent
from campaigniq.config import CODE_DIR as CFG_CODE_DIR, DATASET_DIR, REPO_ROOT, Settings, get_settings
from campaigniq.models import CaseEvidenceBundle, MarketingRequest
from campaigniq.retrieval import RetrievalEngine
from engine.analyzer import analyze_case
from engine.models import CaseAnalyticsReport
from engine.optimizer import OptimizationPlan, optimize_budget
from engine.output_serializer import (
    OUTPUT_COLUMNS,
    OutputRecord,
    build_output_record,
    serialize_output_csv,
    validate_csv_file,
)
from evaluation.evaluate import evaluate_output_csv, render_evaluation_markdown
from evaluation.sample_benchmark import compare_against_sample_output


class CheckpointEntry(BaseModel):
    """Validated per-case checkpoint payload."""

    case_id: str
    output_record: OutputRecord
    cache_hits: int = 0
    cache_misses: int = 0
    token_records: list[TokenUsageRecord] = []
    optimization_time_ms: float = 0.0
    trace: dict[str, Any] = {}


def _load_checkpoint(checkpoint_path: Path) -> dict[str, CheckpointEntry]:
    """Load validated checkpoint entries, ignoring duplicate or corrupted lines."""
    loaded: dict[str, CheckpointEntry] = {}
    if not checkpoint_path.exists():
        return loaded
    for line in checkpoint_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            entry = CheckpointEntry.model_validate_json(line)
            if entry.case_id not in loaded:
                loaded[entry.case_id] = entry
        except (json.JSONDecodeError, ValidationError):
            continue
    return loaded


class PipelineRunner:
    """Thread-safe pipeline runner with creative caching, resumable checkpoints, and trace export."""

    def __init__(
        self,
        use_llm: bool = True,
        inspect_media: bool = True,
        enable_creative_cache: bool = True,
        selective_llm: bool = True,
        rpm_limit: float = 14.0,
        max_workers: int = 1,
        model_name: str | None = None,
    ) -> None:
        base_settings = get_settings()
        self.settings = (
            Settings(gemini_model=model_name)
            if model_name
            else base_settings
        )
        self.tracker = UsageTracker()
        self.llm: GeminiClient | None = None
        if use_llm:
            client = GeminiClient(settings=self.settings, tracker=self.tracker, rpm_limit=rpm_limit)
            status = client.verify_model_availability()
            if not status.available:
                raise RuntimeError(f"LLM unavailable: {status.error}")
            self.llm = client
        self.inspect_media = inspect_media
        self.max_workers = max(1, max_workers)
        self.rec_agent = RecommendationAgent(
            llm=self.llm,
            inspect_media=inspect_media,
            selective_llm=selective_llm,
        )
        self.rec_agent.creative_agent.enable_cache = enable_creative_cache
        self._thread_local = threading.local()
        self._ckpt_lock = threading.Lock()
        self._cache_lock = threading.Lock()
        self._engines: list[RetrievalEngine] = []

    def _get_thread_engine(self) -> RetrievalEngine:
        eng = getattr(self._thread_local, "engine", None)
        if eng is None:
            eng = RetrievalEngine(self.settings)
            self._thread_local.engine = eng
            with self._ckpt_lock:
                self._engines.append(eng)
        return eng

    def close_thread_engines(self) -> None:
        for eng in self._engines:
            eng.close()
        self._engines.clear()

    def process_request(
        self,
        req: MarketingRequest,
        engine: RetrievalEngine | None = None,
    ) -> CheckpointEntry:
        eng = engine or self._get_thread_engine()
        bundle: CaseEvidenceBundle = eng.retrieve_case(req)
        analytics: CaseAnalyticsReport = analyze_case(bundle)

        tok_start = len(self.tracker.records)
        recs = self.rec_agent.run(bundle, analytics)
        plan: OptimizationPlan = optimize_budget(bundle, analytics, recs)
        if not plan.validation_report.valid:
            raise RuntimeError(f"Validation failed for {req.case_id}: {plan.validation_report.violations}")
        if recs.grounding_violations:
            raise RuntimeError(f"Grounding violations for {req.case_id}: {recs.grounding_violations}")

        record = build_output_record(bundle, analytics, recs, plan)
        case_tokens = [r for r in recs.token_usage]

        trace_payload = {
            "case_id": req.case_id,
            "campaign_id": req.campaign_id,
            "as_of": req.as_of.isoformat(),
            "objective": req.objective,
            "algorithm_used": plan.algorithm_used,
            "allocations": [a.model_dump() for a in plan.allocations],
            "unallocated_budget_usd": plan.unallocated_budget_usd,
            "validation_valid": plan.validation_report.valid,
            "creative_cache_hits": recs.creative_inspection.cache_hits,
            "creative_cache_misses": recs.creative_inspection.cache_misses,
            "ab_tests_analyzed": [c.comparison_id for c in recs.comparison_analysis.completed_comparisons],
            "proposed_experiments": [p.arms for p in recs.comparison_analysis.proposed_experiments],
            "evidence_ref_count": len(record.evidence_refs),
            "optimization_time_ms": plan.optimization_time_ms,
            "llm_calls": len(case_tokens),
            "llm_tokens": sum(t.total_tokens for t in case_tokens),
        }

        return CheckpointEntry(
            case_id=req.case_id,
            output_record=record,
            cache_hits=recs.creative_inspection.cache_hits,
            cache_misses=recs.creative_inspection.cache_misses,
            token_records=case_tokens,
            optimization_time_ms=plan.optimization_time_ms,
            trace=trace_payload,
        )

    def run_requests(
        self,
        requests: list[MarketingRequest],
        engine: RetrievalEngine,
        output_path: Path,
        checkpoint_path: Path | None = None,
        traces_dir: Path | None = None,
        resume: bool = True,
    ) -> tuple[list[OutputRecord], dict[str, Any]]:
        """Process requests with optional checkpoint resumption, trace export, and CSV validation."""
        completed: dict[str, CheckpointEntry] = {}
        if checkpoint_path is not None:
            checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
            if resume:
                completed = _load_checkpoint(checkpoint_path)
            elif checkpoint_path.exists():
                checkpoint_path.unlink()

        if traces_dir is not None:
            traces_dir.mkdir(parents=True, exist_ok=True)

        pending = [r for r in requests if r.case_id not in completed]
        failed_cases: list[str] = []

        def _handle_one(req: MarketingRequest) -> CheckpointEntry:
            # Always use a per-thread engine when max_workers > 1
            eng_to_use = engine if self.max_workers == 1 else None
            return self.process_request(req, eng_to_use)

        try:
            if self.max_workers == 1 or len(pending) <= 1:
                for req in pending:
                    try:
                        entry = _handle_one(req)
                        completed[req.case_id] = entry
                        if checkpoint_path is not None:
                            with checkpoint_path.open("a", encoding="utf-8", newline="\n") as cf:
                                cf.write(entry.model_dump_json() + "\n")
                        if traces_dir is not None:
                            (traces_dir / f"{req.case_id}.json").write_text(
                                json.dumps(entry.trace, indent=2), encoding="utf-8"
                            )
                    except DailyQuotaExhaustedError as exc:
                        failed_cases.append(f"{req.case_id}: DailyQuotaExhaustedError: {exc}")
                        break
                    except Exception as exc:  # noqa: BLE001
                        failed_cases.append(f"{req.case_id}: {type(exc).__name__}: {exc}")
            else:
                with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
                    fut_map = {pool.submit(_handle_one, req): req for req in pending}
                    for fut in as_completed(fut_map):
                        req = fut_map[fut]
                        try:
                            entry = fut.result()
                            with self._ckpt_lock:
                                completed[req.case_id] = entry
                                if checkpoint_path is not None:
                                    with checkpoint_path.open("a", encoding="utf-8", newline="\n") as cf:
                                        cf.write(entry.model_dump_json() + "\n")
                                if traces_dir is not None:
                                    (traces_dir / f"{req.case_id}.json").write_text(
                                        json.dumps(entry.trace, indent=2), encoding="utf-8"
                                    )
                        except Exception as exc:  # noqa: BLE001
                            with self._ckpt_lock:
                                failed_cases.append(f"{req.case_id}: {type(exc).__name__}: {exc}")
        finally:
            self.close_thread_engines()

        if failed_cases:
            if checkpoint_path is not None:
                fail_path = checkpoint_path.with_name(f"{checkpoint_path.stem}_failures.json")
                fail_path.write_text(json.dumps(failed_cases, indent=2), encoding="utf-8")
            rem_count = len([r for r in requests if r.case_id not in completed])
            raise RuntimeError(
                f"Pipeline stopped with {len(completed)}/{len(requests)} completed and {rem_count} remaining "
                f"(failures={len(failed_cases)}); refusing to emit partial CSV: "
                + "; ".join(failed_cases[:5])
            )

        ordered_entries = [completed[r.case_id] for r in requests]
        records = [e.output_record for e in ordered_entries]

        # Also materialize traces for resumed entries if traces_dir is provided
        if traces_dir is not None:
            for e in ordered_entries:
                tp = traces_dir / f"{e.case_id}.json"
                if not tp.exists():
                    tp.write_text(json.dumps(e.trace, indent=2), encoding="utf-8")

        serialize_output_csv(records, output_path)
        csv_errors = validate_csv_file(output_path, [r.case_id for r in requests])
        if csv_errors:
            raise RuntimeError(f"CSV validation failed: {csv_errors}")

        # Aggregate usage across both live tracker and resumed checkpoint records
        all_tokens: list[TokenUsageRecord] = []
        for e in ordered_entries:
            all_tokens.extend(e.token_records)
        resumed_tracker = UsageTracker(records=all_tokens)

        stats = {
            "total_cases": len(requests),
            "resumed_from_checkpoint": len(requests) - len(pending),
            "newly_processed": len(pending),
            "cache_hits": sum(e.cache_hits for e in ordered_entries),
            "cache_misses": sum(e.cache_misses for e in ordered_entries),
            "tracker": resumed_tracker,
        }
        return records, stats


def run_pre_run_audit(engine: RetrievalEngine) -> dict[str, Any]:
    """Execute Task 1 pre-run audit checks without mutating datasets or exposing secrets."""
    scored = engine.load_requests("marketing_requests.csv")
    samples = engine.load_requests("sample_marketing_requests.csv")
    scored_ids = {r.case_id for r in scored}
    sample_ids = {r.case_id for r in samples}
    overlap = scored_ids & sample_ids

    settings = get_settings()
    client = GeminiClient(settings=settings)
    model_status = client.verify_model_availability()
    disk = shutil.disk_usage(REPO_ROOT)

    return {
        "scored_count": len(scored),
        "unique_scored_ids": len(scored_ids),
        "sample_count": len(samples),
        "sample_scored_overlap": len(overlap),
        "output_columns": list(OUTPUT_COLUMNS),
        "api_key_configured": bool(settings.gemini_api_key),
        "gemini_model": settings.gemini_model,
        "model_available": model_status.available,
        "supports_text": model_status.supports_text,
        "supports_images": model_status.supports_images,
        "model_error": model_status.error,
        "disk_free_gb": round(disk.free / (1024**3), 2),
    }


def render_usage_report_markdown(
    tracker: UsageTracker,
    num_requests: int,
    elapsed_sec: float,
    model_name: str,
    cache_hits: int = 0,
    cache_misses: int = 0,
) -> str:
    """Render evaluation/usage_report.md with per-model breakdowns and overall totals."""
    from collections import defaultdict

    by_model: dict[tuple[str, str], list[TokenUsageRecord]] = defaultdict(list)
    for rec in tracker.records:
        by_model[(rec.provider, rec.model)].append(rec)

    avg_tokens = round(tracker.total_tokens / num_requests, 2) if num_requests > 0 else 0.0
    avg_calls = round(tracker.total_calls / num_requests, 2) if num_requests > 0 else 0.0
    avg_cost = round(tracker.total_cost_usd / num_requests, 6) if num_requests > 0 else 0.0
    models_used = ", ".join(f"`{m}`" for _, m in sorted(by_model.keys())) or f"`{model_name}`"

    lines = [
        "# CampaignIQ AI — Token Usage & Cost Report",
        "",
        "## Overall Totals",
        "",
        f"- **Requests Processed:** {num_requests}",
        f"- **Execution Duration (s, current resume/final run):** {elapsed_sec:.2f}",
        f"- **Model Providers & Models Used:** `google-genai` ({models_used})",
        f"- **Total Model Calls:** {tracker.total_calls}",
        f"- **Average Calls per Request:** {avg_calls}",
        f"- **Failed Calls Logged:** {tracker.failed_calls}",
        f"- **Retry Count:** {tracker.retry_count}",
        f"- **HTTP 429 Errors:** {tracker.http_429_count}",
        f"- **HTTP 503 Errors:** {tracker.http_503_count}",
        f"- **Input Tokens:** {tracker.total_input_tokens}",
        f"- **Output Tokens:** {tracker.total_output_tokens}",
        f"- **Total Tokens:** {tracker.total_tokens}",
        f"- **Average Tokens per Request:** {avg_tokens}",
        f"- **Creative Cache Hits:** {cache_hits}",
        f"- **Creative Cache Misses:** {cache_misses}",
        f"- **Estimated Total Cost (USD):** ${tracker.total_cost_usd:.6f}",
        f"- **Estimated Cost per Request (USD):** ${avg_cost:.6f}",
        "",
        "## Per-Model Breakdown",
        "",
        "| Provider | Model | Calls | Failed | Retries | 429 | 503 | Input Tokens | Output Tokens | Total Tokens | Estimated Cost (USD) |",
        "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for (prov, mod), recs in sorted(by_model.items()):
        sub = UsageTracker(records=recs)
        lines.append(
            f"| `{prov}` | `{mod}` | {sub.total_calls} | {sub.failed_calls} | {sub.retry_count} | "
            f"{sub.http_429_count} | {sub.http_503_count} | {sub.total_input_tokens} | "
            f"{sub.total_output_tokens} | {sub.total_tokens} | ${sub.total_cost_usd:.6f} |"
        )

    lines.extend(
        [
            "",
            "> Pricing assumptions (per 1M tokens): `gemini-3.5-flash-lite` ($0.10 input / $0.40 output), "
            "`gemini-3.1-flash-lite` ($0.10 input / $0.40 output), computed from actual provider usage metadata.",
            "",
        ]
    )
    return "\n".join(lines) + "\n"


def select_dry_run_cases(scored: list[MarketingRequest]) -> list[MarketingRequest]:
    """Select a representative 6-case subset spanning objectives, operators, A/B tests, and media."""
    by_id = {r.case_id: r for r in scored}
    picks: list[MarketingRequest] = []
    # Pick dynamically by property rather than hardcoding outcomes:
    for predicate in (
        lambda r: r.objective == "cost_per_outcome" and r.secondary_operator == "<=",
        lambda r: r.objective == "cost_per_outcome" and r.secondary_operator == ">=",
        lambda r: r.objective == "net_value" and r.incentive_cost_usd is not None,
        lambda r: r.objective == "max_confirmed_outcomes" and "no partial blocks" in r.question.lower(),
        lambda r: "timestamp" in r.question.lower() or "video" in r.question.lower(),
        lambda r: "peer" in r.question.lower(),
    ):
        for r in scored:
            if r not in picks and predicate(r):
                picks.append(r)
                break
    return picks or list(by_id.values())[:5]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CampaignIQ AI pipeline runner")
    parser.add_argument(
        "--mode",
        choices=("audit", "dry-run", "sample", "scored", "evaluate"),
        default="scored",
        help="Execution mode.",
    )
    parser.add_argument("--output", type=Path, default=None, help="Output CSV path.")
    parser.add_argument("--no-llm", action="store_true", help="Run deterministic pipeline without live LLM calls.")
    parser.add_argument("--no-media", action="store_true", help="Skip image/video media inspection.")
    parser.add_argument("--fresh", action="store_true", help="Ignore existing checkpoint and run fresh.")
    parser.add_argument("--workers", type=int, default=1, help="Worker thread count for pipeline execution.")
    parser.add_argument("--rpm", type=float, default=14.0, help="Client-side Gemini RPM pacing limit.")
    parser.add_argument("--model", type=str, default=None, help="Override Gemini model name (e.g. gemini-3.1-flash-lite).")
    parser.add_argument("--no-selective-llm", action="store_true", help="Invoke LLM on every case instead of Option B targeted routing.")
    args = parser.parse_args(argv)

    t0 = time.perf_counter()
    with RetrievalEngine() as engine:
        if args.mode == "audit":
            audit = run_pre_run_audit(engine)
            print(json.dumps(audit, indent=2))
            ok = (
                audit["scored_count"] == 500
                and audit["unique_scored_ids"] == 500
                and audit["sample_scored_overlap"] == 0
                and audit["model_available"]
            )
            return 0 if ok else 1

        if args.mode == "dry-run":
            scored = engine.load_requests("marketing_requests.csv")
            subset = select_dry_run_cases(scored)
            out_csv = args.output or (CFG_CODE_DIR / ".cache" / "dry_run_output.csv")
            ckpt = CFG_CODE_DIR / ".cache" / "checkpoints" / "dry_run_checkpoint.jsonl"
            runner = PipelineRunner(
                use_llm=not args.no_llm,
                inspect_media=not args.no_media,
                selective_llm=not args.no_selective_llm,
                rpm_limit=args.rpm,
                max_workers=args.workers,
            )
            _, stats = runner.run_requests(
                subset, engine, out_csv, checkpoint_path=ckpt, resume=not args.fresh
            )
            summary = evaluate_output_csv(out_csv, subset, engine)
            elapsed = time.perf_counter() - t0
            tr: UsageTracker = stats["tracker"]
            print(
                f"Dry-Run ({len(subset)} cases) in {elapsed:.2f}s: "
                f"passed={summary.passed_cases}/{summary.total_expected_cases}, "
                f"schema_errors={len(summary.schema_errors)}, "
                f"calls={tr.total_calls}, retries={tr.retry_count}, failed={tr.failed_calls}, "
                f"429={tr.http_429_count}, 503={tr.http_503_count}, "
                f"tokens={tr.total_tokens} (in={tr.total_input_tokens}, out={tr.total_output_tokens}), "
                f"cost=${tr.total_cost_usd:.6f}, "
                f"cache_hits={stats['cache_hits']}, cache_misses={stats['cache_misses']}"
            )
            for v in summary.verdicts:
                print(f"  {v.case_id}: {'PASS' if v.passed else 'FAIL'} | {'; '.join(v.reasons) or 'OK'}")
            return 0 if summary.failed_cases == 0 and not summary.schema_errors else 1

        if args.mode == "sample":
            out_csv = args.output or (CFG_CODE_DIR / ".cache" / "sample_output_pred.csv")
            samples = engine.load_requests("sample_marketing_requests.csv")
            runner = PipelineRunner(
                use_llm=not args.no_llm,
                inspect_media=not args.no_media,
                selective_llm=not args.no_selective_llm,
                rpm_limit=args.rpm,
                max_workers=1 if args.no_llm else args.workers,
                model_name=args.model,
            )
            runner.run_requests(samples, engine, out_csv)
            bench = compare_against_sample_output(out_csv, engine)
            elapsed = time.perf_counter() - t0
            print(f"Sample Benchmark ({bench.total_samples} cases) completed in {elapsed:.2f}s:")
            print(f"  Allocations exact:      {bench.exact_allocation_matches}/{bench.total_samples}")
            print(f"  Unallocated exact:      {bench.exact_unallocated_matches}/{bench.total_samples}")
            print(f"  Decision metrics exact: {bench.exact_decision_metrics_matches}/{bench.total_samples}")
            print(f"  AB comparison IDs:      {bench.completed_ab_id_matches}/{bench.total_samples}")
            print(f"  Proposed test match:    {bench.proposed_test_presence_matches}/{bench.total_samples}")
            print(f"  Creative rec match:     {bench.creative_rec_presence_matches}/{bench.total_samples}")
            print(f"  Evaluator PASS:         {bench.evaluator_passed_cases}/{bench.total_samples}")
            return 0 if bench.evaluator_passed_cases == bench.total_samples else 1

        if args.mode == "scored":
            out_csv = args.output or (REPO_ROOT / "output.csv")
            scored = engine.load_requests("marketing_requests.csv")
            ckpt = CFG_CODE_DIR / ".cache" / "checkpoints" / "scored_checkpoint.jsonl"
            traces_dir = CFG_CODE_DIR / "evaluation" / "traces"
            runner = PipelineRunner(
                use_llm=not args.no_llm,
                inspect_media=not args.no_media,
                selective_llm=not args.no_selective_llm,
                rpm_limit=args.rpm,
                max_workers=1 if args.no_llm else args.workers,
                model_name=args.model,
            )
            _, stats = runner.run_requests(
                scored,
                engine,
                out_csv,
                checkpoint_path=ckpt,
                traces_dir=traces_dir,
                resume=not args.fresh,
            )
            summary = evaluate_output_csv(out_csv, scored, engine)
            elapsed = time.perf_counter() - t0
            tr = stats["tracker"]
            eval_md_path = CFG_CODE_DIR / "evaluation" / "evaluation.md"
            usage_md_path = CFG_CODE_DIR / "evaluation" / "usage_report.md"
            eval_md_path.write_text(render_evaluation_markdown(summary), encoding="utf-8", newline="\n")
            usage_md_path.write_text(
                render_usage_report_markdown(
                    tr,
                    len(scored),
                    elapsed,
                    runner.settings.gemini_model,
                    cache_hits=stats["cache_hits"],
                    cache_misses=stats["cache_misses"],
                ),
                encoding="utf-8",
                newline="\n",
            )
            print(
                f"Scored run complete: {summary.passed_cases}/{summary.total_expected_cases} passed "
                f"in {elapsed:.2f}s -> {out_csv} | tokens={tr.total_tokens} cost=${tr.total_cost_usd:.6f}"
            )
            return 0 if summary.failed_cases == 0 and not summary.schema_errors else 1

        target_csv = args.output or (REPO_ROOT / "output.csv")
        scored = engine.load_requests("marketing_requests.csv")
        summary = evaluate_output_csv(target_csv, scored, engine)
        print(
            f"Evaluation complete: {summary.passed_cases}/{summary.total_expected_cases} passed, "
            f"schema_errors={len(summary.schema_errors)}"
        )
        return 0 if summary.failed_cases == 0 and not summary.schema_errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
