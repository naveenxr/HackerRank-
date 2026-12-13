"""Read-only SQLite, CSV, brief, and media retrieval engine with strict as_of cutoffs."""

from __future__ import annotations

import csv
import re
import sqlite3
from datetime import date
from pathlib import Path
from typing import Iterable, TypeVar

from campaigniq.config import Settings, get_settings
from campaigniq.models import (
    ABTestArmRow,
    AdCreative,
    AdLimit,
    CampaignBrief,
    CaseEvidenceBundle,
    CaseScope,
    DeliveryRecord,
    MarketingRequest,
    OutcomeReport,
    SecondaryReport,
    VideoSegmentMetric,
)

T = TypeVar("T")


def _parse_optional_float(val: str | None) -> float | None:
    if val is None or val == "":
        return None
    return float(val)


def _numeric_id_suffix(identifier: str) -> int:
    """Extract trailing integer from IDs like 'outcome-report_100' for stable tie-breaking."""
    match = re.search(r"(\d+)$", identifier)
    return int(match.group(1)) if match else 0


def _classify_media(paths: list[Path]) -> str:
    if not paths:
        return "none"
    if len(paths) > 1:
        return "carousel"
    suffix = paths[0].suffix.lower()
    if suffix in {".mp4", ".mov", ".webm", ".mkv"}:
        return "video"
    return "image"


def _parse_brief_file(path: Path) -> CampaignBrief:
    raw = path.read_text(encoding="utf-8")
    title_match = re.search(r"^#\s+(.+)$", raw, re.MULTILINE)
    cid_match = re.search(r"\*\*Campaign ID\*\*\s*`([^`]+)`", raw)
    if not cid_match:
        raise ValueError(f"Missing Campaign ID in brief: {path}")

    def _extract_bullet(label: str) -> str:
        m = re.search(
            rf"-\s+\*\*{re.escape(label)}\*\*\s*(.+?)(?=\n-\s+\*\*|\n##|\Z)",
            raw,
            re.DOTALL,
        )
        return " ".join(m.group(1).strip().split()) if m else ""

    summary_match = re.search(
        r"##\s+What the campaign is about\s+(.+?)(?=\n##|\Z)", raw, re.DOTALL
    )
    total_budget_str = _extract_bullet("Total budget")
    testing_str = _extract_bullet("Testing allowance")
    budget_num = re.search(r"USD\s+([\d,.]+)", total_budget_str)
    test_num = re.search(r"USD\s+([\d,.]+)", testing_str)

    return CampaignBrief(
        campaign_id=cid_match.group(1).strip(),
        title=title_match.group(1).strip() if title_match else path.stem,
        file_path=path,
        summary=" ".join(summary_match.group(1).strip().split()) if summary_match else "",
        primary_metric_desc=_extract_bullet("Primary metric"),
        qualifying_outcome_desc=_extract_bullet("Qualifying outcome"),
        total_budget_usd=float(budget_num.group(1).replace(",", "")) if budget_num else None,
        testing_allowance_usd=float(test_num.group(1).replace(",", "")) if test_num else None,
        decision_deadline_desc=_extract_bullet("Decision deadline"),
        raw_text=raw,
    )


class RetrievalEngine:
    """Read-only data access layer enforcing schema joins and as_of evidence cutoffs."""

    DB_FILES = (
        "case_scopes",
        "ads",
        "ad_limits",
        "delivery_report",
        "outcome_reports",
        "secondary_reports",
        "ab_tests",
        "video_segment_metrics",
    )

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.dataset_dir = self.settings.dataset_dir
        self._conns: dict[str, sqlite3.Connection] = {}
        self._briefs_cache: dict[str, CampaignBrief] | None = None

    def _conn(self, db_name: str) -> sqlite3.Connection:
        if db_name not in self._conns:
            db_path = self.dataset_dir / f"{db_name}.sqlite"
            uri = f"{db_path.resolve().as_uri()}?mode=ro"
            conn = sqlite3.connect(uri, uri=True, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            self._conns[db_name] = conn
        return self._conns[db_name]

    def close(self) -> None:
        for conn in self._conns.values():
            conn.close()
        self._conns.clear()

    def __enter__(self) -> "RetrievalEngine":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def load_requests(self, filename: str = "marketing_requests.csv") -> list[MarketingRequest]:
        """Load marketing requests from dataset/<filename>."""
        path = self.dataset_dir / filename
        with path.open("r", encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        return [
            MarketingRequest(
                case_id=r["case_id"],
                campaign_id=r["campaign_id"],
                question=r["question"],
                as_of=date.fromisoformat(r["as_of"]),
                decision_deadline=date.fromisoformat(r["decision_deadline"]),
                budget_usd=float(r["budget_usd"]),
                objective=r["objective"],
                success_event=r["success_event"],
                outcome_value_usd=_parse_optional_float(r.get("outcome_value_usd")),
                incentive_cost_usd=_parse_optional_float(r.get("incentive_cost_usd")),
                secondary_metric=r["secondary_metric"],
                secondary_operator=r["secondary_operator"],
                secondary_limit_pct=float(r["secondary_limit_pct"]),
            )
            for r in rows
        ]

    def load_briefs(self) -> dict[str, CampaignBrief]:
        """Load and index all campaign briefs by campaign_id."""
        if self._briefs_cache is None:
            briefs: dict[str, CampaignBrief] = {}
            for path in sorted((self.dataset_dir / "campaign_briefs").glob("*.md")):
                brief = _parse_brief_file(path)
                briefs[brief.campaign_id] = brief
            self._briefs_cache = briefs
        return self._briefs_cache

    def get_brief(self, campaign_id: str) -> CampaignBrief:
        briefs = self.load_briefs()
        if campaign_id not in briefs:
            raise KeyError(f"Campaign brief not found for {campaign_id}")
        return briefs[campaign_id]

    def _row_to_ad(self, row: sqlite3.Row) -> AdCreative:
        raw_media = row["media_path"] or ""
        parts = [p.strip() for p in raw_media.splitlines() if p.strip()]
        resolved = [self.dataset_dir / p for p in parts]
        return AdCreative(
            ad_id=row["ad_id"],
            campaign_id=row["campaign_id"],
            ad_copy=row["ad_copy"],
            cta=row["cta"],
            raw_media_path=raw_media,
            media_paths=resolved,
            media_type=_classify_media(resolved),
            ad_source=row["ad_source"],
            brand=row["brand"],
        )

    def get_ads_for_campaign(self, campaign_id: str) -> tuple[list[AdCreative], list[AdCreative]]:
        """Return (campaign_ads, peer_ads) for a campaign_id."""
        rows = self._conn("ads").execute(
            "SELECT * FROM ads WHERE campaign_id = ? ORDER BY ad_id", (campaign_id,)
        ).fetchall()
        ads = [self._row_to_ad(r) for r in rows]
        campaign_ads = [a for a in ads if a.ad_source == "campaign"]
        peer_ads = [a for a in ads if a.ad_source == "peer"]
        return campaign_ads, peer_ads

    def _query_in(
        self,
        db_name: str,
        sql_template: str,
        ids: Iterable[str],
        extra_params: tuple[object, ...] = (),
    ) -> list[sqlite3.Row]:
        id_list = list(ids)
        if not id_list:
            return []
        placeholders = ",".join("?" for _ in id_list)
        sql = sql_template.format(placeholders=placeholders)
        return self._conn(db_name).execute(sql, (*id_list, *extra_params)).fetchall()

    def retrieve_case(self, request: MarketingRequest) -> CaseEvidenceBundle:
        """Retrieve all cutoff-filtered records for a single MarketingRequest."""
        as_of_str = request.as_of.isoformat()
        brief = self.get_brief(request.campaign_id)
        campaign_ads, peer_ads = self.get_ads_for_campaign(request.campaign_id)

        scope_rows = self._conn("case_scopes").execute(
            "SELECT * FROM case_scopes WHERE case_id = ? ORDER BY scope_id",
            (request.case_id,),
        ).fetchall()
        scopes = [CaseScope(**dict(r)) for r in scope_rows]
        scope_ids = [s.scope_id for s in scopes]

        deliveries_rows = self._query_in(
            "delivery_report",
            "SELECT * FROM delivery_report WHERE scope_id IN ({placeholders}) "
            "AND delivery_date <= ? ORDER BY delivery_id",
            scope_ids,
            (as_of_str,),
        )
        deliveries = [DeliveryRecord(**dict(r)) for r in deliveries_rows]

        # Retrieve peer deliveries tied to peer ads of this campaign (on case_id IS NULL scopes).
        peer_ad_ids = [a.ad_id for a in peer_ads]
        peer_del_rows = self._query_in(
            "delivery_report",
            "SELECT * FROM delivery_report WHERE ad_id IN ({placeholders}) "
            "AND delivery_date <= ? ORDER BY delivery_id",
            peer_ad_ids,
            (as_of_str,),
        )
        peer_deliveries = [DeliveryRecord(**dict(r)) for r in peer_del_rows]
        peer_scope_ids = sorted({d.scope_id for d in peer_deliveries})
        peer_scope_rows = self._query_in(
            "case_scopes",
            "SELECT * FROM case_scopes WHERE scope_id IN ({placeholders}) "
            "AND case_id IS NULL ORDER BY scope_id",
            peer_scope_ids,
        )
        peer_scopes = [CaseScope(**dict(r)) for r in peer_scope_rows]
        valid_peer_scope_ids = {s.scope_id for s in peer_scopes}
        peer_deliveries = [d for d in peer_deliveries if d.scope_id in valid_peer_scope_ids]

        # Ad limits: effective_on <= as_of AND reported_on <= as_of
        limit_rows = self._query_in(
            "ad_limits",
            "SELECT * FROM ad_limits WHERE scope_id IN ({placeholders}) "
            "AND effective_on <= ? AND reported_on <= ? ORDER BY effective_on, reported_on, limit_id",
            scope_ids,
            (as_of_str, as_of_str),
        )
        ad_limits_history = [AdLimit(**dict(r)) for r in limit_rows]
        ad_limits_latest: dict[tuple[str, str], AdLimit] = {}
        for lim in sorted(
            ad_limits_history,
            key=lambda x: (x.effective_on, x.reported_on, _numeric_id_suffix(x.limit_id)),
        ):
            ad_limits_latest[(lim.scope_id, lim.ad_id)] = lim

        all_delivery_ids = [d.delivery_id for d in deliveries] + [
            d.delivery_id for d in peer_deliveries
        ]

        # Outcome reports: reported_on <= as_of
        outcome_rows = self._query_in(
            "outcome_reports",
            "SELECT * FROM outcome_reports WHERE delivery_id IN ({placeholders}) "
            "AND reported_on <= ? ORDER BY reported_on, report_id",
            all_delivery_ids,
            (as_of_str,),
        )
        outcome_reports_history = [OutcomeReport(**dict(r)) for r in outcome_rows]
        outcome_reports_latest: dict[tuple[str, str], OutcomeReport] = {}
        for rep in sorted(
            outcome_reports_history,
            key=lambda x: (x.reported_on, _numeric_id_suffix(x.report_id)),
        ):
            outcome_reports_latest[(rep.delivery_id, rep.event)] = rep

        # Secondary reports: reported_on <= as_of
        secondary_rows = self._query_in(
            "secondary_reports",
            "SELECT * FROM secondary_reports WHERE delivery_id IN ({placeholders}) "
            "AND reported_on <= ? ORDER BY reported_on, report_id",
            all_delivery_ids,
            (as_of_str,),
        )
        secondary_reports_history = [SecondaryReport(**dict(r)) for r in secondary_rows]
        secondary_reports_latest: dict[tuple[str, str], SecondaryReport] = {}
        for rep in sorted(
            secondary_reports_history,
            key=lambda x: (x.reported_on, _numeric_id_suffix(x.report_id)),
        ):
            secondary_reports_latest[(rep.delivery_id, rep.metric)] = rep

        # A/B test rows: reported_on <= as_of
        ab_rows = self._query_in(
            "ab_tests",
            "SELECT * FROM ab_tests WHERE delivery_id IN ({placeholders}) "
            "AND reported_on <= ? ORDER BY comparison_id, arm_id, delivery_id",
            all_delivery_ids,
            (as_of_str,),
        )
        ab_test_rows = [ABTestArmRow(**dict(r)) for r in ab_rows]

        # Video segment metrics: reported_on <= as_of
        vsm_rows = self._query_in(
            "video_segment_metrics",
            "SELECT * FROM video_segment_metrics WHERE delivery_id IN ({placeholders}) "
            "AND reported_on <= ? ORDER BY delivery_id, segment_start_ms",
            all_delivery_ids,
            (as_of_str,),
        )
        video_segments = [VideoSegmentMetric(**dict(r)) for r in vsm_rows]

        return CaseEvidenceBundle(
            request=request,
            brief=brief,
            campaign_ads=campaign_ads,
            peer_ads=peer_ads,
            scopes=scopes,
            peer_scopes=peer_scopes,
            ad_limits_latest=ad_limits_latest,
            ad_limits_history=ad_limits_history,
            deliveries=deliveries,
            peer_deliveries=peer_deliveries,
            outcome_reports_latest=outcome_reports_latest,
            outcome_reports_history=outcome_reports_history,
            secondary_reports_latest=secondary_reports_latest,
            secondary_reports_history=secondary_reports_history,
            ab_test_rows=ab_test_rows,
            video_segments=video_segments,
        )

