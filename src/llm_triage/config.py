"""Runtime configuration for scripts."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    input_csv: Path = Path("data/complaints-2026-08-23_13_21.csv")
    output_jsonl: Path = Path("outputs/triage_results.jsonl")
    output_csv: Path = Path("outputs/triage_results.csv")
    label_sample_csv: Path = Path("eval/complaint_triage_human_eval_sample.csv")
    labeled_csv: Path = Path("eval/labeled_sample.csv")
    evaluation_report: Path = Path("outputs/evaluation_report.json")
    model: str = "qwen/qwen3.6-27b"
    max_narrative_chars: int = 8000
    request_timeout_seconds: float = 45.0
    max_retries: int = 1

    # Transport retry / pacing. The Groq free tier caps tokens-per-minute at
    # 8,000 while one complaint costs roughly 1,200 prompt + up to 3,000
    # completion tokens, so a batch is rate-limit bound rather than latency
    # bound. min_interval_seconds paces calls proactively; the backoff below
    # handles the refusals that still get through.
    max_transport_attempts: int = 5
    initial_backoff_seconds: float = 5.0
    max_backoff_seconds: float = 90.0
    min_interval_seconds: float = 0.0


def load_settings() -> Settings:
    load_dotenv()
    return Settings(
        input_csv=Path(os.getenv("TRIAGE_INPUT_CSV", Settings.input_csv.as_posix())),
        output_jsonl=Path(os.getenv("TRIAGE_OUTPUT_JSONL", Settings.output_jsonl.as_posix())),
        output_csv=Path(os.getenv("TRIAGE_OUTPUT_CSV", Settings.output_csv.as_posix())),
        model=os.getenv("TRIAGE_MODEL", Settings.model),
        max_narrative_chars=int(os.getenv("TRIAGE_MAX_NARRATIVE_CHARS", Settings.max_narrative_chars)),
        request_timeout_seconds=float(
            os.getenv("TRIAGE_REQUEST_TIMEOUT_SECONDS", Settings.request_timeout_seconds)
        ),
        max_retries=int(os.getenv("TRIAGE_MAX_RETRIES", Settings.max_retries)),
        max_transport_attempts=int(
            os.getenv("TRIAGE_MAX_TRANSPORT_ATTEMPTS", Settings.max_transport_attempts)
        ),
        initial_backoff_seconds=float(
            os.getenv("TRIAGE_INITIAL_BACKOFF_SECONDS", Settings.initial_backoff_seconds)
        ),
        max_backoff_seconds=float(
            os.getenv("TRIAGE_MAX_BACKOFF_SECONDS", Settings.max_backoff_seconds)
        ),
        min_interval_seconds=float(
            os.getenv("TRIAGE_MIN_INTERVAL_SECONDS", Settings.min_interval_seconds)
        ),
    )
