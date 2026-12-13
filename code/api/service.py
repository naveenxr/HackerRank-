"""Backend service bridging FastAPI with existing CampaignIQ AI Python modules."""

from __future__ import annotations

import csv
import json
import threading
import uuid
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agents.creative_agent import CreativeAgent, compute_ad_content_hash
from agents.models import ImageInspectionResult, VideoInspectionResult
from agents.recommendation_agent import RecommendationAgent
from api.schemas import (
    CampaignChartPoint,
    CampaignDetailResponse,
    CampaignSummary,
    CaseAnalysisResponse,
    CreativeAssetSummary,
    HealthResponse,
    ObjectiveBreakdownItem,
    OptimizeJobResponse,
    OptimizeRequest,
    OverviewResponse,
    ReportsSummaryResponse,
    RequestListItem,
    UnsupportedMetricNote,
)
from campaigniq.config import CODE_DIR, DATASET_DIR, REPO_ROOT, get_settings
from campaigniq.models import AdCreative, MarketingRequest
from campaigniq.retrieval import RetrievalEngine
from engine.analyzer import analyze_case
from engine.candidate_generator import generate_candidates
from engine.confidence import evaluate_confidence
from engine.optimizer import optimize_budget
from engine.output_serializer import (
    OutputRecord,
    serialize_output_csv,
    validate_csv_file,
)
from main import CheckpointEntry, PipelineRunner, _load_checkpoint


def _media_path_to_url(path: Path) -> str | None:
    """Convert an on-disk dataset/media or cache frame path to an /api/media/... URL."""
    resolved = path.resolve()
    media_root = (DATASET_DIR / "media").resolve()
    frames_root = (CODE_DIR / ".cache" / "frames").resolve()
    if resolved.is_relative_to(media_root):
        rel = resolved.relative_to(media_root).as_posix()
        return f"/api/media/dataset/{rel}"
    if resolved.is_relative_to(frames_root):
        rel = resolved.relative_to(frames_root).as_posix()
        return f"/api/media/frames/{rel}"
    return None


class DashboardService:
    """Thread-safe service wrapping RetrievalEngine, analytics, agents, and optimization jobs."""

    def __init__(self) -> None:
        self.settings = get_settings()
        self._lock = threading.Lock()
        self._jobs: dict[str, OptimizeJobResponse] = {}
        self._executor = ThreadPoolExecutor(max_workers=2)
        self._jobs_dir = CODE_DIR / ".cache" / "api_jobs"
        self._jobs_dir.mkdir(parents=True, exist_ok=True)
        self._overview_cache: OverviewResponse | None = None

    def _load_output_rows(self) -> dict[str, dict[str, Any]]:
        out_path = REPO_ROOT / "output.csv"
        if not out_path.exists():
            return {}
        parsed: dict[str, dict[str, Any]] = {}
        with out_path.open("r", encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                parsed[row["case_id"]] = {
                    "case_id": row["case_id"],
                    "allocations": json.loads(row["allocations_json"]),
                    "unallocated_budget_usd": float(row["unallocated_budget_usd"]),
                    "decision_metrics": json.loads(row["decision_metrics_json"]),
                    "creative_recommendations": json.loads(row["creative_recommendations_json"]),
                    "comparisons": json.loads(row["comparisons_json"]),
                    "evidence_refs": json.loads(row["evidence_refs_json"]),
                    "rationale": row["rationale"],
                }
        return parsed

    def _load_scored_checkpoints(self) -> dict[str, CheckpointEntry]:
        ckpt = CODE_DIR / ".cache" / "checkpoints" / "scored_checkpoint.jsonl"
        return _load_checkpoint(ckpt)

    def _load_creative_cache_for_ad(
        self, ad: AdCreative
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Read cached image/video inspection payloads if available on disk without running LLM."""
        cache_dir = CODE_DIR / ".cache" / "creative_cache"
        if not cache_dir.exists():
            return [], []
        imgs: list[dict[str, Any]] = []
        vids: list[dict[str, Any]] = []
        for p in sorted(cache_dir.glob(f"img_{ad.ad_id}_*_v1.json")):
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
                for item in raw.get("results", []):
                    res = ImageInspectionResult.model_validate(item)
                    d = res.model_dump()
                    url = _media_path_to_url(Path(res.media_path))
                    if url:
                        d["media_url"] = url
                    imgs.append(d)
                break
            except Exception:
                continue
        for p in sorted(cache_dir.glob(f"vid_{ad.ad_id}_*_v1.json")):
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
                res = VideoInspectionResult.model_validate(raw["result"])
                d = res.model_dump()
                url = _media_path_to_url(Path(res.media_path))
                if url:
                    d["media_url"] = url
                for ef in d.get("extracted_frames", []):
                    furl = _media_path_to_url(Path(ef["frame_path"]))
                    if furl:
                        ef["frame_url"] = furl
                vids.append(d)
                break
            except Exception:
                continue
        return imgs, vids

    def _serialize_ad(
        self, ad: AdCreative, include_inspections: bool = True
    ) -> CreativeAssetSummary:
        urls = [u for p in ad.media_paths if (u := _media_path_to_url(p)) is not None]
        imgs: list[dict[str, Any]] = []
        vids: list[dict[str, Any]] = []
        if include_inspections:
            imgs, vids = self._load_creative_cache_for_ad(ad)
            # If video frames are not cached yet, inspect metadata/FFmpeg locally without LLM
            if not imgs and not vids and ad.media_paths and all(p.exists() for p in ad.media_paths):
                ca = CreativeAgent(llm=None, enable_cache=False)
                if ad.media_type in ("image", "carousel"):
                    imgs = [
                        {
                            **x.model_dump(),
                            "media_url": _media_path_to_url(Path(x.media_path)),
                        }
                        for x in ca.inspect_image_ad(ad, "dashboard", "")
                    ]
        inspected_llm = any(i.get("inspected_with_llm") for i in imgs) or any(
            v.get("inspected_with_llm") for v in vids
        )
        return CreativeAssetSummary(
            ad_id=ad.ad_id,
            campaign_id=ad.campaign_id,
            brand=ad.brand,
            ad_source=ad.ad_source,
            media_type=ad.media_type,
            ad_copy=ad.ad_copy,
            cta=ad.cta,
            media_urls=urls,
            inspected_with_llm=inspected_llm,
            image_inspections=imgs,
            video_inspections=vids,
        )

    def get_health(self) -> HealthResponse:
        with RetrievalEngine(self.settings) as eng:
            scored = eng.load_requests("marketing_requests.csv")
        out_rows = self._load_output_rows()
        return HealthResponse(
            status="ok",
            gemini_api_configured=bool(self.settings.gemini_api_key),
            gemini_model=self.settings.gemini_model,
            scored_requests_count=len(scored),
            output_csv_ready=len(out_rows) == len(scored) and len(scored) > 0,
            output_csv_rows=len(out_rows),
        )

    def get_overview(self) -> OverviewResponse:
        with self._lock:
            if self._overview_cache is not None:
                return self._overview_cache

        out_rows = self._load_output_rows()
        with RetrievalEngine(self.settings) as eng:
            briefs = eng.load_briefs()
            scored = eng.load_requests("marketing_requests.csv")

            camp_reqs: dict[str, list[MarketingRequest]] = defaultdict(list)
            camp_brands: dict[str, str] = {}
            for cid in briefs:
                c_ads, _ = eng.get_ads_for_campaign(cid)
                camp_brands[cid] = c_ads[0].brand if c_ads else briefs[cid].title.split("·")[0].strip()

            total_req_budget = 0.0
            total_alloc = 0.0
            total_unalloc = 0.0
            total_hist_spend = 0.0
            total_conf_outcomes = 0
            net_value_cases = 0
            total_net_value = 0.0
            has_net_value = False

            obj_buckets: dict[str, dict[str, float | int]] = defaultdict(
                lambda: {"cases": 0, "budget": 0.0, "alloc": 0.0, "unalloc": 0.0}
            )
            camp_stats: dict[str, dict[str, float | int]] = defaultdict(
                lambda: {"alloc": 0.0, "unalloc": 0.0, "spend": 0.0, "outcomes": 0, "budget": 0.0}
            )

            seen_deliveries: set[str] = set()

            for req in scored:
                camp_reqs[req.campaign_id].append(req)
                total_req_budget += req.budget_usd
                camp_stats[req.campaign_id]["budget"] += req.budget_usd

                out_r = out_rows.get(req.case_id)
                alloc_amt = (
                    sum(float(x["allocation_usd"]) for x in out_r["allocations"])
                    if out_r
                    else 0.0
                )
                unalloc_amt = float(out_r["unallocated_budget_usd"]) if out_r else req.budget_usd
                total_alloc += alloc_amt
                total_unalloc += unalloc_amt
                camp_stats[req.campaign_id]["alloc"] += alloc_amt
                camp_stats[req.campaign_id]["unalloc"] += unalloc_amt

                obj_b = obj_buckets[req.objective]
                obj_b["cases"] += 1
                obj_b["budget"] += req.budget_usd
                obj_b["alloc"] += alloc_amt
                obj_b["unalloc"] += unalloc_amt

                if req.objective == "net_value":
                    net_value_cases += 1

                bundle = eng.retrieve_case(req)
                analytics = analyze_case(bundle)
                for item in analytics.ad_scope_analytics:
                    if item.ad_source != "campaign":
                        continue
                    for d in item.deliveries:
                        if d.delivery_id not in seen_deliveries:
                            seen_deliveries.add(d.delivery_id)
                            total_hist_spend += d.spend_usd
                            camp_stats[req.campaign_id]["spend"] += d.spend_usd
                            if d.qualifying_outcomes is not None:
                                total_conf_outcomes += d.qualifying_outcomes
                                camp_stats[req.campaign_id]["outcomes"] += d.qualifying_outcomes
                    if (
                        req.objective == "net_value"
                        and item.eligible_for_funding
                        and item.primary_metric.value is not None
                    ):
                        total_net_value += item.primary_metric.value
                        has_net_value = True

        avg_cpo = (
            round(total_hist_spend / total_conf_outcomes, 2)
            if total_conf_outcomes > 0
            else None
        )

        by_campaign = []
        for cid in sorted(briefs.keys()):
            st = camp_stats[cid]
            q = int(st["outcomes"])
            sp = round(float(st["spend"]), 2)
            by_campaign.append(
                CampaignChartPoint(
                    campaign_id=cid,
                    brand=camp_brands.get(cid, cid),
                    title=briefs[cid].title,
                    requests_count=len(camp_reqs[cid]),
                    total_request_budget_usd=round(float(st["budget"]), 2),
                    allocated_budget_usd=round(float(st["alloc"]), 2),
                    unallocated_budget_usd=round(float(st["unalloc"]), 2),
                    historical_spend_usd=sp,
                    confirmed_outcomes=q,
                    avg_cpo_usd=round(sp / q, 2) if q > 0 else None,
                )
            )

        by_objective = [
            ObjectiveBreakdownItem(
                objective=obj,
                cases_count=int(vals["cases"]),
                budget_usd=round(float(vals["budget"]), 2),
                allocated_usd=round(float(vals["alloc"]), 2),
                unallocated_usd=round(float(vals["unalloc"]), 2),
            )
            for obj, vals in sorted(obj_buckets.items())
        ]

        overview = OverviewResponse(
            total_campaigns=len(briefs),
            total_scored_requests=len(scored),
            total_request_budget_usd=round(total_req_budget, 2),
            total_allocated_budget_usd=round(total_alloc, 2),
            total_unallocated_budget_usd=round(total_unalloc, 2),
            total_historical_spend_usd=round(total_hist_spend, 2),
            total_confirmed_outcomes=total_conf_outcomes,
            avg_cost_per_outcome_usd=avg_cpo,
            net_value_cases_count=net_value_cases,
            total_net_value_usd=round(total_net_value, 2) if has_net_value else None,
            unsupported_metrics=[
                UnsupportedMetricNote(
                    metric="revenue",
                    reason=(
                        "Gross retail revenue is not recorded in delivery_report, outcome_reports, "
                        "or marketing_requests.csv (only 52 net_value cases provide unit contribution)."
                    ),
                ),
                UnsupportedMetricNote(
                    metric="roas",
                    reason=(
                        "Return on Ad Spend (ROAS) cannot be computed without gross revenue; "
                        "CampaignIQ optimizes cost_per_outcome, max_confirmed_outcomes, and net_value."
                    ),
                ),
            ],
            by_campaign=by_campaign,
            by_objective=by_objective,
        )
        with self._lock:
            self._overview_cache = overview
        return overview

    def list_campaigns(self) -> list[CampaignSummary]:
        out_rows = self._load_output_rows()
        with RetrievalEngine(self.settings) as eng:
            briefs = eng.load_briefs()
            scored = eng.load_requests("marketing_requests.csv")
            reqs_by_camp: dict[str, list[MarketingRequest]] = defaultdict(list)
            for r in scored:
                reqs_by_camp[r.campaign_id].append(r)

            items: list[CampaignSummary] = []
            for cid in sorted(briefs.keys()):
                brief = briefs[cid]
                c_ads, p_ads = eng.get_ads_for_campaign(cid)
                brand = c_ads[0].brand if c_ads else brief.title.split("·")[0].strip()
                reqs = reqs_by_camp[cid]
                alloc = sum(
                    sum(float(x["allocation_usd"]) for x in out_rows[r.case_id]["allocations"])
                    for r in reqs
                    if r.case_id in out_rows
                )
                unalloc = sum(
                    float(out_rows[r.case_id]["unallocated_budget_usd"])
                    for r in reqs
                    if r.case_id in out_rows
                )
                items.append(
                    CampaignSummary(
                        campaign_id=cid,
                        brand=brand,
                        title=brief.title,
                        summary=brief.summary,
                        total_budget_usd=brief.total_budget_usd,
                        testing_allowance_usd=brief.testing_allowance_usd,
                        decision_deadline_desc=brief.decision_deadline_desc,
                        ads_count=len(c_ads),
                        peer_ads_count=len(p_ads),
                        requests_count=len(reqs),
                        allocated_budget_usd=round(alloc, 2),
                        unallocated_budget_usd=round(unalloc, 2),
                    )
                )
        return items

    def get_campaign_detail(self, campaign_id: str) -> CampaignDetailResponse | None:
        out_rows = self._load_output_rows()
        with RetrievalEngine(self.settings) as eng:
            briefs = eng.load_briefs()
            if campaign_id not in briefs:
                return None
            brief = briefs[campaign_id]
            c_ads, p_ads = eng.get_ads_for_campaign(campaign_id)
            brand = c_ads[0].brand if c_ads else brief.title.split("·")[0].strip()
            scored = [r for r in eng.load_requests("marketing_requests.csv") if r.campaign_id == campaign_id]

            alloc = sum(
                sum(float(x["allocation_usd"]) for x in out_rows[r.case_id]["allocations"])
                for r in scored
                if r.case_id in out_rows
            )
            unalloc = sum(
                float(out_rows[r.case_id]["unallocated_budget_usd"])
                for r in scored
                if r.case_id in out_rows
            )
            summary = CampaignSummary(
                campaign_id=campaign_id,
                brand=brand,
                title=brief.title,
                summary=brief.summary,
                total_budget_usd=brief.total_budget_usd,
                testing_allowance_usd=brief.testing_allowance_usd,
                decision_deadline_desc=brief.decision_deadline_desc,
                ads_count=len(c_ads),
                peer_ads_count=len(p_ads),
                requests_count=len(scored),
                allocated_budget_usd=round(alloc, 2),
                unallocated_budget_usd=round(unalloc, 2),
            )
            ads_serialized = [self._serialize_ad(a, include_inspections=True) for a in c_ads + p_ads]
            req_items = [self._to_request_item(r, brand, out_rows.get(r.case_id)) for r in scored]
            return CampaignDetailResponse(
                campaign=summary,
                brief_raw=brief.raw_text,
                primary_metric_desc=brief.primary_metric_desc,
                qualifying_outcome_desc=brief.qualifying_outcome_desc,
                ads=ads_serialized,
                requests=req_items,
            )

    def _to_request_item(
        self,
        req: MarketingRequest,
        brand: str,
        out_row: dict[str, Any] | None,
    ) -> RequestListItem:
        alloc = sum(float(x["allocation_usd"]) for x in out_row["allocations"]) if out_row else 0.0
        unalloc = float(out_row["unallocated_budget_usd"]) if out_row else req.budget_usd
        return RequestListItem(
            case_id=req.case_id,
            campaign_id=req.campaign_id,
            brand=brand,
            as_of=req.as_of.isoformat(),
            decision_deadline=req.decision_deadline.isoformat(),
            budget_usd=req.budget_usd,
            objective=req.objective,
            success_event=req.success_event,
            secondary_metric=req.secondary_metric,
            secondary_operator=req.secondary_operator,
            secondary_limit_pct=req.secondary_limit_pct,
            question=req.question,
            allocated_usd=round(alloc, 2),
            unallocated_usd=round(unalloc, 2),
        )

    def list_requests(
        self,
        campaign_id: str | None = None,
        objective: str | None = None,
        limit: int = 500,
    ) -> list[RequestListItem]:
        out_rows = self._load_output_rows()
        with RetrievalEngine(self.settings) as eng:
            briefs = eng.load_briefs()
            brand_map: dict[str, str] = {}
            for cid in briefs:
                c_ads, _ = eng.get_ads_for_campaign(cid)
                brand_map[cid] = c_ads[0].brand if c_ads else cid
            scored = eng.load_requests("marketing_requests.csv")
            items: list[RequestListItem] = []
            for r in scored:
                if campaign_id and r.campaign_id != campaign_id:
                    continue
                if objective and r.objective != objective:
                    continue
                items.append(self._to_request_item(r, brand_map.get(r.campaign_id, r.campaign_id), out_rows.get(r.case_id)))
                if len(items) >= limit:
                    break
            return items

    def get_case_analysis(self, case_id: str) -> CaseAnalysisResponse | None:
        out_rows = self._load_output_rows()
        with RetrievalEngine(self.settings) as eng:
            scored = {r.case_id: r for r in eng.load_requests("marketing_requests.csv")}
            req = scored.get(case_id)
            if req is None:
                return None
            bundle = eng.retrieve_case(req)
            analytics = analyze_case(bundle)
            # Use offline RecommendationAgent + cached media inspection (no unprompted LLM spend on GET)
            rec_agent = RecommendationAgent(llm=None, inspect_media=True, selective_llm=True)
            recs = rec_agent.run(bundle, analytics)
            cands = generate_candidates(bundle, analytics, recs)
            conf = evaluate_confidence(analytics, cands, recs)

            # Enrich creative_inspection with cached LLM image/video insights if present on disk
            enriched_imgs: list[dict[str, Any]] = []
            enriched_vids: list[dict[str, Any]] = []
            for ad in bundle.campaign_ads + bundle.peer_ads:
                c_imgs, c_vids = self._load_creative_cache_for_ad(ad)
                enriched_imgs.extend(c_imgs)
                enriched_vids.extend(c_vids)

            rec_dict = recs.model_dump(mode="json")
            if enriched_imgs:
                rec_dict["creative_inspection"]["image_inspections"] = enriched_imgs
            if enriched_vids:
                rec_dict["creative_inspection"]["video_inspections"] = enriched_vids

            brand = bundle.campaign_ads[0].brand if bundle.campaign_ads else req.campaign_id
            trace_path = CODE_DIR / "evaluation" / "traces" / f"{case_id}.json"
            trace_data = (
                json.loads(trace_path.read_text(encoding="utf-8"))
                if trace_path.exists()
                else None
            )

            return CaseAnalysisResponse(
                request=self._to_request_item(req, brand, out_rows.get(case_id)),
                brief_title=bundle.brief.title,
                brief_summary=bundle.brief.summary,
                scopes=[s.model_dump(mode="json") for s in bundle.scopes],
                ad_limits=[l.model_dump(mode="json") for l in bundle.ad_limits_latest.values()],
                analytics=analytics.model_dump(mode="json"),
                candidates=[c.model_dump(mode="json") for c in cands],
                confidence=conf.model_dump(mode="json"),
                saved_output=out_rows.get(case_id),
                recommendation_bundle=rec_dict,
                evidence_provenance=analytics.evidence_provenance,
                trace=trace_data,
            )

    def start_optimize_job(self, payload: OptimizeRequest) -> OptimizeJobResponse | None:
        with RetrievalEngine(self.settings) as eng:
            scored = {r.case_id: r for r in eng.load_requests("marketing_requests.csv")}
            req = scored.get(payload.case_id)
            if req is None:
                return None

        job_id = uuid.uuid4().hex[:12]
        job = OptimizeJobResponse(
            job_id=job_id,
            case_id=payload.case_id,
            status="queued",
            use_llm=payload.use_llm,
            inspect_media=payload.inspect_media,
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        with self._lock:
            self._jobs[job_id] = job

        self._executor.submit(self._execute_job, job_id, req, payload)
        return job

    def _execute_job(
        self,
        job_id: str,
        req: MarketingRequest,
        payload: OptimizeRequest,
    ) -> None:
        with self._lock:
            self._jobs[job_id] = self._jobs[job_id].model_copy(update={"status": "running"})

        try:
            with RetrievalEngine(self.settings) as eng:
                runner = PipelineRunner(
                    use_llm=payload.use_llm,
                    inspect_media=payload.inspect_media,
                    selective_llm=payload.selective_llm,
                    rpm_limit=14.0,
                    max_workers=1,
                )
                entry = runner.process_request(req, eng)

                job_csv = self._jobs_dir / f"{job_id}.csv"
                serialize_output_csv([entry.output_record], job_csv)
                errs = validate_csv_file(job_csv, [req.case_id])
                if errs:
                    raise RuntimeError(f"CSV validation failed: {errs}")

                result_data = {
                    "case_id": req.case_id,
                    "algorithm_used": entry.trace.get("algorithm_used", "deterministic"),
                    "allocations": entry.output_record.allocations,
                    "unallocated_budget_usd": entry.output_record.unallocated_budget_usd,
                    "decision_metrics": entry.output_record.decision_metrics,
                    "creative_recommendations": entry.output_record.creative_recommendations,
                    "comparisons": entry.output_record.comparisons,
                    "evidence_refs": entry.output_record.evidence_refs,
                    "rationale": entry.output_record.rationale,
                    "validation_valid": entry.trace.get("validation_valid", True),
                    "optimization_time_ms": entry.optimization_time_ms,
                    "llm_calls": len(entry.token_records),
                    "llm_tokens": sum(t.total_tokens for t in entry.token_records),
                    "cache_hits": entry.cache_hits,
                    "cache_misses": entry.cache_misses,
                }
                with self._lock:
                    self._jobs[job_id] = self._jobs[job_id].model_copy(
                        update={
                            "status": "completed",
                            "completed_at": datetime.now(timezone.utc).isoformat(),
                            "result": result_data,
                            "output_record": entry.output_record.to_csv_row(),
                            "csv_download_url": f"/api/reports/download/job/{job_id}",
                        }
                    )
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._jobs[job_id] = self._jobs[job_id].model_copy(
                    update={
                        "status": "failed",
                        "completed_at": datetime.now(timezone.utc).isoformat(),
                        "error": f"{type(exc).__name__}: {exc}",
                    }
                )

    def get_job(self, job_id: str) -> OptimizeJobResponse | None:
        with self._lock:
            return self._jobs.get(job_id)

    def get_job_csv_path(self, job_id: str) -> Path | None:
        p = self._jobs_dir / f"{job_id}.csv"
        return p if p.exists() else None

    def list_creatives(self, campaign_id: str | None = None) -> list[CreativeAssetSummary]:
        with RetrievalEngine(self.settings) as eng:
            briefs = eng.load_briefs()
            cids = [campaign_id] if (campaign_id and campaign_id in briefs) else sorted(briefs.keys())
            out: list[CreativeAssetSummary] = []
            for cid in cids:
                c_ads, p_ads = eng.get_ads_for_campaign(cid)
                for ad in c_ads + p_ads:
                    out.append(self._serialize_ad(ad, include_inspections=True))
            return out

    def get_creative_detail(self, ad_id: str) -> dict[str, Any] | None:
        with RetrievalEngine(self.settings) as eng:
            briefs = eng.load_briefs()
            target_ad: AdCreative | None = None
            for cid in briefs:
                c_ads, p_ads = eng.get_ads_for_campaign(cid)
                for a in c_ads + p_ads:
                    if a.ad_id == ad_id:
                        target_ad = a
                        break
                if target_ad is not None:
                    break
            if target_ad is None:
                return None

            summary = self._serialize_ad(target_ad, include_inspections=True)
            scored = [
                r for r in eng.load_requests("marketing_requests.csv") if r.campaign_id == target_ad.campaign_id
            ]
            ab_comparisons: list[dict[str, Any]] = []
            seen_ab: set[str] = set()
            video_segments: list[dict[str, Any]] = []
            seen_vsm: set[str] = set()

            for req in scored:
                b = eng.retrieve_case(req)
                ad_del_ids = {d.delivery_id for d in b.deliveries + b.peer_deliveries if d.ad_id == ad_id}
                if not ad_del_ids:
                    continue
                a = analyze_case(b)
                for ab in a.historical_summary.completed_ab_tests:
                    if ab.comparison_id not in seen_ab and any(
                        ad_id in arm.ad_ids for arm in ab.arms
                    ):
                        seen_ab.add(ab.comparison_id)
                        ab_comparisons.append({"case_id": req.case_id, **ab.model_dump(mode="json")})
                for vsm in a.historical_summary.video_segment_insights:
                    if vsm.ad_id == ad_id and vsm.segment_report_id not in seen_vsm:
                        seen_vsm.add(vsm.segment_report_id)
                        video_segments.append(vsm.model_dump(mode="json"))

            return {
                "creative": summary.model_dump(),
                "ab_comparisons": ab_comparisons,
                "video_segments": video_segments,
            }

    def get_reports_summary(self) -> ReportsSummaryResponse:
        out_path = REPO_ROOT / "output.csv"
        eval_md = CODE_DIR / "evaluation" / "evaluation.md"
        usage_md = CODE_DIR / "evaluation" / "usage_report.md"

        out_rows = self._load_output_rows()
        eval_info: dict[str, Any] = {"exists": eval_md.exists(), "raw_header": ""}
        verdict_preview: list[dict[str, str]] = []
        if eval_md.exists():
            lines = eval_md.read_text(encoding="utf-8").splitlines()
            for line in lines[:10]:
                if line.startswith("- **"):
                    k, _, v = line[4:].partition(":**")
                    eval_info[k.strip()] = v.strip()
            for line in lines:
                if line.startswith("| `case_") and not line.startswith("| `case_id`"):
                    parts = [p.strip().strip("`") for p in line.strip("|").split("|")]
                    if len(parts) >= 6:
                        verdict_preview.append(
                            {
                                "case_id": parts[0],
                                "verdict": parts[1],
                                "evidence": parts[2],
                                "reasoning": parts[3],
                                "decision": parts[4],
                                "notes": parts[5],
                            }
                        )

        usage_info: dict[str, Any] = {"exists": usage_md.exists(), "models": []}
        if usage_md.exists():
            lines = usage_md.read_text(encoding="utf-8").splitlines()
            for line in lines:
                if line.startswith("- **"):
                    k, _, v = line[4:].partition(":**")
                    usage_info[k.strip()] = v.strip()
                elif line.startswith("| `"):
                    parts = [p.strip().strip("`") for p in line.strip("|").split("|")]
                    if len(parts) >= 11:
                        usage_info["models"].append(
                            {
                                "provider": parts[0],
                                "model": parts[1],
                                "calls": parts[2],
                                "failed": parts[3],
                                "retries": parts[4],
                                "http_429": parts[5],
                                "http_503": parts[6],
                                "input_tokens": parts[7],
                                "output_tokens": parts[8],
                                "total_tokens": parts[9],
                                "estimated_cost": parts[10],
                            }
                        )

        return ReportsSummaryResponse(
            output_csv_exists=out_path.exists(),
            output_csv_rows=len(out_rows),
            evaluation_summary=eval_info,
            usage_summary=usage_info,
            verdict_preview=verdict_preview,
        )
