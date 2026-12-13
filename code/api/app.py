"""FastAPI application exposing CampaignIQ AI backend services."""

from __future__ import annotations

import sys
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

CODE_DIR = Path(__file__).resolve().parent.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from api.schemas import (
    CampaignDetailResponse,
    CampaignSummary,
    CaseAnalysisResponse,
    CreativeAssetSummary,
    HealthResponse,
    OptimizeJobResponse,
    OptimizeRequest,
    OverviewResponse,
    ReportsSummaryResponse,
    RequestListItem,
)
from api.service import DashboardService
from campaigniq.config import CODE_DIR as CFG_CODE_DIR, DATASET_DIR, REPO_ROOT

app = FastAPI(
    title="CampaignIQ AI API",
    version="0.1.0",
    description="REST API layer over the CampaignIQ AI retrieval, analytics, agent, optimization, and evaluation backend.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_credentials=True,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

service = DashboardService()


@app.get("/api/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return service.get_health()


@app.get("/api/overview", response_model=OverviewResponse)
def overview() -> OverviewResponse:
    return service.get_overview()


@app.get("/api/campaigns", response_model=list[CampaignSummary])
def list_campaigns() -> list[CampaignSummary]:
    return service.list_campaigns()


@app.get("/api/campaigns/{campaign_id}", response_model=CampaignDetailResponse)
def get_campaign(campaign_id: str) -> CampaignDetailResponse:
    detail = service.get_campaign_detail(campaign_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Campaign {campaign_id} not found")
    return detail


@app.get("/api/requests", response_model=list[RequestListItem])
def list_requests(
    campaign_id: str | None = Query(default=None),
    objective: str | None = Query(default=None),
    limit: int = Query(default=500, ge=1, le=500),
) -> list[RequestListItem]:
    return service.list_requests(campaign_id=campaign_id, objective=objective, limit=limit)


@app.get("/api/requests/{case_id}/analysis", response_model=CaseAnalysisResponse)
def get_case_analysis(case_id: str) -> CaseAnalysisResponse:
    analysis = service.get_case_analysis(case_id)
    if analysis is None:
        raise HTTPException(status_code=404, detail=f"Case {case_id} not found")
    return analysis


@app.post("/api/optimize", response_model=OptimizeJobResponse)
def start_optimize(payload: OptimizeRequest) -> OptimizeJobResponse:
    job = service.start_optimize_job(payload)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Case {payload.case_id} not found")
    return job


@app.get("/api/jobs/{job_id}", response_model=OptimizeJobResponse)
def get_job(job_id: str) -> OptimizeJobResponse:
    job = service.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job {job_id} not found")
    return job


@app.get("/api/creatives", response_model=list[CreativeAssetSummary])
def list_creatives(campaign_id: str | None = Query(default=None)) -> list[CreativeAssetSummary]:
    return service.list_creatives(campaign_id=campaign_id)


@app.get("/api/creatives/{ad_id}")
def get_creative(ad_id: str) -> dict:
    detail = service.get_creative_detail(ad_id)
    if detail is None:
        raise HTTPException(status_code=404, detail=f"Creative {ad_id} not found")
    return detail


@app.get("/api/media/{bucket}/{rel_path:path}")
def get_media(bucket: str, rel_path: str) -> FileResponse:
    if bucket == "dataset":
        root = (DATASET_DIR / "media").resolve()
    elif bucket == "frames":
        root = (CFG_CODE_DIR / ".cache" / "frames").resolve()
    else:
        raise HTTPException(status_code=404, detail="Unknown media bucket")

    target = (root / rel_path).resolve()
    if not target.is_relative_to(root) or not target.is_file():
        raise HTTPException(status_code=404, detail="Media file not found")
    return FileResponse(target)


@app.get("/api/reports/summary", response_model=ReportsSummaryResponse)
def reports_summary() -> ReportsSummaryResponse:
    return service.get_reports_summary()


@app.get("/api/reports/download/{kind}")
def download_report(kind: str) -> FileResponse:
    if kind == "output":
        target = REPO_ROOT / "output.csv"
        filename = "output.csv"
    elif kind == "sample":
        target = DATASET_DIR / "sample_output.csv"
        filename = "sample_output.csv"
    else:
        raise HTTPException(status_code=404, detail="Unknown report type")

    if not target.exists():
        raise HTTPException(status_code=404, detail=f"Report {filename} not generated yet")
    return FileResponse(target, media_type="text/csv; charset=utf-8", filename=filename)


@app.get("/api/reports/download/job/{job_id}")
def download_job_csv(job_id: str) -> FileResponse:
    target = service.get_job_csv_path(job_id)
    if target is None:
        raise HTTPException(status_code=404, detail=f"Job CSV for {job_id} not found")
    return FileResponse(target, media_type="text/csv; charset=utf-8", filename=f"{job_id}.csv")

