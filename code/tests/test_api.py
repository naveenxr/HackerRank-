"""Integration tests for Dashboard Phase 1 FastAPI backend."""

from __future__ import annotations

import csv
import io
import sys
import time
from pathlib import Path

from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from api.app import app
from campaigniq.config import Settings
from engine.output_serializer import OUTPUT_COLUMNS

client = TestClient(app)


def test_health_endpoint_no_secrets_leaked() -> None:
    resp = client.get("/api/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["scored_requests_count"] == 500
    assert data["output_csv_ready"] is True
    assert data["output_csv_rows"] == 500
    secret = Settings().gemini_api_key
    if secret:
        assert secret not in resp.text


def test_overview_real_data_and_unsupported_revenue_roas() -> None:
    resp = client.get("/api/overview")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total_campaigns"] == 30
    assert data["total_scored_requests"] == 500
    assert data["total_allocated_budget_usd"] == 63619.0
    assert data["total_unallocated_budget_usd"] == 6517.0
    assert data["total_confirmed_outcomes"] > 0
    unsupported = {x["metric"]: x["status"] for x in data["unsupported_metrics"]}
    assert unsupported == {
        "revenue": "unavailable_in_dataset",
        "roas": "unavailable_in_dataset",
    }
    assert len(data["by_campaign"]) == 30
    assert len(data["by_objective"]) == 3


def test_campaigns_and_case_analysis_endpoints() -> None:
    camps = client.get("/api/campaigns")
    assert camps.status_code == 200
    camp_list = camps.json()
    assert len(camp_list) == 30

    c03 = client.get("/api/campaigns/campaign_03")
    assert c03.status_code == 200
    assert c03.json()["campaign"]["campaign_id"] == "campaign_03"
    assert len(c03.json()["ads"]) >= 1
    assert len(c03.json()["requests"]) >= 1

    assert client.get("/api/campaigns/nonexistent_999").status_code == 404

    reqs = client.get("/api/requests?limit=10")
    assert reqs.status_code == 200
    first_case_id = reqs.json()[0]["case_id"]

    analysis = client.get(f"/api/requests/{first_case_id}/analysis")
    assert analysis.status_code == 200
    adata = analysis.json()
    assert adata["request"]["case_id"] == first_case_id
    assert "ad_scope_analytics" in adata["analytics"]
    assert len(adata["evidence_provenance"]) >= 1
    assert client.get("/api/requests/nonexistent_case/analysis").status_code == 404


def test_creatives_and_media_security() -> None:
    cre = client.get("/api/creatives?campaign_id=campaign_03")
    assert cre.status_code == 200
    items = cre.json()
    assert len(items) >= 1

    ad_with_media = next(a for a in items if a["media_urls"])
    media_resp = client.get(ad_with_media["media_urls"][0])
    assert media_resp.status_code == 200
    assert len(media_resp.content) > 0

    detail = client.get(f"/api/creatives/{ad_with_media['ad_id']}")
    assert detail.status_code == 200
    assert detail.json()["creative"]["ad_id"] == ad_with_media["ad_id"]

    # Path traversal protection
    assert client.get("/api/media/dataset/../../code/.env").status_code == 404


def test_optimize_job_runs_pipeline_and_exports_valid_csv() -> None:
    resp = client.post(
        "/api/optimize",
        json={"case_id": "case_59", "use_llm": False, "inspect_media": False},
    )
    assert resp.status_code == 200
    job_id = resp.json()["job_id"]

    final_job = None
    for _ in range(40):
        poll = client.get(f"/api/jobs/{job_id}")
        assert poll.status_code == 200
        final_job = poll.json()
        if final_job["status"] in ("completed", "failed"):
            break
        time.sleep(0.1)

    assert final_job is not None
    assert final_job["status"] == "completed", final_job.get("error")
    assert final_job["result"]["case_id"] == "case_59"
    assert final_job["result"]["validation_valid"] is True

    csv_dl = client.get(final_job["csv_download_url"])
    assert csv_dl.status_code == 200
    reader = csv.DictReader(io.StringIO(csv_dl.text))
    assert tuple(reader.fieldnames or ()) == OUTPUT_COLUMNS
    rows = list(reader)
    assert len(rows) == 1
    assert rows[0]["case_id"] == "case_59"

    # Error handling for invalid case / missing job
    assert (
        client.post(
            "/api/optimize",
            json={"case_id": "nonexistent_case", "use_llm": False, "inspect_media": False},
        ).status_code
        == 404
    )
    assert client.get("/api/jobs/nonexistent_job").status_code == 404
    assert client.get("/api/reports/download/job/nonexistent_job").status_code == 404


def test_reports_summary_and_output_csv_download() -> None:
    summary = client.get("/api/reports/summary")
    assert summary.status_code == 200
    sdata = summary.json()
    assert sdata["output_csv_exists"] is True
    assert sdata["output_csv_rows"] == 500
    assert len(sdata["verdict_preview"]) == 500
    assert len(sdata["usage_summary"]["models"]) == 2

    dl = client.get("/api/reports/download/output")
    assert dl.status_code == 200
    assert "\r\n" not in dl.text
    reader = csv.DictReader(io.StringIO(dl.text))
    assert tuple(reader.fieldnames or ()) == OUTPUT_COLUMNS
    rows = list(reader)
    assert len(rows) == 500

    sample_dl = client.get("/api/reports/download/sample")
    assert sample_dl.status_code == 200
    sample_reader = csv.DictReader(io.StringIO(sample_dl.text))
    assert tuple(sample_reader.fieldnames or ()) == OUTPUT_COLUMNS
    assert len(list(sample_reader)) == 37

    assert client.get("/api/reports/download/unknown_report").status_code == 404

