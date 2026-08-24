"""Load and normalize CFPB complaint exports."""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from llm_triage.schema import ComplaintRecord

REQUIRED_COLUMNS = {
    "Complaint ID",
    "Date received",
    "Product",
    "Sub-product",
    "Issue",
    "Consumer complaint narrative",
    "Company",
}


def load_complaints(
    path: str | Path,
    limit: int | None = None,
    start: int = 0,
    ids: list[str] | None = None,
) -> list[ComplaintRecord]:
    """Load complaints, optionally restricted to specific complaint IDs.

    The `ids` filter exists because the evaluation sample and the triaged set
    have to be the same complaints. `make_label_sample.py` draws a stratified
    sample spread across the whole file, while `--limit N` takes the first N
    rows, so the two overlap almost not at all -- which leaves the evaluation
    scoring a handful of records instead of the sample that was labelled.
    """
    df = pd.read_csv(path)
    missing = REQUIRED_COLUMNS.difference(df.columns)
    if missing:
        raise ValueError(f"Input file is missing required columns: {sorted(missing)}")

    if ids is not None:
        wanted = {str(i) for i in ids}
        df = df[df["Complaint ID"].astype(str).isin(wanted)]
        found = set(df["Complaint ID"].astype(str))
        if missing_ids := wanted - found:
            raise ValueError(
                f"{len(missing_ids)} requested complaint IDs are not in {path}: "
                f"{sorted(missing_ids)[:5]}"
            )

    if start:
        df = df.iloc[start:]
    if limit is not None:
        df = df.head(limit)

    complaints = []
    for row in df.to_dict(orient="records"):
        complaints.append(
            ComplaintRecord(
                complaint_id=str(row["Complaint ID"]),
                date_received=str(row["Date received"]),
                product=str(row["Product"]),
                sub_product=str(row["Sub-product"]),
                issue=str(row["Issue"]),
                company=str(row["Company"]),
                state=_clean_optional(row.get("State")),
                tags=_clean_optional(row.get("Tags")),
                narrative=str(row["Consumer complaint narrative"]),
            )
        )
    return complaints


def _clean_optional(value: object) -> str | None:
    if value is None or pd.isna(value):
        return None
    text = str(value).strip()
    return text or None
