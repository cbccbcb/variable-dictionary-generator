"""Command line entry point for variable fact extraction."""

from __future__ import annotations

import argparse
from pathlib import Path

from .extractor import extract_variable_facts


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Extract source facts for variables listed in a module-level dict CSV."
    )
    parser.add_argument("dict_csv", help="Path to a module-level dict CSV, e.g. dict_income.csv.")
    parser.add_argument(
        "code_path",
        help="Path to the corresponding Python source file, e.g. code/txn_income_v1_1.py.",
    )
    parser.add_argument(
        "-o",
        "--output",
        help="Optional CSV output path. If omitted, prints to stdout.",
    )
    args = parser.parse_args()

    facts = extract_variable_facts(args.dict_csv, args.code_path)
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        facts.to_csv(output, index=False, encoding="utf-8-sig")
    else:
        print(facts.to_csv(index=False))


if __name__ == "__main__":
    main()
