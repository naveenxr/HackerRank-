"""Phase 6 deterministic CSV serializer and output contract validator."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from agents.models import AgentRecommendationBundle
from campaigniq.models import CaseEvidenceBundle
from engine.models import CaseAnalyticsReport
from engine.optimizer import OptimizationPlan

OUTPUT_COLUMNS: tuple[str, ...] = (
    "case_id",
    "allocations_json",
    "unallocated_budget_usd",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
    "rationale",
)


def _clean_number(val: float | int | None) -> float | int | None:
    """Format whole numbers as int while preserving fractional currency/metric precision."""
    if val is None:
        return None
    f = float(val)
    if f.is_integer():
        return int(f)
    return round(f, 2)


def _compact_json(obj: Any) -> str:
    """Serialize compact single-line JSON preserving Unicode and null/0 semantics."""
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


class OutputRecord(BaseModel):
    """Exact 8-column schema matching dataset/output.csv and dataset/output_json.md."""

    case_id: str
    allocations: list[dict[str, Any]] = Field(default_factory=list)
    unallocated_budget_usd: float | int
    decision_metrics: list[dict[str, Any]] = Field(default_factory=list)
    creative_recommendations: list[dict[str, Any]] = Field(default_factory=list)
    comparisons: list[dict[str, Any]] = Field(default_factory=list)
    evidence_refs: list[dict[str, str]] = Field(default_factory=list)
    rationale: str

    def to_csv_row(self) -> dict[str, str]:
        return {
            "case_id": self.case_id,
            "allocations_json": _compact_json(self.allocations),
            "unallocated_budget_usd": str(_clean_number(self.unallocated_budget_usd)),
            "decision_metrics_json": _compact_json(self.decision_metrics),
            "creative_recommendations_json": _compact_json(self.creative_recommendations),
            "comparisons_json": _compact_json(self.comparisons),
            "evidence_refs_json": _compact_json(self.evidence_refs),
            "rationale": " ".join(self.rationale.split()),
        }


def build_output_record(
    bundle: CaseEvidenceBundle,
    analytics: CaseAnalyticsReport,
    recommendations: AgentRecommendationBundle,
    plan: OptimizationPlan,
) -> OutputRecord:
    """Assemble a schema-compliant OutputRecord from Phase 2-5 outputs."""
    allocations = [
        {
            "ad_variant_id": a.ad_variant_id,
            "scope": {"scope_id": a.scope_id},
            "allocation_usd": _clean_number(a.allocation_usd),
        }
        for a in plan.allocations
    ]

    decision_metrics: list[dict[str, Any]] = []
    for item in analytics.ad_scope_analytics:
        if item.ad_source != "campaign":
            continue
        p = item.primary_metric
        s = item.secondary_constraint
        sec_dict: dict[str, Any] = {
            "name": s.metric_name,
            "value": _clean_number(s.value_pct),
            "unit": s.unit,
            "status": s.status,
            "operator": s.operator,
            "limit": _clean_number(s.limit_pct),
            "meets_limit": s.meets_limit,
        }
        if s.numerator is not None:
            sec_dict["numerator"] = s.numerator
        if s.denominator is not None:
            sec_dict["denominator"] = s.denominator

        decision_metrics.append(
            {
                "ad_variant_id": item.ad_id,
                "scope": {"scope_id": item.scope_id},
                "spend_usd": _clean_number(item.spend_usd),
                "qualifying_outcomes": item.qualifying_outcomes,
                "primary": {
                    "name": p.name,
                    "value": _clean_number(p.value),
                    "unit": p.unit,
                    "status": p.status,
                },
                "secondary": sec_dict,
            }
        )

    creative_recs: list[dict[str, Any]] = []
    if (
        recommendations.request_understanding.asks_for_creative_edit
        or recommendations.request_understanding.asks_for_new_creative
    ):
        for cr in recommendations.creative_recommendations:
            entry: dict[str, Any] = {
                "ad_variant_id": cr.ad_variant_id,
                "element": cr.element,
                "proposed_change": cr.proposed_change,
            }
            if cr.reference:
                entry["reference"] = cr.reference
            if cr.reason:
                entry["reason"] = cr.reason
            if cr.source_id:
                entry["source_id"] = cr.source_id
            creative_recs.append(entry)

    comparisons: list[dict[str, Any]] = []
    for ab in recommendations.comparison_analysis.completed_comparisons:
        comparisons.append(
            {
                "status": "analyzed",
                "comparison_id": ab.comparison_id,
                "arms": ab.arms,
                "varied": ab.varied,
                "held_fixed": ab.held_fixed,
                "finding": ab.finding,
            }
        )
    if (
        recommendations.request_understanding.asks_for_proposed_test
        or recommendations.comparison_analysis.causal_warnings
    ):
        feas = plan.explanation.test_feasibility
        for prop in recommendations.comparison_analysis.proposed_experiments:
            comp_entry: dict[str, Any] = {
                "status": "proposed",
                "comparison_id": None,
                "arms": prop.arms,
                "varied": prop.varied,
                "held_fixed": prop.held_fixed,
                "decision_rule": prop.decision_rule,
            }
            if feas is not None and feas.estimated_cost_usd is not None:
                comp_entry["estimated_cost_usd"] = _clean_number(feas.estimated_cost_usd)
                comp_entry["available_for_test_usd"] = _clean_number(feas.available_for_test_usd)
                comp_entry["fits_budget"] = feas.fits_budget
                if feas.fits_deadline is not None:
                    comp_entry["fits_deadline"] = feas.fits_deadline
            comparisons.append(comp_entry)

    evidence_refs = [
        {"source_id": ref.source_id, "detail": ref.detail}
        for ref in recommendations.evidence_refs
    ]

    rationale = recommendations.reasoning.strip()
    if plan.explanation.summary_rationale:
        if not rationale:
            rationale = plan.explanation.summary_rationale
        elif plan.explanation.unallocated_reason and "unallocated" not in rationale.lower() and plan.unallocated_budget_usd > 0:
            rationale = f"{rationale} {plan.explanation.unallocated_reason}"

    return OutputRecord(
        case_id=bundle.request.case_id,
        allocations=allocations,
        unallocated_budget_usd=_clean_number(plan.unallocated_budget_usd) or 0,
        decision_metrics=decision_metrics,
        creative_recommendations=creative_recs,
        comparisons=comparisons,
        evidence_refs=evidence_refs,
        rationale=rationale,
    )


def serialize_output_csv(records: list[OutputRecord], output_path: Path) -> Path:
    """Write OutputRecord list to UTF-8 LF CSV with exact header order."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="\n") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=list(OUTPUT_COLUMNS),
            lineterminator="\n",
            quoting=csv.QUOTE_MINIMAL,
        )
        writer.writeheader()
        for rec in records:
            writer.writerow(rec.to_csv_row())
    return output_path


def validate_csv_file(csv_path: Path, expected_case_ids: list[str]) -> list[str]:
    """Validate serialized CSV encoding, LF line endings, header, coverage, and JSON arrays."""
    errors: list[str] = []
    if not csv_path.exists():
        return [f"Missing CSV file: {csv_path}"]

    raw_bytes = csv_path.read_bytes()
    if b"\r\n" in raw_bytes:
        errors.append("CSV contains CRLF line endings; LF required.")
    try:
        raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        return [f"CSV is not valid UTF-8: {exc}"]

    with csv_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        if tuple(reader.fieldnames or ()) != OUTPUT_COLUMNS:
            errors.append(f"Header mismatch: {reader.fieldnames} != {list(OUTPUT_COLUMNS)}")
            return errors
        rows = list(reader)

    if len(rows) != len(expected_case_ids):
        errors.append(f"Row count mismatch: {len(rows)} != {len(expected_case_ids)}")

    seen: set[str] = set()
    for idx, row in enumerate(rows):
        cid = row["case_id"]
        if cid in seen:
            errors.append(f"Duplicate case_id in CSV: {cid}")
        seen.add(cid)

        try:
            float(row["unallocated_budget_usd"])
        except (TypeError, ValueError):
            errors.append(f"Row {idx} ({cid}): invalid unallocated_budget_usd={row['unallocated_budget_usd']!r}")

        for col in (
            "allocations_json",
            "decision_metrics_json",
            "creative_recommendations_json",
            "comparisons_json",
            "evidence_refs_json",
        ):
            cell = row[col]
            if "\n" in cell or "\r" in cell:
                errors.append(f"Row {idx} ({cid}): multiline JSON in {col}")
            try:
                parsed = json.loads(cell)
                if not isinstance(parsed, list) or not all(isinstance(x, dict) for x in parsed):
                    errors.append(f"Row {idx} ({cid}): {col} must be a JSON array of objects")
            except json.JSONDecodeError as exc:
                errors.append(f"Row {idx} ({cid}): invalid JSON in {col}: {exc}")

        if not row["rationale"].strip():
            errors.append(f"Row {idx} ({cid}): empty rationale")

    missing = set(expected_case_ids) - seen
    extra = seen - set(expected_case_ids)
    if missing:
        errors.append(f"Missing case_ids: {sorted(missing)[:10]}")
    if extra:
        errors.append(f"Unexpected case_ids: {sorted(extra)[:10]}")

    return errors

