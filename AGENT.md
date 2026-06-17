# Agent Guide

This project builds variable lineage dictionaries from `dict_*.csv` files and corresponding Python feature derivation code.

## Default Workflow

1. Identify the dictionary CSV and the matching Python source file.
   - Example: `dict_income.csv` with `code/txn_income_v1_1.py`.
   - Example: `dict_lender.csv` with `code/txn_lender.py`.

2. Run deterministic fact extraction.

```bash
python3 -m variable_dict_tool <dict_csv> <code_path> -o outputs/<module>_facts.csv
```

3. Prepare JSONL batches for LLM summarization.

```bash
python3 skills/variable-dictionary-generator/scripts/prepare_lineage_batches.py \
  outputs/<module>_facts.csv \
  --out-dir outputs/<module>_lineage_batches \
  --batch-size 25
```

4. Use the prompt in:

```text
skills/variable-dictionary-generator/references/llm_prompt.md
```

5. Merge LLM JSONL outputs into a final CSV with the business-facing schema.

## Important Boundaries

- Do not embed LLM calls inside `variable_dict_tool`.
- Keep `variable_dict_tool` deterministic and auditable.
- Do not include `source_function`, `match_confidence`, `uncertainty_cn`, or `llm_confidence` in the final business-facing output unless explicitly requested.
- Keep `source_function` in the facts table for technical audit.
- Include `time_window_cn` in the final output.
- Use conservative wording when facts are incomplete.

## Expected Final Columns

```text
feature
source_module
time_window_cn
indicator_category_cn
source_function_cn
input_data_cn
processing_logic_cn
calculation_logic_cn
lineage_summary_cn
```

## Quality Checks

After generating final output:

- Row count must match the facts CSV.
- `feature` must be unique.
- Core final fields should not be empty.
- Spot-check several functions and time windows.
- Confirm rows with weak facts use conservative language rather than invented logic.

## Git Notes

Generated outputs and caches are ignored by `.gitignore`.

Commit source files, package files, and skill files. Avoid committing local generated CSV outputs unless the user explicitly asks for examples or fixtures.

