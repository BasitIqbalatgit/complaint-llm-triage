from __future__ import annotations

import argparse
from pathlib import Path

from llm_triage.config import load_settings
from llm_triage.evaluation import create_label_sample


def parse_args() -> argparse.Namespace:
    settings = load_settings()
    parser = argparse.ArgumentParser(description="Create a stratified hand-labeling sample.")
    parser.add_argument("--input", default=settings.input_csv, type=Path)
    parser.add_argument("--output", default=settings.label_sample_csv, type=Path)
    parser.add_argument("--n", default=30, type=int)
    parser.add_argument("--random-state", default=42, type=int)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    sample = create_label_sample(args.input, args.output, n=args.n, random_state=args.random_state)
    print(f"Wrote {len(sample)} rows to {args.output}")


if __name__ == "__main__":
    main()
