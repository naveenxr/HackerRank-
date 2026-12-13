"""Phase 4 Request Understanding Agent."""

from __future__ import annotations

import re
from datetime import date

from pydantic import BaseModel, Field

from agents.llm_client import LLMClient
from agents.models import RequestUnderstanding
from campaigniq.models import CaseEvidenceBundle


class _LLMRequestExtraction(BaseModel):
    """Structured semantic fields extracted by LLM from question + brief."""

    budget_instructions: str = ""
    test_budget_per_arm_usd: float | None = None
    test_one_time_fee_usd: float | None = None
    test_result_deadline: date | None = None
    asks_for_creative_edit: bool = False
    asks_for_new_creative: bool = False
    asks_for_ab_analysis: bool = False
    asks_for_proposed_test: bool = False
    ambiguities: list[str] = Field(default_factory=list)


def _deterministic_request_understanding(bundle: CaseEvidenceBundle) -> RequestUnderstanding:
    req = bundle.request
    brief = bundle.brief
    q_low = req.question.lower()

    # Extract test budget per arm when explicitly stated in question prose
    per_arm = None
    m_arm = re.search(
        r"\$(\d+(?:\.\d+)?)\s+(?:of\s+media\s+)?(?:for\s+each|per)\s+arm",
        req.question,
        flags=re.IGNORECASE,
    )
    if m_arm:
        per_arm = float(m_arm.group(1))

    fee = None
    m_fee = re.search(
        r"\$(\d+(?:\.\d+)?)\s+(?:one[- ]time|setup|production|creative)\s+fee",
        req.question,
        flags=re.IGNORECASE,
    )
    if m_fee:
        fee = float(m_fee.group(1))

    asks_edit = any(
        re.search(pat, q_low)
        for pat in (
            r"opening[- ]shot",
            r"opening edit",
            r"timestamp",
            r"write a testable sentence",
            r"draft a controlled test",
            r"verification-message test",
            r"read the actual peer creative",
            r"propose an? (?:approved )?[\w-]+ test",
            r"follow-up",
            r"new creative",
            r"creative brief",
            r"creative edit",
        )
    )
    asks_new = "new creative" in q_low or "brief they could use" in q_low
    asks_ab = bool(bundle.ab_test_rows) or "completed comparison" in q_low or "finished test" in q_low or "a/b" in q_low
    asks_test = any(
        re.search(pat, q_low)
        for pat in (
            r"\bpropose\b",
            r"\bdraft a controlled test\b",
            r"\bwrite a testable\b",
            r"\bfollow-up\b",
            r"\bfuture test\b",
            r"\bexperiment\b",
            r"\bopening[- ]shot test\b",
            r"\bisolate\b",
        )
    )

    ambiguities: list[str] = []
    if req.budget_usd <= 0 and not asks_test:
        ambiguities.append("Remaining budget is $0 with no explicit test request.")

    return RequestUnderstanding(
        case_id=req.case_id,
        objective=req.objective,
        primary_metric_name=req.objective,
        qualifying_outcome=brief.qualifying_outcome_desc or req.success_event,
        secondary_metric_name=req.secondary_metric,
        secondary_operator=req.secondary_operator,
        secondary_limit_pct=req.secondary_limit_pct,
        budget_usd=req.budget_usd,
        budget_instructions=f"Remaining budget ${req.budget_usd:g}; decision deadline {req.decision_deadline.isoformat()}.",
        as_of=req.as_of,
        decision_deadline=req.decision_deadline,
        test_budget_per_arm_usd=per_arm,
        test_one_time_fee_usd=fee,
        asks_for_creative_edit=asks_edit,
        asks_for_new_creative=asks_new,
        asks_for_ab_analysis=asks_ab,
        asks_for_proposed_test=asks_test,
        ambiguities=ambiguities,
        used_llm=False,
    )


class RequestAgent:
    """Interprets client marketing requests using deterministic rules + optional LLM enrichment."""

    def __init__(self, llm: LLMClient | None = None) -> None:
        self.llm = llm

    def run(self, bundle: CaseEvidenceBundle) -> RequestUnderstanding:
        base = _deterministic_request_understanding(bundle)
        if self.llm is None:
            return base

        req = bundle.request
        prompt = (
            "You are a marketing analyst parsing a client request. Do NOT invent any numbers or dates.\n"
            f"Case ID: {req.case_id}\n"
            f"As-of cutoff: {req.as_of.isoformat()}\n"
            f"Decision deadline: {req.decision_deadline.isoformat()}\n"
            f"Budget USD: {req.budget_usd}\n"
            f"Objective: {req.objective}, Success event: {req.success_event}\n"
            f"Secondary: {req.secondary_metric} {req.secondary_operator} {req.secondary_limit_pct}%\n"
            f"Brief summary: {bundle.brief.summary}\n"
            f"Question: {req.question}\n\n"
            "Extract budget_instructions, test_budget_per_arm_usd (only if explicitly stated), "
            "test_one_time_fee_usd (only if explicitly stated), test_result_deadline (YYYY-MM-DD only if explicitly stated), "
            "intent flags, and any ambiguities in the request."
        )
        extracted = self.llm.generate_structured(
            prompt=prompt,
            response_schema=_LLMRequestExtraction,
            agent_name="request_agent",
            case_id=req.case_id,
        )
        if extracted is None:
            return base

        # Deterministic base values for core numbers/dates are never overwritten by LLM.
        return base.model_copy(
            update={
                "budget_instructions": extracted.budget_instructions or base.budget_instructions,
                "test_budget_per_arm_usd": (
                    base.test_budget_per_arm_usd
                    if base.test_budget_per_arm_usd is not None
                    else extracted.test_budget_per_arm_usd
                ),
                "test_one_time_fee_usd": (
                    base.test_one_time_fee_usd
                    if base.test_one_time_fee_usd is not None
                    else extracted.test_one_time_fee_usd
                ),
                "test_result_deadline": extracted.test_result_deadline,
                "asks_for_creative_edit": base.asks_for_creative_edit or extracted.asks_for_creative_edit,
                "asks_for_new_creative": base.asks_for_new_creative or extracted.asks_for_new_creative,
                "asks_for_ab_analysis": base.asks_for_ab_analysis or extracted.asks_for_ab_analysis,
                "asks_for_proposed_test": base.asks_for_proposed_test or extracted.asks_for_proposed_test,
                "ambiguities": sorted(set(base.ambiguities + extracted.ambiguities)),
                "used_llm": True,
            }
        )

