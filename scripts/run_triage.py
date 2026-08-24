from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from llm_triage.config import load_settings
from llm_triage.loader import load_complaints
from llm_triage.triage import TriageClient
from llm_triage.utils import append_jsonl, read_jsonl


def parse_args() -> argparse.Namespace:
    settings = load_settings()
    parser = argparse.ArgumentParser(description="Run batch complaint triage.")
    parser.add_argument("--input", default=settings.input_csv, type=Path)
    parser.add_argument("--output-jsonl", default=settings.output_jsonl, type=Path)
    parser.add_argument("--output-csv", default=settings.output_csv, type=Path)
    parser.add_argument("--model", default=settings.model)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument(
        "--ids-from", type=Path, default=None,
        help="CSV with a 'Complaint ID' column; triage exactly those complaints. "
             "Use this with the evaluation sample so the triaged set and the "
             "hand-labelled set are the same rows.",
    )
    parser.add_argument("--max-narrative-chars", type=int, default=settings.max_narrative_chars)
    parser.add_argument("--max-retries", type=int, default=settings.max_retries)
    parser.add_argument("--timeout-seconds", type=float, default=settings.request_timeout_seconds)
    parser.add_argument(
        "--min-interval-seconds", type=float, default=settings.min_interval_seconds,
        help="Minimum gap between API calls. On a tokens-per-minute cap, pacing "
             "finishes a batch sooner than retrying flat out (try 30 on the free tier).",
    )
    parser.add_argument("--max-transport-attempts", type=int,
                        default=settings.max_transport_attempts)
    parser.add_argument("--overwrite", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    ids = None
    if args.ids_from:
        ids = pd.read_csv(args.ids_from)["Complaint ID"].astype(str).tolist()
        print(f"restricting to {len(ids)} complaint IDs from {args.ids_from}")

    complaints = load_complaints(
        args.input, limit=args.limit, start=args.start, ids=ids
    )
    client = TriageClient(
        model=args.model,
        max_narrative_chars=args.max_narrative_chars,
        max_retries=args.max_retries,
        timeout_seconds=args.timeout_seconds,
        max_transport_attempts=args.max_transport_attempts,
        min_interval_seconds=args.min_interval_seconds,
    )

    args.output_jsonl.parent.mkdir(parents=True, exist_ok=True)
    args.output_csv.parent.mkdir(parents=True, exist_ok=True)
    if args.overwrite and args.output_jsonl.exists():
        args.output_jsonl.unlink()

    existing_ids = set()
    if args.output_jsonl.exists() and not args.overwrite:
        existing_ids = {str(row["complaint_id"]) for row in read_jsonl(args.output_jsonl)}

    for index, complaint in enumerate(complaints, start=1):
        if complaint.complaint_id in existing_ids:
            print(f"[{index}/{len(complaints)}] skip existing {complaint.complaint_id}")
            continue
        result = client.triage(complaint)
        append_jsonl(args.output_jsonl, result.model_dump())
        print(
            f"[{index}/{len(complaints)}] {complaint.complaint_id} "
            f"{result.category} {result.urgency} human={result.requires_human} "
            f"source={result.source}"
        )

    records = read_jsonl(args.output_jsonl)
    pd.DataFrame(records).to_csv(args.output_csv, index=False)
    print(f"Wrote {len(records)} records to {args.output_csv}")


if __name__ == "__main__":
    main()
