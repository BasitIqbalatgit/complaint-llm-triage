"""Groq-backed complaint triage client."""

from __future__ import annotations

import os
import re
import time

from llm_triage.prompts import SYSTEM_INSTRUCTIONS, build_repair_prompt, build_user_prompt
from llm_triage.schema import ComplaintRecord, TriageRecord, TriageResult
from llm_triage.utils import extract_json_object

# Groq puts the wait in a Retry-After header and also spells it out in the error
# text ("Please try again in 16.754999999s"). Prefer the header; fall back to
# parsing the message so we still cooperate if the header is ever absent.
RETRY_AFTER_RE = re.compile(r"try again in ([0-9.]+)s", re.IGNORECASE)


class TransportFailure(RuntimeError):
    """The API never returned an answer: rate limit, timeout, connection error
    or 5xx, after backoff was exhausted.

    This is separated from validation failure on purpose. A rate limit says
    nothing about whether the model can do the task, so collapsing the two into
    one error path -- as a single `except Exception` does -- writes off a
    complaint that a short wait would have handled, and then pollutes quality
    metrics with an infrastructure problem.
    """


class TriageClient:
    """LLM triage client with structured parsing, one repair retry, and safe failure."""

    def __init__(
        self,
        model: str,
        max_narrative_chars: int = 8000,
        max_retries: int = 1,
        timeout_seconds: float = 45.0,
        max_transport_attempts: int = 5,
        initial_backoff_seconds: float = 5.0,
        max_backoff_seconds: float = 90.0,
        min_interval_seconds: float = 0.0,
    ) -> None:
        from groq import (
            APIConnectionError,
            APITimeoutError,
            Groq,
            InternalServerError,
            RateLimitError,
        )

        api_key = os.environ.get("GROQ_API_KEY")
        if not api_key:
            raise RuntimeError("GROQ_API_KEY is required. Add it to .env or the environment.")

        self.model = model
        self.max_narrative_chars = max_narrative_chars
        self.max_retries = max_retries
        self.max_transport_attempts = max_transport_attempts
        self.initial_backoff_seconds = initial_backoff_seconds
        self.max_backoff_seconds = max_backoff_seconds

        # Proactive pacing. Backoff alone is reactive: it recovers from a 429
        # only after being refused. On a tokens-per-minute cap a tight loop
        # spends most of its life being refused, so a floor on the gap between
        # calls makes a long batch finish sooner than retrying flat out.
        self.min_interval_seconds = min_interval_seconds
        self._last_call_started = 0.0

        self._retryable = (RateLimitError, APITimeoutError, APIConnectionError, InternalServerError)

        # max_retries=0 disables the SDK's own hidden retry loop. We want one
        # place doing backoff, and we want it to be the one we can observe and
        # report -- silent double-retrying would make the throughput numbers
        # recorded on each record meaningless.
        self.client = Groq(api_key=api_key, timeout=timeout_seconds, max_retries=0)

    def triage(self, complaint: ComplaintRecord) -> TriageResult:
        started = time.perf_counter()
        prompt = build_user_prompt(complaint, self.max_narrative_chars)
        retry_count = 0
        raw_response = ""
        parse_status = "ok"
        first_attempt_error: str | None = None
        self._waits = 0
        self._wait_seconds = 0.0
        self._pacing_seconds = 0.0
        self._prompt_tokens = 0
        self._completion_tokens = 0

        messages = [
            {"role": "system", "content": SYSTEM_INSTRUCTIONS},
            {"role": "user", "content": prompt},
        ]

        # --- Transport: retried with backoff, never treated as a model error --
        try:
            raw_response = self._call_with_backoff(messages)
        except TransportFailure as exc:
            return self._failed_result(
                complaint, started, retry_count, str(exc), status="transport_failed"
            )

        # --- Validation: the model answered, but was the answer usable? -------
        try:
            record = self._parse(raw_response)
        except Exception as exc:
            first_attempt_error = str(exc)
            if self.max_retries <= 0:
                return self._failed_result(
                    complaint, started, retry_count, first_attempt_error
                )

            retry_count = 1

            # Repair as a CONTINUATION of the same conversation, not a fresh
            # prompt. The narrative, complaint metadata, routing taxonomy and
            # urgency guide all stay in context. Building a standalone repair
            # prompt (as this previously did) sends the model only the bare enum
            # names and a truncated fragment of its own reasoning, so the retry
            # runs under a materially different and degraded configuration --
            # while still being recorded as "repaired", which reads as benign.
            # Re-sending the narrative costs input tokens; prompt caching makes
            # that close to free in production, and correctness is worth it.
            repair_messages = messages + [
                {"role": "assistant", "content": raw_response},
                {"role": "user", "content": build_repair_prompt(first_attempt_error)},
            ]

            try:
                raw_response = self._call_with_backoff(repair_messages)
                record = self._parse(raw_response)
                parse_status = "repaired"
            except TransportFailure as transport_exc:
                return self._failed_result(
                    complaint, started, retry_count,
                    f"{first_attempt_error}; repair unreachable: {transport_exc}",
                    status="transport_failed", first_attempt_error=first_attempt_error,
                )
            except Exception as repair_exc:
                return self._failed_result(
                    complaint, started, retry_count,
                    f"repair failed: {repair_exc}",
                    first_attempt_error=first_attempt_error,
                )

        return TriageResult(
            complaint_id=complaint.complaint_id,
            **record.model_dump(),
            source="groq",
            parse_status=parse_status,
            retry_count=retry_count,
            latency_seconds=round(time.perf_counter() - started, 4),
            prompt_tokens=self._prompt_tokens,
            completion_tokens=self._completion_tokens,
            rate_limit_waits=self._waits,
            rate_limit_wait_seconds=round(self._wait_seconds, 2),
            pacing_wait_seconds=round(self._pacing_seconds, 2),
            error=None,                                # this record succeeded
            first_attempt_error=first_attempt_error,   # diagnostic only
        )

    # ------------------------------------------------------------------ retry --
    def _retry_after_seconds(self, exc: Exception) -> float | None:
        """Read the wait the API asked for, preferring its header."""
        response = getattr(exc, "response", None)
        header = getattr(response, "headers", {}) or {}
        raw = header.get("retry-after") or header.get("Retry-After")
        if raw:
            try:
                return float(raw)
            except (TypeError, ValueError):
                pass
        match = RETRY_AFTER_RE.search(str(exc))
        return float(match.group(1)) if match else None

    def _call_with_backoff(self, messages: list[dict[str, str]]) -> str:
        """Call the model, retrying only errors that a wait can actually fix.

        Honours the API's own Retry-After when present, because guessing a
        backoff when the server has told us the exact number is strictly worse:
        too short and we are refused again, too long and the batch crawls.
        """
        delay = self.initial_backoff_seconds
        last_exc: Exception | None = None

        for attempt in range(1, self.max_transport_attempts + 1):
            gap = time.monotonic() - self._last_call_started
            if self.min_interval_seconds and gap < self.min_interval_seconds:
                pause = self.min_interval_seconds - gap
                self._pacing_seconds += pause
                time.sleep(pause)
            self._last_call_started = time.monotonic()

            try:
                return self._call(messages)
            except self._retryable as exc:
                last_exc = exc
                if attempt == self.max_transport_attempts:
                    break
                wait = self._retry_after_seconds(exc) or delay
                wait = min(wait, self.max_backoff_seconds)
                self._waits += 1
                self._wait_seconds += wait
                print(
                    f"    {type(exc).__name__}: waiting {wait:.1f}s "
                    f"(attempt {attempt}/{self.max_transport_attempts})",
                    flush=True,
                )
                time.sleep(wait)
                delay = min(delay * 2, self.max_backoff_seconds)

        raise TransportFailure(
            f"{type(last_exc).__name__} after {self.max_transport_attempts} attempts: "
            f"{str(last_exc)[:200]}"
        ) from last_exc

    def _call(self, messages: list[dict[str, str]]) -> str:
        """Send a message list and return the assistant text.

        Exact token usage is recorded as a side effect rather than estimated.
        Groq returns prompt_tokens and completion_tokens on every response, and
        measured against them the previous len/4 heuristic was 11% low on the
        prompt and 13% high on the completion -- errors in opposite directions,
        so they do not cancel. The 50,000/month cost projection is built on
        these numbers, so they should be the real ones.
        """
        response = self.client.chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=0,
            # Reasoning models (qwen3) emit a <think> block inline in the message
            # content before the answer. Measured on this dataset, the reasoning
            # alone consumes ~1,300 completion tokens, so a 500-token ceiling
            # truncated every single response before any JSON was produced
            # (finish_reason="length", 0 of 10 first-attempt successes).
            max_tokens=3000,
        )

        usage = getattr(response, "usage", None)
        if usage is not None:
            self._prompt_tokens += int(getattr(usage, "prompt_tokens", 0) or 0)
            self._completion_tokens += int(getattr(usage, "completion_tokens", 0) or 0)

        message = response.choices[0].message
        if message.content and message.content.strip():
            return message.content

        # Empty content is a real failure mode worth naming, not something to
        # paper over. Returning the serialised response envelope here (as this
        # previously did) produces valid JSON that parses and then fails schema
        # validation with a message that describes the envelope rather than the
        # actual problem, which sends you looking in the wrong place.
        raise ValueError(
            f"model returned empty content (finish_reason="
            f"{response.choices[0].finish_reason!r})"
        )

    def _parse(self, raw_response: str) -> TriageRecord:
        parsed = extract_json_object(raw_response)
        return TriageRecord.model_validate(parsed)

    def _failed_result(
        self,
        complaint: ComplaintRecord,
        started: float,
        retry_count: int,
        error: str,
        status: str = "failed",
        first_attempt_error: str | None = None,
    ) -> TriageResult:
        reason = (
            "The API did not return a response"
            if status == "transport_failed"
            else "The model returned output that could not be validated"
        )
        return TriageResult(
            complaint_id=complaint.complaint_id,
            # No category. A failed triage has not classified anything, and
            # naming a real destination here would route the complaint to a team
            # on the strength of a crash.
            category=None,
            # urgency and requires_human are NOT placeholders -- they are the
            # deliberate fail-safe. If we could not triage it, a human looks at
            # it, and they look sooner rather than later.
            urgency="high",
            summary=(
                f"Automatic triage failed for complaint {complaint.complaint_id}. "
                f"{reason}. Human review is required before routing or closure."
            ),
            requires_human=True,
            confidence_note=(
                f"No automated decision should be trusted for this record ({status}). "
                "No category was assigned."
            ),
            source="groq",
            parse_status=status,
            retry_count=retry_count,
            latency_seconds=round(time.perf_counter() - started, 4),
            prompt_tokens=self._prompt_tokens,
            completion_tokens=self._completion_tokens,
            rate_limit_waits=self._waits,
            rate_limit_wait_seconds=round(self._wait_seconds, 2),
            pacing_wait_seconds=round(self._pacing_seconds, 2),
            error=error,
            first_attempt_error=first_attempt_error,
        )
