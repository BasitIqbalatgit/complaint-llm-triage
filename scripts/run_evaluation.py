from __future__ import annotations

import argparse
from pathlib import Path

from llm_triage.config import load_settings
from llm_triage.evaluation import evaluate_predictions, write_report


def parse_args() -> argparse.Namespace:
    settings = load_settings()
    parser = argparse.ArgumentParser(description="Evaluate predictions against hand labels.")
    parser.add_argument("--predictions", default=settings.output_csv, type=Path)
    parser.add_argument("--labels", default=settings.labeled_csv, type=Path)
    parser.add_argument("--output", default=settings.evaluation_report, type=Path)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    report = evaluate_predictions(args.predictions, args.labels)
    write_report(report, args.output)
    for key, value in report.items():
        print(f"{key}: {value}")
    print(f"Wrote report to {args.output}")


if __name__ == "__main__":
    main()
