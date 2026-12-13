"""Phase 4/7 Multimodal Creative Inspector with media-hashed disk & memory caching."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import threading
from pathlib import Path

from PIL import Image
from pydantic import BaseModel, Field, ValidationError

from agents.llm_client import LLMClient
from agents.models import (
    CreativeInspectionReport,
    CreativeRecommendationDraft,
    ExtractedFrameInfo,
    ImageInspectionResult,
    VideoInspectionResult,
)
from campaigniq.config import CODE_DIR
from campaigniq.models import AdCreative, CaseEvidenceBundle
from engine.models import CaseAnalyticsReport

CACHE_SCHEMA_VERSION = "v1"


class _LLMImageObservations(BaseModel):
    visual_elements: list[str] = Field(default_factory=list)
    readable_text: list[str] = Field(default_factory=list)
    cta_detected: str | None = None
    visual_hierarchy: str = ""
    potential_improvements: list[str] = Field(default_factory=list)


class _LLMVideoObservations(BaseModel):
    opening_observation: str = ""
    middle_observation: str = ""
    cta_segment_observation: str = ""
    recommended_edits: list[str] = Field(default_factory=list)


class _CachedImagePayload(BaseModel):
    content_hash: str
    results: list[ImageInspectionResult]


class _CachedVideoPayload(BaseModel):
    content_hash: str
    result: VideoInspectionResult


def compute_ad_content_hash(ad: AdCreative) -> str:
    """Compute stable SHA-256 fingerprint of ad copy, CTA, and media file bytes."""
    h = hashlib.sha256()
    h.update((ad.ad_id or "").encode("utf-8"))
    h.update(b"|")
    h.update((ad.ad_copy or "").encode("utf-8"))
    h.update(b"|")
    h.update((ad.cta or "").encode("utf-8"))
    for p in ad.media_paths:
        h.update(b"|")
        h.update(p.name.encode("utf-8"))
        if p.exists():
            with p.open("rb") as f:
                while chunk := f.read(65536):
                    h.update(chunk)
    return h.hexdigest()[:16]


def get_ffmpeg_executable() -> str | None:
    """Locate ffmpeg from system PATH or imageio-ffmpeg."""
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001
        return None


def probe_video_duration_sec(video_path: Path, ffmpeg_exe: str) -> float | None:
    """Read video duration in seconds via ffmpeg stderr output."""
    proc = subprocess.run(
        [ffmpeg_exe, "-i", str(video_path)],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", proc.stderr or "")
    if not match:
        return None
    hours, mins, secs = int(match.group(1)), int(match.group(2)), float(match.group(3))
    return round(hours * 3600 + mins * 60 + secs, 2)


def extract_video_frame(
    video_path: Path,
    timestamp_sec: float,
    output_path: Path,
    ffmpeg_exe: str,
) -> Path | None:
    """Extract a single frame at timestamp_sec to output_path using ffmpeg."""
    if output_path.exists() and output_path.stat().st_size > 0:
        return output_path
    output_path.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [
            ffmpeg_exe,
            "-y",
            "-ss",
            f"{max(0.0, timestamp_sec):.2f}",
            "-i",
            str(video_path),
            "-frames:v",
            "1",
            "-q:v",
            "2",
            str(output_path),
        ],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    if proc.returncode == 0 and output_path.exists() and output_path.stat().st_size > 0:
        return output_path
    return None


class CreativeAgent:
    """Inspects ad images, video frames + segment metrics, and copy with SHA-256 media caching."""

    def __init__(
        self,
        llm: LLMClient | None = None,
        frame_cache_dir: Path | None = None,
        creative_cache_dir: Path | None = None,
        ffmpeg_exe: str | None = None,
        enable_cache: bool = True,
    ) -> None:
        self.llm = llm
        self.frame_cache_dir = frame_cache_dir or (CODE_DIR / ".cache" / "frames")
        self.creative_cache_dir = creative_cache_dir or (CODE_DIR / ".cache" / "creative_cache")
        self.ffmpeg_exe = ffmpeg_exe if ffmpeg_exe is not None else get_ffmpeg_executable()
        self.enable_cache = enable_cache
        self._mem_img_cache: dict[str, list[ImageInspectionResult]] = {}
        self._mem_vid_cache: dict[str, VideoInspectionResult] = {}
        self.cache_hits = 0
        self.cache_misses = 0
        self._lock = threading.Lock()

    def _cache_file(self, kind: str, ad_id: str, content_hash: str) -> Path:
        return self.creative_cache_dir / f"{kind}_{ad_id}_{content_hash}_{CACHE_SCHEMA_VERSION}.json"

    def _load_image_cache(self, ad_id: str, content_hash: str) -> list[ImageInspectionResult] | None:
        if not self.enable_cache:
            return None
        with self._lock:
            key = f"{ad_id}:{content_hash}"
            if key in self._mem_img_cache:
                self.cache_hits += 1
                return self._mem_img_cache[key]
            path = self._cache_file("img", ad_id, content_hash)
            if not path.exists():
                return None
            try:
                payload = _CachedImagePayload.model_validate_json(path.read_text(encoding="utf-8"))
                if payload.content_hash != content_hash:
                    return None
                if self.llm is not None and not all(r.inspected_with_llm for r in payload.results):
                    return None
                self._mem_img_cache[key] = payload.results
                self.cache_hits += 1
                return payload.results
            except (OSError, json.JSONDecodeError, ValidationError):
                path.unlink(missing_ok=True)
                return None

    def _save_image_cache(self, ad_id: str, content_hash: str, results: list[ImageInspectionResult]) -> None:
        if not self.enable_cache or not results:
            return
        if self.llm is not None and not all(r.inspected_with_llm for r in results):
            return
        with self._lock:
            key = f"{ad_id}:{content_hash}"
            self._mem_img_cache[key] = results
            self.creative_cache_dir.mkdir(parents=True, exist_ok=True)
            path = self._cache_file("img", ad_id, content_hash)
            payload = _CachedImagePayload(content_hash=content_hash, results=results)
            path.write_text(payload.model_dump_json(), encoding="utf-8")

    def _load_video_cache(self, ad_id: str, content_hash: str) -> VideoInspectionResult | None:
        if not self.enable_cache:
            return None
        with self._lock:
            key = f"{ad_id}:{content_hash}"
            if key in self._mem_vid_cache:
                self.cache_hits += 1
                return self._mem_vid_cache[key]
            path = self._cache_file("vid", ad_id, content_hash)
            if not path.exists():
                return None
            try:
                payload = _CachedVideoPayload.model_validate_json(path.read_text(encoding="utf-8"))
                if payload.content_hash != content_hash:
                    return None
                if not all(Path(ef.frame_path).exists() for ef in payload.result.extracted_frames):
                    return None
                if self.llm is not None and not payload.result.inspected_with_llm:
                    return None
                self._mem_vid_cache[key] = payload.result
                self.cache_hits += 1
                return payload.result
            except (OSError, json.JSONDecodeError, ValidationError):
                path.unlink(missing_ok=True)
                return None

    def _save_video_cache(self, ad_id: str, content_hash: str, result: VideoInspectionResult) -> None:
        if not self.enable_cache:
            return
        if self.llm is not None and not result.inspected_with_llm:
            return
        with self._lock:
            key = f"{ad_id}:{content_hash}"
            self._mem_vid_cache[key] = result
            self.creative_cache_dir.mkdir(parents=True, exist_ok=True)
            path = self._cache_file("vid", ad_id, content_hash)
            payload = _CachedVideoPayload(content_hash=content_hash, result=result)
            path.write_text(payload.model_dump_json(), encoding="utf-8")

    def inspect_image_ad(
        self,
        ad: AdCreative,
        case_id: str,
        question: str,
    ) -> list[ImageInspectionResult]:
        """Inspect all image files for a single-image or carousel ad (with SHA-256 caching)."""
        content_hash = compute_ad_content_hash(ad)
        cached = self._load_image_cache(ad.ad_id, content_hash)
        if cached is not None:
            return cached
        self.cache_misses += 1

        results: list[ImageInspectionResult] = []
        opened_images: list[Image.Image] = []
        try:
            llm_obs: _LLMImageObservations | None = None
            for idx, img_path in enumerate(ad.media_paths):
                if not img_path.exists():
                    continue
                with Image.open(img_path) as im:
                    width, height = im.size
                    fmt = im.format or img_path.suffix.lstrip(".").upper()
                    rgb = im.convert("RGB")
                opened_images.append(rgb)

                if self.llm is not None and idx == 0:
                    batch_imgs = [rgb]
                    for extra_p in ad.media_paths[1:4]:
                        if extra_p.exists():
                            with Image.open(extra_p) as ex:
                                batch_imgs.append(ex.convert("RGB"))
                    # Prompt is strictly ad-intrinsic (never case-specific) so cache stays valid across cases.
                    prompt = (
                        f"Inspect this advertisement image(s) for {ad.brand} ({ad.ad_id}).\n"
                        f"Ad copy: {ad.ad_copy or '(none)'}\n"
                        f"CTA: {ad.cta or '(none)'}\n"
                        "Report ONLY objects, products, people, readable on-image text, visual hierarchy, "
                        "and objective creative observations you directly see. Do not invent unseen items."
                    )
                    llm_obs = self.llm.generate_structured(
                        prompt=prompt,
                        response_schema=_LLMImageObservations,
                        images=batch_imgs,
                        agent_name="creative_image_agent",
                        case_id=case_id,
                    )

                results.append(
                    ImageInspectionResult(
                        ad_id=ad.ad_id,
                        media_path=str(img_path),
                        width=width,
                        height=height,
                        image_format=fmt,
                        visual_elements=llm_obs.visual_elements if llm_obs else [],
                        readable_text=llm_obs.readable_text if llm_obs else [],
                        cta_detected=(llm_obs.cta_detected if llm_obs else None) or ad.cta,
                        visual_hierarchy=llm_obs.visual_hierarchy if llm_obs else "",
                        potential_improvements=llm_obs.potential_improvements if llm_obs else [],
                        inspected_with_llm=llm_obs is not None,
                        inspection_note=(
                            "Inspected image pixels via Pillow and Gemini multimodal model."
                            if llm_obs
                            else "Verified image dimensions/format via Pillow; LLM visual inspection skipped/unavailable."
                        ),
                        evidence_ids=[ad.ad_id],
                    )
                )
        finally:
            for im in opened_images:
                im.close()

        self._save_image_cache(ad.ad_id, content_hash, results)
        return results

    def inspect_video_ad(
        self,
        ad: AdCreative,
        bundle: CaseEvidenceBundle,
        analytics: CaseAnalyticsReport,
    ) -> VideoInspectionResult | None:
        """Extract key frames via FFmpeg and analyze alongside video_segment_metrics (cached by ad media hash)."""
        if not ad.media_paths:
            return None
        video_path = ad.media_paths[0]
        if not video_path.exists():
            return None

        ad_segments = [
            s for s in analytics.historical_summary.video_segment_insights if s.ad_id == ad.ad_id
        ]
        seg_key = ",".join(s.segment_report_id for s in ad_segments)
        content_hash = hashlib.sha256(
            f"{compute_ad_content_hash(ad)}|{seg_key}".encode("utf-8")
        ).hexdigest()[:16]

        cached = self._load_video_cache(ad.ad_id, content_hash)
        if cached is not None:
            return cached
        self.cache_misses += 1

        duration = probe_video_duration_sec(video_path, self.ffmpeg_exe) if self.ffmpeg_exe else None
        targets: list[tuple[float, str, str | None]] = [(0.5, "00:00.5", None)]
        if duration and duration > 2.0:
            mid = round(duration / 2.0, 2)
            targets.append((mid, f"{int(mid // 60):02d}:{mid % 60:04.1f}", None))
        for seg in ad_segments[:4]:
            mid_sec = round(((seg.segment_start_ms + seg.segment_end_ms) / 2.0) / 1000.0, 2)
            targets.append((mid_sec, seg.timestamp_range, seg.segment_report_id))

        extracted: list[ExtractedFrameInfo] = []
        seen_ts: set[float] = set()
        if self.ffmpeg_exe:
            for idx, (ts, label, seg_id) in enumerate(targets):
                if ts in seen_ts:
                    continue
                seen_ts.add(ts)
                out_file = self.frame_cache_dir / ad.ad_id / f"frame_{idx}_{int(ts * 1000)}ms.png"
                saved = extract_video_frame(video_path, ts, out_file, self.ffmpeg_exe)
                if saved is not None:
                    extracted.append(
                        ExtractedFrameInfo(
                            timestamp_sec=ts,
                            timestamp_label=label,
                            segment_report_id=seg_id,
                            frame_path=str(saved),
                        )
                    )

        seg_summary = "; ".join(
            f"{s.segment_report_id} ({s.timestamp_range}): {s.playbacks_at_start}->{s.playbacks_at_end} "
            f"({s.retention_pct}% retention), {s.cta_clicks} CTA clicks ({s.cta_per_100_starts}/100 starts)"
            for s in ad_segments
        )

        llm_obs: _LLMVideoObservations | None = None
        if self.llm is not None and extracted:
            pil_frames: list[Image.Image] = []
            try:
                for ef in extracted[:4]:
                    with Image.open(ef.frame_path) as im:
                        pil_frames.append(im.convert("RGB"))
                frame_labels = ", ".join(
                    f"{ef.timestamp_label} ({ef.segment_report_id or 'sample'})" for ef in extracted[:4]
                )
                prompt = (
                    f"Inspect these extracted video frames for {ad.brand} ({ad.ad_id}).\n"
                    f"Frame timestamps: {frame_labels}\n"
                    f"Ad copy: {ad.ad_copy or '(none)'} | CTA: {ad.cta or '(none)'}\n"
                    f"Video segment engagement: {seg_summary or 'None recorded'}\n"
                    "Describe ONLY what is visible in the extracted frames and supported by segment engagement."
                )
                llm_obs = self.llm.generate_structured(
                    prompt=prompt,
                    response_schema=_LLMVideoObservations,
                    images=pil_frames,
                    agent_name="creative_video_agent",
                    case_id=bundle.request.case_id,
                )
            finally:
                for im in pil_frames:
                    im.close()

        ev_ids = [ad.ad_id] + [s.segment_report_id for s in ad_segments]
        result = VideoInspectionResult(
            ad_id=ad.ad_id,
            media_path=str(video_path),
            duration_sec=duration,
            extracted_frames=extracted,
            opening_observation=llm_obs.opening_observation if llm_obs else "",
            middle_observation=llm_obs.middle_observation if llm_obs else "",
            cta_segment_observation=llm_obs.cta_segment_observation if llm_obs else "",
            segment_engagement_comparison=seg_summary,
            recommended_edits=llm_obs.recommended_edits if llm_obs else [],
            inspected_with_llm=llm_obs is not None,
            inspection_note=(
                f"Extracted {len(extracted)} frame(s) via FFmpeg and analyzed with Gemini."
                if llm_obs
                else f"Extracted {len(extracted)} frame(s) via FFmpeg; LLM visual inspection skipped/unavailable."
            ),
            evidence_ids=ev_ids,
        )
        self._save_video_cache(ad.ad_id, content_hash, result)
        return result

    def run(
        self,
        bundle: CaseEvidenceBundle,
        analytics: CaseAnalyticsReport,
        inspect_media: bool = True,
    ) -> CreativeInspectionReport:
        """Inspect creatives tied to the case's deliveries and peer benchmarks."""
        hits_before = self.cache_hits
        misses_before = self.cache_misses

        relevant_ad_ids = {d.ad_id for d in bundle.deliveries} | {d.ad_id for d in bundle.peer_deliveries}
        if not relevant_ad_ids:
            relevant_ad_ids = {a.ad_id for a in bundle.campaign_ads}

        all_ads = [a for a in bundle.campaign_ads + bundle.peer_ads if a.ad_id in relevant_ad_ids]
        img_results: list[ImageInspectionResult] = []
        vid_results: list[VideoInspectionResult] = []
        missing_or_empty: list[str] = []
        text_notes: list[str] = []
        recs: list[CreativeRecommendationDraft] = []
        ev_ids: list[str] = []

        for ad in all_ads:
            ev_ids.append(ad.ad_id)
            text_notes.append(
                f"{ad.ad_id} ({ad.ad_source}, {ad.brand}, {ad.media_type}): CTA={ad.cta or 'None'} | Copy={ad.ad_copy or '(empty)'}"
            )
            if not ad.media_paths or any(not p.exists() for p in ad.media_paths):
                missing_or_empty.append(ad.ad_id)
                continue
            if not inspect_media:
                continue
            if ad.media_type in ("image", "carousel"):
                res_list = self.inspect_image_ad(ad, bundle.request.case_id, bundle.request.question)
                img_results.extend(res_list)
            elif ad.media_type == "video":
                vres = self.inspect_video_ad(ad, bundle, analytics)
                if vres is not None:
                    vid_results.append(vres)
                    ev_ids.extend(vres.evidence_ids)

        by_ad_segs: dict[str, list] = {}
        for seg in analytics.historical_summary.video_segment_insights:
            by_ad_segs.setdefault(seg.ad_id, []).append(seg)
        for ad_id, segs in by_ad_segs.items():
            if len(segs) >= 2:
                segs_sorted = sorted(segs, key=lambda s: s.segment_start_ms)
                opening = segs_sorted[0]
                best_later = max(
                    segs_sorted[1:],
                    key=lambda s: s.cta_per_100_starts or 0.0,
                )
                if (best_later.cta_per_100_starts or 0.0) > (opening.cta_per_100_starts or 0.0):
                    recs.append(
                        CreativeRecommendationDraft(
                            ad_variant_id=ad_id,
                            element="video opening",
                            reference=best_later.timestamp_range,
                            proposed_change=(
                                f"Test opening with the {best_later.timestamp_range} segment "
                                f"({best_later.cta_clicks} CTA clicks / {best_later.playbacks_at_start} starts, "
                                f"{best_later.cta_per_100_starts} per 100 starts vs {opening.cta_per_100_starts} at opening)."
                            ),
                            reason="Later segment generated higher CTA click rate per 100 starts; requires a controlled opening A/B test to verify outcome impact.",
                            source_id=best_later.segment_report_id,
                        )
                    )
                    ev_ids.append(best_later.segment_report_id)

        return CreativeInspectionReport(
            case_id=bundle.request.case_id,
            image_inspections=img_results,
            video_inspections=vid_results,
            missing_or_empty_media_ads=sorted(set(missing_or_empty)),
            text_comparisons=text_notes,
            creative_recommendations=recs,
            cache_hits=self.cache_hits - hits_before,
            cache_misses=self.cache_misses - misses_before,
            evidence_ids=sorted(set(ev_ids)),
        )
