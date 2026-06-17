---
name: variable-dictionary-generator
description: Generate Chinese variable lineage dictionaries for derived model variables. Use when the user has dict_*.csv files and corresponding Python feature-engineering code and wants each variable's source module, indicator category, input data, filtering, grouping, calculation method, and readable Chinese lineage summary. Especially useful with the local variable_dict_extractor.py fact extractor.
---

# Variable Lineage

## Core Workflow

Use this skill to produce a readable Chinese variable lineage table from a module-level variable dictionary and its corresponding Python derivation file.

1. Locate the project's fact extractor.
   - Prefer `variable_dict_extractor.py` in the current workspace.
   - If absent, ask for the extractor path or create facts by inspecting code manually.

2. Run fact extraction first.

```bash
python3 variable_dict_extractor.py dict_income.csv code/txn_income_v1_1.py -o outputs/income_facts.csv
```

3. Generate LLM-readable batches from the facts CSV.

```bash
python3 ~/.codex/skills/variable-dictionary-generator/scripts/prepare_lineage_batches.py \
  outputs/income_facts.csv \
  --out-dir outputs/income_lineage_batches \
  --batch-size 25
```

4. For each JSONL batch, use the prompt in `references/llm_prompt.md`.
   - The LLM must only use facts provided in the batch.
   - The LLM must output strict JSONL, one JSON object per input row.
   - If evidence is insufficient, use conservative wording such as `根据现有事实无法完全确定` inside the relevant explanation field.

5. Merge LLM JSONL outputs with the facts table into the final lineage table.
   - The final table should be concise. Keep only the columns the user wants.
   - Recommended columns:
     - `feature`
     - `source_module`
     - `time_window_cn`
     - `indicator_category_cn`
     - `source_function_cn`
     - `input_data_cn`
     - `processing_logic_cn`
     - `calculation_logic_cn`
     - `lineage_summary_cn`

## LLM Output Rules

Require the LLM to produce these fields for every variable:

```json
{
  "feature": "...",
  "time_window_cn": "...",
  "indicator_category_cn": "...",
  "source_function_cn": "...",
  "input_data_cn": "...",
  "processing_logic_cn": "...",
  "calculation_logic_cn": "...",
  "lineage_summary_cn": "..."
}
```

Do not let the LLM change factual fields such as `feature` or `source_function`. Use the LLM only to explain and summarize.

The final LLM lineage table should not include the raw `source_function` field. Keep `source_function` only in the facts CSV for technical audit.

## Quality Checks

After generating the lineage table:

- Verify row count matches the facts CSV.
- Verify every `feature` appears exactly once.
- Spot-check 5-10 rows across different `source_function_cn` values.
- Use conservative wording in rows where the facts are incomplete; do not add separate confidence or uncertainty columns to the final table.

## Notes

- Keep the Python extractor deterministic and separate from the LLM layer.
- Prefer batches of 20-40 variables. Smaller batches improve explanation quality.
- Do not ask the LLM to read the full source file unless a row is ambiguous after fact extraction.
