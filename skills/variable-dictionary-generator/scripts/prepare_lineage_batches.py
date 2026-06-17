#!/usr/bin/env python3
"""Prepare compact JSONL batches for LLM variable-lineage generation."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import pandas as pd


KEEP_COLUMNS = [
    "feature",
    "model_vars",
    "source_file",
    "source_module",
    "source_function",
    "metric_family",
    "metric_subject",
    "metric_statistic",
    "time_window",
    "time_window_unit",
    "has_time_window",
    "input_fields",
    "filter_conditions",
    "groupby_keys",
    "aggregation_method",
    "calculation_expression",
    "depends_on_features",
    "assignment_context",
    "match_status",
    "match_confidence",
]


def _clean_value(value):
    if value is None:
        return ""
    if isinstance(value, float) and math.isnan(value):
        return ""
    return value


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("facts_csv")
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--batch-size", type=int, default=25)
    args = parser.parse_args()

    facts_path = Path(args.facts_csv)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    df = pd.read_csv(facts_path)
    cols = [c for c in KEEP_COLUMNS if c in df.columns]
    slim = df.loc[:, cols].copy()

    manifest = []
    for batch_idx, start in enumerate(range(0, len(slim), args.batch_size), start=1):
        batch = slim.iloc[start : start + args.batch_size]
        path = out_dir / f"batch_{batch_idx:04d}.jsonl"
        with path.open("w", encoding="utf-8") as f:
            for row in batch.to_dict(orient="records"):
                cleaned = {k: _clean_value(v) for k, v in row.items()}
                f.write(json.dumps(cleaned, ensure_ascii=False) + "\n")
        manifest.append({"batch": batch_idx, "path": str(path), "rows": len(batch)})

    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote {len(manifest)} batches to {out_dir}")


if __name__ == "__main__":
    main()
