"""Provider-independent LLM client with Gemini integration, RPM pacing, retryDelay backoff, and token accounting."""

from __future__ import annotations

import json
import random
import re
import threading
import time
from typing import Any, Protocol, Type, TypeVar

from PIL import Image
from pydantic import BaseModel, ValidationError

from agents.models import ModelAvailabilityStatus, TokenUsageRecord, UsageTracker
from campaigniq.config import Settings, get_settings

TModel = TypeVar("TModel", bound=BaseModel)

# Published reference pricing per 1M tokens (USD) for usage reporting; 0.0 if unknown.
MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gemini-3.5-flash-lite": (0.10, 0.40),
    "gemini-3.1-flash-lite": (0.10, 0.40),
    "gemini-3.5-flash": (0.15, 0.60),
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.5-pro": (1.25, 10.00),
    "gemini-2.0-flash": (0.10, 0.40),
    "gpt-4o-mini": (0.15, 0.60),
}


class DailyQuotaExhaustedError(RuntimeError):
    """Raised when the provider reports daily (RPD) quota exhaustion."""


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    """Estimate USD cost from published per-million token rates."""
    in_rate, out_rate = MODEL_PRICING_PER_1M.get(model, (0.0, 0.0))
    return round((input_tokens * in_rate + output_tokens * out_rate) / 1_000_000.0, 6)


def is_daily_quota_error(exc: Exception) -> bool:
    """Detect daily (per-day) quota exhaustion that cannot recover within seconds."""
    msg = f"{type(exc).__name__}: {exc}".lower()
    return "perday" in msg or "per_day" in msg or "daily" in msg


def parse_retry_delay_seconds(exc: Exception) -> float | None:
    """Extract server-suggested retryDelay seconds from HTTP 429 payloads."""
    msg = str(exc)
    m = re.search(r"retry in\s+(\d+(?:\.\d+)?)s", msg, flags=re.IGNORECASE)
    if m:
        return float(m.group(1))
    m2 = re.search(r"retryDelay['\"]?\s*[:=]\s*['\"]?(\d+(?:\.\d+)?)s", msg, flags=re.IGNORECASE)
    if m2:
        return float(m2.group(1))
    return None


def is_transient_api_error(exc: Exception) -> bool:
    """Return True for retryable rate-limit/server/timeout errors; False for permanent 4xx errors."""
    if is_daily_quota_error(exc):
        return False
    msg = f"{type(exc).__name__}: {exc}".lower()
    permanent_markers = ("400", "401", "403", "404", "invalid_argument", "permission_denied", "not_found", "unauthenticated")
    if any(m in msg for m in permanent_markers):
        return False
    transient_markers = ("429", "503", "500", "502", "504", "resourceexhausted", "unavailable", "timeout", "timed out", "connection")
    return any(m in msg for m in transient_markers)


class LLMClient(Protocol):
    """Protocol for structured text + image LLM clients."""

    provider: str
    model: str
    tracker: UsageTracker

    def verify_model_availability(self) -> ModelAvailabilityStatus: ...

    def generate_structured(
        self,
        prompt: str,
        response_schema: Type[TModel],
        images: list[Image.Image] | None = None,
        agent_name: str = "agent",
        case_id: str = "unknown",
    ) -> TModel | None: ...


class GeminiClient:
    """Google Gemini API client using google-genai with RPM pacing, retryDelay parsing, and structured JSON."""

    def __init__(
        self,
        settings: Settings | None = None,
        tracker: UsageTracker | None = None,
        max_retries: int = 4,
        timeout_ms: int = 60_000,
        base_backoff_sec: float = 1.0,
        rpm_limit: float = 14.0,
        sdk_client: Any | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.provider = "gemini"
        self.model = self.settings.gemini_model
        self.tracker = tracker if tracker is not None else UsageTracker()
        self.max_retries = max_retries
        self.timeout_ms = timeout_ms
        self.base_backoff_sec = base_backoff_sec
        # Disable RPM pacing automatically when injected with a mock sdk_client unless specified
        self.rpm_limit = 0.0 if sdk_client is not None else rpm_limit
        self._sdk_client = sdk_client
        self._lock = threading.Lock()
        self._pace_lock = threading.Lock()
        self._last_call_ts = 0.0

    def __repr__(self) -> str:
        has_key = bool(self.settings.gemini_api_key)
        return f"GeminiClient(model={self.model!r}, api_key_configured={has_key})"

    def _pace(self) -> None:
        if self.rpm_limit <= 0:
            return
        min_interval = 60.0 / self.rpm_limit
        with self._pace_lock:
            now = time.monotonic()
            wait = (self._last_call_ts + min_interval) - now
            if wait > 0:
                time.sleep(wait)
            self._last_call_ts = time.monotonic()

    def _record_usage(self, record: TokenUsageRecord) -> None:
        with self._lock:
            self.tracker.add(record)

    def _get_client(self) -> Any:
        if self._sdk_client is not None:
            return self._sdk_client
        api_key = self.settings.gemini_api_key
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is not configured in environment or code/.env.")
        from google import genai
        from google.genai import types

        self._sdk_client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(timeout=self.timeout_ms),
        )
        return self._sdk_client

    def verify_model_availability(self) -> ModelAvailabilityStatus:
        """Check API key presence and query Gemini model metadata for text/image support."""
        if not self.settings.gemini_api_key and self._sdk_client is None:
            return ModelAvailabilityStatus(
                available=False,
                provider=self.provider,
                model=self.model,
                error="GEMINI_API_KEY is not set in environment or code/.env.",
            )
        try:
            client = self._get_client()
            info = client.models.get(model=self.model)
            methods = list(getattr(info, "supported_actions", None) or getattr(info, "supported_generation_methods", None) or [])
            supports_text = (not methods) or any("generateContent" in str(m) for m in methods)
            supports_images = supports_text and ("gemini" in self.model.lower())
            return ModelAvailabilityStatus(
                available=supports_text,
                provider=self.provider,
                model=self.model,
                supports_text=supports_text,
                supports_images=supports_images,
                error=None if supports_text else f"Model {self.model} lacks generateContent support.",
            )
        except Exception as exc:  # noqa: BLE001
            return ModelAvailabilityStatus(
                available=False,
                provider=self.provider,
                model=self.model,
                error=f"{type(exc).__name__}: {exc}",
            )

    def generate_structured(
        self,
        prompt: str,
        response_schema: Type[TModel],
        images: list[Image.Image] | None = None,
        agent_name: str = "agent",
        case_id: str = "unknown",
    ) -> TModel | None:
        """Call Gemini with RPM pacing and jittered exponential backoff / server retryDelay."""
        if not self.settings.gemini_api_key and self._sdk_client is None:
            self._record_usage(
                TokenUsageRecord(
                    provider=self.provider,
                    model=self.model,
                    agent_name=agent_name,
                    case_id=case_id,
                    success=False,
                    error="GEMINI_API_KEY not configured",
                )
            )
            return None

        contents: list[Any] = [prompt]
        if images:
            contents.extend(images)

        for attempt in range(self.max_retries + 1):
            is_retry = attempt > 0
            in_tok = 0
            out_tok = 0
            tot_tok = 0
            self._pace()
            try:
                client = self._get_client()
                from google.genai import types

                config = types.GenerateContentConfig(
                    temperature=0.0,
                    response_mime_type="application/json",
                    response_schema=response_schema,
                )
                resp = client.models.generate_content(
                    model=self.model,
                    contents=contents,
                    config=config,
                )
                usage = getattr(resp, "usage_metadata", None)
                if usage is not None:
                    in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
                    out_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
                    tot_tok = int(getattr(usage, "total_token_count", in_tok + out_tok) or (in_tok + out_tok))

                parsed = getattr(resp, "parsed", None)
                if isinstance(parsed, response_schema):
                    result = parsed
                else:
                    raw_text = getattr(resp, "text", "") or ""
                    data = json.loads(raw_text)
                    result = response_schema.model_validate(data)

                self._record_usage(
                    TokenUsageRecord(
                        provider=self.provider,
                        model=self.model,
                        agent_name=agent_name,
                        case_id=case_id,
                        input_tokens=in_tok,
                        output_tokens=out_tok,
                        total_tokens=tot_tok,
                        estimated_cost_usd=estimate_cost_usd(self.model, in_tok, out_tok),
                        success=True,
                        is_retry=is_retry,
                    )
                )
                return result
            except (json.JSONDecodeError, ValidationError) as exc:
                err_msg = f"Invalid structured JSON: {type(exc).__name__}: {exc}"
                self._record_usage(
                    TokenUsageRecord(
                        provider=self.provider,
                        model=self.model,
                        agent_name=agent_name,
                        case_id=case_id,
                        input_tokens=in_tok,
                        output_tokens=out_tok,
                        total_tokens=tot_tok,
                        estimated_cost_usd=estimate_cost_usd(self.model, in_tok, out_tok),
                        success=False,
                        is_retry=is_retry,
                        error=err_msg,
                    )
                )
                delay = min(10.0, self.base_backoff_sec * (2**attempt)) + random.uniform(0.0, 0.4)
            except Exception as exc:  # noqa: BLE001
                err_msg = f"API error: {type(exc).__name__}: {exc}"
                self._record_usage(
                    TokenUsageRecord(
                        provider=self.provider,
                        model=self.model,
                        agent_name=agent_name,
                        case_id=case_id,
                        input_tokens=in_tok,
                        output_tokens=out_tok,
                        total_tokens=tot_tok,
                        estimated_cost_usd=estimate_cost_usd(self.model, in_tok, out_tok),
                        success=False,
                        is_retry=is_retry,
                        error=err_msg,
                    )
                )
                if is_daily_quota_error(exc):
                    raise DailyQuotaExhaustedError(err_msg) from exc
                if not is_transient_api_error(exc):
                    return None
                server_delay = parse_retry_delay_seconds(exc)
                if server_delay is not None:
                    delay = server_delay + random.uniform(0.5, 1.5)
                else:
                    delay = min(30.0, self.base_backoff_sec * (2**attempt)) + random.uniform(0.2, 0.8)

            if attempt < self.max_retries:
                time.sleep(delay)

        return None
