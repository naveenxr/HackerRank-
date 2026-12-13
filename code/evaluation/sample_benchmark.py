"""Phase 6 Sample Benchmark comparing 37 generated predictions against dataset/sample_output.csv."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from pydantic import BaseModel, Field

from campaigniq.config import DATASET_DIR
from campaigniq.retrieval import RetrievalEngine
from evaluation.evaluate import EvaluationSummary, evaluate_output_csv


class SampleComparisonMetrics(BaseModel):
    """Field-level comparison summary across the 37 worked sample cases."""

    total_samples: int
    exact_allocation_matches: int
    exact_unallocated_matches: int
    exact_decision_metrics_matches: int
    completed_ab_id_matches: int
    proposed_test_presence_matches: int
    creative_rec_presence_matches: int
    evidence_citation_valid_cases: int
    rationale_non_empty_cases: int
    evaluator_passed_cases: int
    mismatches: list[str] = Field(default_factory=list)
    evaluation_summary: EvaluationSummary


def compare_against_sample_output(
    pred_csv_path: Path,
    engine: RetrievalEngine,
    expected_csv_path: Path | None = None,
) -> SampleComparisonMetrics:
    """Evaluate predictions on all 37 sample cases against dataset/sample_output.csv."""
    expected_path = expected_csv_path or (DATASET_DIR / "sample_output.csv")
    samples = engine.load_requests("sample_marketing_requests.csv")
    eval_summary = evaluate_output_csv(pred_csv_path, samples, engine)

    with expected_path.open("r", encoding="utf-8", newline="") as f:
        exp_rows = {r["case_id"]: r for r in csv.DictReader(f)}
    with pred_csv_path.open("r", encoding="utf-8", newline="") as f:
        pred_rows = {r["case_id"]: r for r in csv.DictReader(f)}

    alloc_matches = 0
    unalloc_matches = 0
    dm_matches = 0
    ab_matches = 0
    prop_matches = 0
    cr_matches = 0
    ev_valid = 0
    rat_nonempty = 0
    mismatches: list[str] = []

    for req in samples:
        cid = req.case_id
        exp = exp_rows[cid]
        pred = pred_rows.get(cid)
        if pred is None:
            mismatches.append(f"{cid}: missing prediction row")
            continue

        # 1. Exact allocations match
        exp_alloc = {
            (x["scope"]["scope_id"], x["ad_variant_id"]): float(x["allocation_usd"])
            for x in json.loads(exp["allocations_json"])
        }
        pred_alloc = {
            (x["scope"]["scope_id"], x["ad_variant_id"]): float(x["allocation_usd"])
            for x in json.loads(pred["allocations_json"])
        }
        if exp_alloc == pred_alloc:
            alloc_matches += 1
        else:
            mismatches.append(f"{cid} allocations mismatch: pred={pred_alloc} != exp={exp_alloc}")

        # 2. Exact unallocated budget match
        if abs(float(pred["unallocated_budget_usd"]) - float(exp["unallocated_budget_usd"])) <= 1e-2:
            unalloc_matches += 1
        else:
            mismatches.append(
                f"{cid} unallocated mismatch: pred={pred['unallocated_budget_usd']} != exp={exp['unallocated_budget_usd']}"
            )

        # 3. Exact decision_metrics primary & secondary match
        exp_dms = {
            (x["scope"]["scope_id"], x["ad_variant_id"]): x
            for x in json.loads(exp["decision_metrics_json"])
        }
        pred_dms = {
            (x["scope"]["scope_id"], x["ad_variant_id"]): x
            for x in json.loads(pred["decision_metrics_json"])
        }
        dm_ok = True
        for k, ev_dm in exp_dms.items():
            pd_dm = pred_dms.get(k)
            if pd_dm is None:
                dm_ok = False
                mismatches.append(f"{cid} decision_metrics missing {k}")
                break
            ep, pp = ev_dm["primary"], pd_dm["primary"]
            es, ps = ev_dm["secondary"], pd_dm["secondary"]
            if ep["status"] != pp["status"] or es["status"] != ps["status"] or es["meets_limit"] is not ps["meets_limit"]:
                dm_ok = False
                mismatches.append(f"{cid} {k} status/meets_limit mismatch")
                break
            if ep["value"] is not None and (pp["value"] is None or abs(ep["value"] - pp["value"]) > 0.02):
                dm_ok = False
                mismatches.append(f"{cid} {k} primary value mismatch: {pp['value']} != {ep['value']}")
                break
            if es["value"] is not None and (ps["value"] is None or abs(es["value"] - ps["value"]) > 0.02):
                dm_ok = False
                mismatches.append(f"{cid} {k} secondary value mismatch: {ps['value']} != {es['value']}")
                break
        if dm_ok:
            dm_matches += 1

        # 4. Completed A/B test IDs & proposed test presence
        exp_comps = json.loads(exp["comparisons_json"])
        pred_comps = json.loads(pred["comparisons_json"])
        exp_ab_ids = {c["comparison_id"] for c in exp_comps if c.get("status") == "analyzed"}
        pred_ab_ids = {c["comparison_id"] for c in pred_comps if c.get("status") == "analyzed"}
        if exp_ab_ids == pred_ab_ids:
            ab_matches += 1
        else:
            mismatches.append(f"{cid} analyzed AB IDs mismatch: {pred_ab_ids} != {exp_ab_ids}")

        exp_has_prop = any(c.get("status") == "proposed" for c in exp_comps)
        pred_has_prop = any(c.get("status") == "proposed" for c in pred_comps)
        if exp_has_prop == pred_has_prop:
            prop_matches += 1
        else:
            mismatches.append(f"{cid} proposed test presence mismatch: pred={pred_has_prop} != exp={exp_has_prop}")

        # 5. Creative recommendation presence alignment
        exp_has_cr = bool(json.loads(exp["creative_recommendations_json"]))
        pred_has_cr = bool(json.loads(pred["creative_recommendations_json"]))
        if exp_has_cr == pred_has_cr:
            cr_matches += 1
        else:
            mismatches.append(f"{cid} creative rec presence mismatch: pred={pred_has_cr} != exp={exp_has_cr}")

        # 6. Evidence & rationale
        verdict = next((v for v in eval_summary.verdicts if v.case_id == cid), None)
        if verdict and verdict.evidence_grounded:
            ev_valid += 1
        if pred["rationale"].strip():
            rat_nonempty += 1

    return SampleComparisonMetrics(
        total_samples=len(samples),
        exact_allocation_matches=alloc_matches,
        exact_unallocated_matches=unalloc_matches,
        exact_decision_metrics_matches=dm_matches,
        completed_ab_id_matches=ab_matches,
        proposed_test_presence_matches=prop_matches,
        creative_rec_presence_matches=cr_matches,
        evidence_citation_valid_cases=ev_valid,
        rationale_non_empty_cases=rat_nonempty,
        evaluator_passed_cases=eval_summary.passed_cases,
        mismatches=mismatches,
        evaluation_summary=eval_summary,
    )

