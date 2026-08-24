"""Evaluation utilities for hand-labeled complaint triage samples."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

GOLD_COLUMNS = {"Complaint ID", "gold_category", "gold_urgency", "gold_requires_human"}


def create_label_sample(
    input_csv: str | Path,
    output_csv: str | Path,
    n: int = 30,
    random_state: int = 42,
) -> pd.DataFrame:
    df = pd.read_csv(input_csv)
    samples = []
    per_issue = max(1, round(n / max(1, df["Issue"].nunique())))
    for _, group in df.groupby("Issue", group_keys=False):
        samples.append(group.sample(min(len(group), per_issue), random_state=random_state))

    sample = pd.concat(samples).drop_duplicates(subset=["Complaint ID"])
    if len(sample) < n:
        remaining = df[~df["Complaint ID"].isin(sample["Complaint ID"])]
        sample = pd.concat(
            [sample, remaining.sample(min(len(remaining), n - len(sample)), random_state=random_state)]
        )
    sample = sample.sample(frac=1, random_state=random_state).head(n)

    output = sample[
        [
            "Complaint ID",
            "Consumer complaint narrative",
        ]
    ].copy()
    output["gold_category"] = ""
    output["gold_urgency"] = ""
    output["gold_requires_human"] = ""

    Path(output_csv).parent.mkdir(parents=True, exist_ok=True)
    output.to_csv(output_csv, index=False)
    return output


def evaluate_predictions(predictions_csv: str | Path, labels_csv: str | Path) -> dict[str, object]:
    predictions = pd.read_csv(predictions_csv)
    labels = pd.read_csv(labels_csv)
    predictions["complaint_id"] = predictions["complaint_id"].astype(str)
    labels["Complaint ID"] = labels["Complaint ID"].astype(str)
    missing = GOLD_COLUMNS.difference(labels.columns)
    if missing:
        raise ValueError(f"Labels file is missing required columns: {sorted(missing)}")

    labels = labels.dropna(subset=["gold_category", "gold_urgency", "gold_requires_human"])
    labels = labels[
        (labels["gold_category"].astype(str).str.strip().str.len() > 0)
        & (labels["gold_urgency"].astype(str).str.strip().str.len() > 0)
        & (labels["gold_requires_human"].astype(str).str.strip().str.len() > 0)
    ]

    merged = labels.merge(
        predictions,
        left_on="Complaint ID",
        right_on="complaint_id",
        how="inner",
        suffixes=("_gold", "_pred"),
    )
    if merged.empty:
        raise ValueError("No overlapping Complaint ID values between predictions and labels")

    gold_human = merged["gold_requires_human"].map(_as_bool)
    pred_human = merged["requires_human"].map(_as_bool)

    # A record the pipeline could not triage counts as incorrect on all three
    # fields. This has to be explicit rather than left to string comparison,
    # because a failed record still carries urgency="high" and
    # requires_human=True as fail-safe values -- and those are the most common
    # gold values, so they would frequently match by luck and hand the pipeline
    # free credit for crashing. Category is already None on failure and so can
    # never match, but urgency and requires_human need the mask.
    if "parse_status" in merged:
        usable = ~merged["parse_status"].isin(["failed", "transport_failed"])
    else:
        usable = pd.Series(True, index=merged.index)

    category_correct = (merged["gold_category"] == merged["category"]) & usable
    urgency_correct = (merged["gold_urgency"] == merged["urgency"]) & usable
    human_correct = (gold_human == pred_human) & usable

    # For the safety metric, a failed record IS escalated to a human (the
    # fail-safe sets requires_human=True), so it genuinely is a true positive
    # when the gold label agrees. This is the one place where counting the
    # fail-safe is correct rather than flattering: the complaint really does
    # reach a person.
    true_positive = int((gold_human & pred_human).sum())
    false_positive = int((~gold_human & pred_human).sum())
    false_negative = int((gold_human & ~pred_human).sum())

    precision_denominator = true_positive + false_positive
    recall_denominator = true_positive + false_negative

    high_risk_misses = merged[gold_human & ~pred_human]["Complaint ID"].astype(str).tolist()

    return {
        "labeled_count": int(len(merged)),
        "category_accuracy": float(category_correct.mean()),
        "urgency_accuracy": float(urgency_correct.mean()),
        "requires_human_accuracy": float(human_correct.mean()),
        "requires_human_precision": (
            true_positive / precision_denominator if precision_denominator else None
        ),
        "requires_human_recall": true_positive / recall_denominator if recall_denominator else None,
        "high_risk_false_negative_count": false_negative,
        "high_risk_false_negative_complaint_ids": high_risk_misses,
        # Coverage, reported separately from quality. "90% accurate" means
        # something very different at 100% coverage than at 60%, so blending
        # them into one headline number hides which system you have.
        "usable_rate": float(usable.mean()),
        "failed_count": int((~usable).sum()),
        "invalid_or_failed_rate": float((~usable).mean()),
    }


def write_report(report: dict[str, object], output_path: str | Path) -> None:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2), encoding="utf-8")


def _as_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"true", "1", "yes", "y"}:
        return True
    if text in {"false", "0", "no", "n"}:
        return False
    raise ValueError(f"Cannot parse boolean label: {value}")
