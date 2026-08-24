"""Deterministic property checks for generated summaries.

A summary has no single correct string, so it cannot be graded by comparison
against a reference. It can, however, be graded against *invariants* -- things
that must be true of any acceptable summary regardless of wording. This module
implements the invariants that need no LLM and no human, so they can run over
every row of a batch for free and reproducibly.

What is checked here:

  numeric fidelity   every number, amount and year in the summary must appear
                     in the source. Fabricated amounts are the most damaging
                     hallucination in a payments context.
  entity fidelity    capitalised multi-word names in the summary must appear in
                     the source ("Chase" in a Cash App complaint is a hard fail).
  format compliance  1-2 sentences, no markdown, no newlines.
  privacy            the summary must not emit long digit runs that look like
                     card or account numbers.

What is deliberately NOT checked here, because it needs judgment:
completeness, actionability, and whether an unsupported *claim* was made in
prose without numbers. Those are the human rubric in evaluation.py.

The "source" is the narrative PLUS the metadata block injected into the prompt
(complaint_id, date_received, company, product), because the model may
legitimately cite any of those.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# 1,234.56 | 1234 | 12.5  -- also matches inside CFPB's {$1000.00} redaction form
NUMBER_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")
# Consecutive capitalised words: "Cash App", "Western Union", "Chase"
ENTITY_RE = re.compile(r"\b[A-Z][a-zA-Z]{1,}(?:\s+[A-Z][a-zA-Z]{1,})*\b")
SENTENCE_RE = re.compile(r"[.!?]+(?:\s|$)")
LONG_DIGIT_RUN_RE = re.compile(r"\d{9,}")
MARKDOWN_RE = re.compile(r"(\*\*|__|```|^\s*[-*]\s|^#{1,6}\s)", re.MULTILINE)

# Words that pass ENTITY_RE but carry no identity: sentence openers, weekdays,
# months, and vocabulary the model reliably uses when describing a complaint.
ENTITY_STOPWORDS = frozenset(
    """
    The A An This That These Those It They He She We I You There Here
    Monday Tuesday Wednesday Thursday Friday Saturday Sunday
    January February March April May June July August September October
    November December
    Customer Consumer Complainant Company Bank Card Account Wallet Transfer
    Fraud Scam Unauthorized Unauthorised Human Review Triage Payment Payments
    Mobile Digital Money Service Product Issue State Date Amount Funds
    """.split()
)


@dataclass
class SummaryCheck:
    """Outcome of the deterministic checks for one summary."""

    complaint_id: str
    passed: bool = True
    sentence_count: int = 0
    char_count: int = 0
    unsupported_numbers: list[str] = field(default_factory=list)
    unsupported_entities: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        return {
            "complaint_id": self.complaint_id,
            "summary_checks_passed": self.passed,
            "sentence_count": self.sentence_count,
            "char_count": self.char_count,
            "unsupported_numbers": ";".join(self.unsupported_numbers),
            "unsupported_entities": ";".join(self.unsupported_entities),
            "failures": ";".join(self.failures),
        }


def _normalise_number(raw: str) -> str:
    """Strip thousands separators and a trailing .00 so that '1,000.00', '1000'
    and '1000.0' all compare equal. Without this the checker fires constantly on
    pure reformatting, which would make it useless."""
    text = raw.replace(",", "")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _numbers(text: str) -> set[str]:
    return {_normalise_number(m.group()) for m in NUMBER_RE.finditer(text)}


def _entities(text: str) -> set[str]:
    found = set()
    for match in ENTITY_RE.finditer(text):
        phrase = match.group().strip()
        # Drop leading stopwords ("The Cash App account" -> "Cash App account")
        words = [w for w in phrase.split() if w not in ENTITY_STOPWORDS]
        if not words:
            continue
        candidate = " ".join(words)
        if len(candidate) > 2 and not candidate.isupper():
            found.add(candidate)
    return found


def check_summary(
    complaint_id: str,
    summary: str,
    narrative: str,
    metadata_text: str = "",
    max_sentences: int = 2,
    max_chars: int = 400,
) -> SummaryCheck:
    """Run every deterministic invariant against one summary."""
    result = SummaryCheck(complaint_id=complaint_id)
    summary = (summary or "").strip()
    source = f"{narrative}\n{metadata_text}"

    if not summary:
        result.passed = False
        result.failures.append("empty_summary")
        return result

    result.char_count = len(summary)
    result.sentence_count = max(1, len(SENTENCE_RE.findall(summary)))

    # --- format ------------------------------------------------------------
    if result.sentence_count > max_sentences:
        result.failures.append(f"too_many_sentences({result.sentence_count})")
    if result.char_count > max_chars:
        result.failures.append(f"too_long({result.char_count})")
    if "\n" in summary:
        result.failures.append("contains_newline")
    if MARKDOWN_RE.search(summary):
        result.failures.append("contains_markdown")

    # --- privacy -----------------------------------------------------------
    if LONG_DIGIT_RUN_RE.search(summary):
        result.failures.append("possible_pii_digit_run")

    # --- numeric fidelity: the hallucination detector -----------------------
    source_numbers = _numbers(source)
    for number in sorted(_numbers(summary)):
        # Small integers are almost always counts the model wrote itself
        # ("two transactions"), not claims copied from the source.
        if number in source_numbers:
            continue
        if number.isdigit() and int(number) <= 12:
            continue
        result.unsupported_numbers.append(number)
    if result.unsupported_numbers:
        result.failures.append(f"unsupported_numbers({len(result.unsupported_numbers)})")

    # --- entity fidelity ---------------------------------------------------
    source_lower = source.lower()
    for entity in sorted(_entities(summary)):
        if entity.lower() not in source_lower:
            result.unsupported_entities.append(entity)
    if result.unsupported_entities:
        result.failures.append(f"unsupported_entities({len(result.unsupported_entities)})")

    result.passed = not result.failures
    return result
