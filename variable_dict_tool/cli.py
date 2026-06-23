"""Command line entry point for deterministic fact extraction."""

from __future__ import annotations

import argparse
from pathlib import Path

from .extractor import extract_variable_facts


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Extract deterministic facts from one dict CSV and one Python module."
    )
    parser.add_argument("dict_csv", help="Path to a module-level dict CSV, e.g. dict_income.csv.")
    parser.add_argument(
        "code_path",
        help="Path to the corresponding Python source file, e.g. code/txn_income_v1_1.py.",
    )
    parser.add_argument(
        "-o",
        "--output",
        required=True,
        help="Output path for the facts CSV consumed by the skill.",
    )
    args = parser.parse_args()

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    facts = extract_variable_facts(args.dict_csv, args.code_path)
    facts.to_csv(output, index=False, encoding="utf-8-sig")
    print(f"Wrote deterministic facts to {output}")


if __name__ == "__main__":
    main()
