"""Typed records and validation for the complaint triage pipeline."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from llm_triage.taxonomy import CATEGORIES

Category = Literal[
    "unauthorized_transaction",
    "scam_or_fraud",
    "account_access_or_closure",
    "funds_availability",
    "fees_or_charges",
    "funding_or_payment_setup",
    "marketing_or_disclosure",
]
Urgency = Literal["low", "medium", "high"]


class ComplaintRecord(BaseModel):
    """Input complaint normalized from the CFPB export."""

    model_config = ConfigDict(str_strip_whitespace=True)

    complaint_id: str
    date_received: str
    product: str
    sub_product: str
    issue: str
    company: str
    state: str | None = None
    tags: str | None = None
    narrative: str

    @field_validator("narrative")
    @classmethod
    def narrative_must_exist(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("narrative is required")
        return value.strip()


class TriageRecord(BaseModel):
    """Structured output expected from the LLM."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    category: Category
    urgency: Urgency
    summary: str = Field(min_length=20, max_length=700)
    requires_human: bool
    confidence_note: str = Field(min_length=10, max_length=700)

    @field_validator("summary")
    @classmethod
    def summary_should_be_short(cls, value: str) -> str:
        if "\n" in value:
            raise ValueError("summary should be a compact 1-2 sentence paragraph")
        return value


class TriageResult(BaseModel):
    """Triage output plus operational metadata.

    Note where this differs from `TriageRecord` above. `TriageRecord` is the
    contract with the model: `category` is a strict Literal, so the model has no
    way to invent a routing destination. `TriageResult` is what we *store*, and
    here `category` is nullable, because "we do not have a category for this
    complaint" is a real state that the strict enum cannot express.

    Without that distinction the only way to satisfy the validator on a failed
    record is to pick a real category, which makes crashes indistinguishable
    from classifications: a failed row lands in some team's queue and inflates
    that category's share of the distribution. A null says what actually
    happened.
    """

    model_config = ConfigDict(extra="forbid")

    complaint_id: str
    category: Category | None = None
    urgency: Urgency
    summary: str
    requires_human: bool
    confidence_note: str
    source: Literal["groq"]

    # Outcome of the call, kept deliberately granular so that a transport
    # problem is never mistaken for a model problem:
    #   ok              first attempt parsed and validated
    #   repaired        first attempt failed validation, the repair retry worked
    #   failed          the model returned output we could not validate
    #   transport_failed  the API never gave us an answer (rate limit, timeout,
    #                     connection, 5xx) after exhausting backoff. This is an
    #                     infrastructure outcome and says nothing about model
    #                     quality, so it must be excluded from accuracy metrics
    #                     rather than counted as a wrong answer.
    parse_status: Literal["ok", "repaired", "failed", "transport_failed"]
    retry_count: int = 0
    latency_seconds: float = 0.0

    # Exact counts reported by the API, summed across every call made for this
    # complaint (so a repaired record includes both attempts -- which is what
    # you are actually billed for).
    prompt_tokens: int = 0
    completion_tokens: int = 0

    # Throughput observability. The free tier caps tokens-per-minute well below
    # what this workload wants, so time spent waiting on backoff is a real and
    # sizeable component of wall-clock cost. Recording it per complaint is what
    # makes the 50,000/month projection defensible instead of guessed.
    rate_limit_waits: int = 0
    rate_limit_wait_seconds: float = 0.0

    # Time spent in proactive pacing (min_interval_seconds), recorded separately
    # so latency_seconds can be decomposed. Without this the field silently
    # conflates three different things -- inference, backoff after a refusal, and
    # a deliberate throttle -- and cannot support any statement about how fast
    # the model actually is. Inference time = latency_seconds
    # - rate_limit_wait_seconds - pacing_wait_seconds.
    pacing_wait_seconds: float = 0.0

    # Two distinct fields, because one field cannot answer both questions.
    #   error               set ONLY when this record failed. `error is not
    #                       None` is therefore a valid failure predicate.
    #   first_attempt_error diagnostic: what went wrong on attempt 1 of a record
    #                       that then succeeded on repair. Populated on
    #                       SUCCESSES, so it must not be read as failure.
    # Previously a single `error` field was returned on the repaired path too,
    # which made a clean run report "1 of 10 errors" with zero failures and
    # over-counted in anything aggregating on it.
    error: str | None = None
    first_attempt_error: str | None = None


def schema_instruction() -> str:
    categories = '", "'.join(CATEGORIES)
    return f"""
Return exactly one JSON object with this schema:
{{
  "category": one of ["{categories}"],
  "urgency": one of ["low", "medium", "high"],
  "summary": "1-2 sentence factual summary of the complaint",
  "requires_human": true or false,
  "confidence_note": "brief note about ambiguity, missing context, or why this could be wrong"
}}
Do not include markdown fences, commentary, or keys outside this schema.
""".strip()
