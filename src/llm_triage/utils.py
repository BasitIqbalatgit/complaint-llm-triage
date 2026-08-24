"""Shared helpers for JSONL, token estimates, and resilient parsing."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any


# Reasoning models emit their chain of thought inline in message.content,
# wrapped in <think>...</think>, before the actual answer.
THINK_BLOCK_RE = re.compile(r"(?s)<think\b[^>]*>.*?</think>")
OPEN_THINK_RE = re.compile(r"<think\b[^>]*>")


def estimate_tokens(text: str) -> int:
    # Good enough for prototype cost sizing without adding tokenizer dependencies.
    return max(1, round(len(text) / 4))


def extract_json_object(text: str) -> dict[str, Any]:
    cleaned = text.strip()

    # Strip the reasoning block BEFORE any brace scanning happens below. This
    # ordering is the whole point: the model's reasoning discusses the required
    # JSON schema, so it contains braces of its own. Scanning find("{") ..
    # rfind("}") across the full string splices reasoning text into the payload
    # and fails with a misleading "Extra data" error rather than a clean parse.
    cleaned = THINK_BLOCK_RE.sub("", cleaned).strip()

    # An opening <think> with no closing tag means the response was cut off
    # before the model ever reached the JSON. Report that as what it is, so the
    # cause (an insufficient max_tokens budget) is visible in the error field
    # instead of surfacing as a generic JSON decode failure.
    if OPEN_THINK_RE.search(cleaned):
        raise ValueError(
            "response truncated inside a <think> block; no JSON was emitted "
            "(increase max_tokens)"
        )

    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?", "", cleaned.strip(), flags=re.IGNORECASE).strip()
        cleaned = re.sub(r"```$", "", cleaned.strip()).strip()

    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise
        parsed = json.loads(cleaned[start : end + 1])

    if not isinstance(parsed, dict):
        raise ValueError("expected a JSON object")
    return parsed


def append_jsonl(path: str | Path, record: dict[str, Any]) -> None:
    output_path = Path(path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("a", encoding="utf-8") as file:
        file.write(json.dumps(record, ensure_ascii=False) + "\n")


def read_jsonl(path: str | Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    with Path(path).open("r", encoding="utf-8") as file:
        for line in file:
            if line.strip():
                records.append(json.loads(line))
    return records
