"""Phase 6 Reusable Evaluator for output.csv verification and evaluation.md reporting."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from campaigniq.models import MarketingRequest
from campaigniq.retrieval import RetrievalEngine
from engine.analyzer import analyze_case
from engine.budget_validator import AllocationDecision, validate_budget_plan
from engine.candidate_generator import generate_candidates
from engine.output_serializer import OUTPUT_COLUMNS, validate_csv_file


class CaseEvaluationVerdict(BaseModel):
    """Per-case evaluation check across Evidence, Reasoning, and Decision axes."""

    case_id: str
    passed: bool
    schema_valid: bool = True
    allocation_valid: bool = True
    budget_reconciled: bool = True
    secondary_compliant: bool = True
    evidence_grounded: bool = True
    metrics_accurate: bool = True
    creative_grounded: bool = True
    comparison_valid: bool = True
    decision_aligned: bool = True
    reasons: list[str] = Field(default_factory=list)


class EvaluationSummary(BaseModel):
    """Aggregate evaluation metrics across a run."""

    csv_path: str
    total_expected_cases: int
    total_rows_parsed: int
    passed_cases: int
    failed_cases: int
    schema_errors: list[str] = Field(default_factory=list)
    duplicate_case_ids: list[str] = Field(default_factory=list)
    missing_case_ids: list[str] = Field(default_factory=list)
    verdicts: list[CaseEvaluationVerdict] = Field(default_factory=list)


def evaluate_output_csv(
    csv_path: Path,
    requests: list[MarketingRequest],
    engine: RetrievalEngine,
) -> EvaluationSummary:
    """Evaluate a generated output.csv against ground-truth SQLite records and constraints."""
    expected_ids = [r.case_id for r in requests]
    req_map = {r.case_id: r for r in requests}
    schema_errors = validate_csv_file(csv_path, expected_ids)

    rows_by_id: dict[str, dict[str, str]] = {}
    duplicates: list[str] = []
    parsed_count = 0

    if csv_path.exists():
        with csv_path.open("r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            if tuple(reader.fieldnames or ()) == OUTPUT_COLUMNS:
                for row in reader:
                    parsed_count += 1
                    cid = row["case_id"]
                    if cid in rows_by_id:
                        duplicates.append(cid)
                    rows_by_id[cid] = row

    missing_ids = [cid for cid in expected_ids if cid not in rows_by_id]
    verdicts: list[CaseEvaluationVerdict] = []

    for req in requests:
        cid = req.case_id
        row = rows_by_id.get(cid)
        if row is None:
            verdicts.append(
                CaseEvaluationVerdict(
                    case_id=cid,
                    passed=False,
                    schema_valid=False,
                    reasons=["Missing row in output CSV."],
                )
            )
            continue

        reasons: list[str] = []
        schema_ok = cid not in duplicates
        alloc_ok = True
        reconciled_ok = True
        sec_ok = True
        ev_ok = True
        metrics_ok = True
        creative_ok = True
        comp_ok = True
        decision_ok = True

        try:
            allocs_raw = json.loads(row["allocations_json"])
            unalloc = float(row["unallocated_budget_usd"])
            dms_raw = json.loads(row["decision_metrics_json"])
            crecs_raw = json.loads(row["creative_recommendations_json"])
            comps_raw = json.loads(row["comparisons_json"])
            evs_raw = json.loads(row["evidence_refs_json"])
        except Exception as exc:  # noqa: BLE001
            verdicts.append(
                CaseEvaluationVerdict(
                    case_id=cid,
                    passed=False,
                    schema_valid=False,
                    reasons=[f"JSON/number parse error: {exc}"],
                )
            )
            continue

        bundle = engine.retrieve_case(req)
        analytics = analyze_case(bundle)
        cands = generate_candidates(bundle, analytics)

        # 1. Allocation & budget reconciliation via Phase 5 deterministic validator
        alloc_decisions: list[AllocationDecision] = []
        for item in allocs_raw:
            scope_obj = item.get("scope") or {}
            alloc_decisions.append(
                AllocationDecision(
                    ad_variant_id=item["ad_variant_id"],
                    scope_id=scope_obj.get("scope_id", ""),
                    allocation_usd=float(item["allocation_usd"]),
                )
            )
        at_most_one = analytics.is_block_reservation_mode or analytics.is_full_budget_alternative_mode
        val_rep = validate_budget_plan(
            alloc_decisions, unalloc, bundle, analytics, cands, at_most_one=at_most_one
        )
        if not val_rep.valid:
            alloc_ok = False
            for v in val_rep.violations:
                if "reconciliation" in v.lower() or "overflow" in v.lower() or "exceeds budget" in v.lower():
                    reconciled_ok = False
                if "Secondary constraint" in v:
                    sec_ok = False
                reasons.append(v)

        # 2. Evidence grounding check
        valid_ids = set(analytics.evidence_provenance.keys()) | {
            req.case_id,
            req.campaign_id,
        } | {a.ad_id for a in bundle.campaign_ads + bundle.peer_ads} | {
            s.scope_id for s in bundle.scopes + bundle.peer_scopes
        }
        if not evs_raw:
            ev_ok = False
            reasons.append("evidence_refs_json is empty.")
        for ref in evs_raw:
            sid = ref.get("source_id")
            if sid not in valid_ids:
                ev_ok = False
                reasons.append(f"Ungrounded evidence source_id: {sid}")

        # 3. Metric correctness check against Phase 3 analytics
        analytics_map = {(a.scope_id, a.ad_id): a for a in analytics.ad_scope_analytics}
        for dm in dms_raw:
            key = ((dm.get("scope") or {}).get("scope_id"), dm.get("ad_variant_id"))
            exp = analytics_map.get(key)
            if exp is None:
                metrics_ok = False
                reasons.append(f"decision_metrics_json references unknown pair {key}")
                continue
            p = dm.get("primary") or {}
            s = dm.get("secondary") or {}
            if p.get("status") != exp.primary_metric.status:
                metrics_ok = False
                reasons.append(f"Primary status mismatch for {key}: {p.get('status')} != {exp.primary_metric.status}")
            if exp.primary_metric.value is not None and p.get("value") is not None:
                if abs(float(p["value"]) - exp.primary_metric.value) > 0.05:
                    metrics_ok = False
                    reasons.append(f"Primary value mismatch for {key}: {p['value']} != {exp.primary_metric.value}")
            if s.get("status") != exp.secondary_constraint.status or s.get("meets_limit") is not exp.secondary_constraint.meets_limit:
                metrics_ok = False
                reasons.append(f"Secondary status/meets_limit mismatch for {key}")

        # 4. Creative recommendation grounding check
        valid_ad_ids = {a.ad_id for a in bundle.campaign_ads + bundle.peer_ads}
        for cr in crecs_raw:
            ad_v = cr.get("ad_variant_id")
            if ad_v is not None and ad_v not in valid_ad_ids:
                creative_ok = False
                reasons.append(f"Creative rec unknown ad_variant_id: {ad_v}")
            src = cr.get("source_id")
            if src is not None and src not in valid_ids:
                creative_ok = False
                reasons.append(f"Creative rec unknown source_id: {src}")

        # 5. Comparison quality check
        valid_comp_ids = {ab.comparison_id for ab in analytics.historical_summary.completed_ab_tests}
        for cp in comps_raw:
            if cp.get("status") == "analyzed":
                cid_comp = cp.get("comparison_id")
                if cid_comp not in valid_comp_ids:
                    comp_ok = False
                    reasons.append(f"Comparison cites missing/post-cutoff comparison_id: {cid_comp}")

        # 6. Decision quality: if eligible candidates exist with positive spend, rationale must exist
        eligible_cands = [c for c in cands if c.status == "eligible"]
        if eligible_cands and req.budget_usd > 0 and not alloc_decisions:
            decision_ok = False
            reasons.append("Eligible candidates exist within budget, yet allocations_json is empty.")
        if not row["rationale"].strip():
            decision_ok = False
            reasons.append("Empty rationale.")

        passed = all(
            [
                schema_ok,
                alloc_ok,
                reconciled_ok,
                sec_ok,
                ev_ok,
                metrics_ok,
                creative_ok,
                comp_ok,
                decision_ok,
            ]
        )
        verdicts.append(
            CaseEvaluationVerdict(
                case_id=cid,
                passed=passed,
                schema_valid=schema_ok,
                allocation_valid=alloc_ok,
                budget_reconciled=reconciled_ok,
                secondary_compliant=sec_ok,
                evidence_grounded=ev_ok,
                metrics_accurate=metrics_ok,
                creative_grounded=creative_ok,
                comparison_valid=comp_ok,
                decision_aligned=decision_ok,
                reasons=reasons,
            )
        )

    passed_cnt = sum(1 for v in verdicts if v.passed)
    return EvaluationSummary(
        csv_path=str(csv_path),
        total_expected_cases=len(expected_ids),
        total_rows_parsed=parsed_count,
        passed_cases=passed_cnt,
        failed_cases=len(verdicts) - passed_cnt,
        schema_errors=schema_errors,
        duplicate_case_ids=duplicates,
        missing_case_ids=missing_ids,
        verdicts=verdicts,
    )


def render_evaluation_markdown(summary: EvaluationSummary) -> str:
    """Render evaluation summary and per-case verdicts into evaluation.md format."""
    lines = [
        "# CampaignIQ AI — Evaluation Report",
        "",
        f"- **Evaluated CSV:** `{summary.csv_path}`",
        f"- **Total Expected Cases:** {summary.total_expected_cases}",
        f"- **Parsed Data Rows:** {summary.total_rows_parsed}",
        f"- **Passed:** {summary.passed_cases}",
        f"- **Failed:** {summary.failed_cases}",
        f"- **CSV Schema Errors:** {len(summary.schema_errors)}",
        "",
    ]
    if summary.schema_errors:
        lines.append("## CSV Schema Errors")
        for err in summary.schema_errors:
            lines.append(f"- {err}")
        lines.append("")

    lines.extend(
        [
            "## Per-Case Verdicts",
            "",
            "| `case_id` | Verdict | Evidence | Reasoning / Metrics | Decision / Budget | Notes |",
            "| :--- | :--- | :--- | :--- | :--- | :--- |",
        ]
    )
    for v in summary.verdicts:
        verdict = "PASS" if v.passed else "FAIL"
        ev_str = "PASS" if v.evidence_grounded else "FAIL"
        rs_str = "PASS" if (v.metrics_accurate and v.creative_grounded and v.comparison_valid) else "FAIL"
        dec_str = "PASS" if (v.allocation_valid and v.budget_reconciled and v.secondary_compliant and v.decision_aligned) else "FAIL"
        notes = "; ".join(v.reasons) if v.reasons else "All checks passed."
        notes = notes.replace("|", "\\|")
        lines.append(f"| `{v.case_id}` | {verdict} | {ev_str} | {rs_str} | {dec_str} | {notes} |")

    return "\n".join(lines) + "\n"

