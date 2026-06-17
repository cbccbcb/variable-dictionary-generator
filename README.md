# Variable Dictionary Generator

Generate deterministic facts and Chinese lineage dictionaries for derived model variables.

This repository contains two layers:

- `variable_dict_tool`: a deterministic Python extractor for source facts.
- `skills/variable-dictionary-generator`: a Codex skill that turns extracted facts into concise Chinese variable lineage output.

The intended workflow is:

1. Provide a module-level variable dictionary CSV, such as `dict_income.csv`.
2. Provide the corresponding Python derivation file, such as `code/txn_income_v1_1.py`.
3. Extract factual lineage fields from source code.
4. Use the skill prompt to generate a business-readable Chinese variable dictionary.

## Repository Layout

```text
variable_dict_extractor.py                  # Single-file CLI wrapper
variable_dict_tool/                         # Importable Python package
  __init__.py
  __main__.py
  cli.py
  extractor.py
skills/variable-dictionary-generator/       # Codex skill
  SKILL.md
  agents/openai.yaml
  references/llm_prompt.md
  scripts/prepare_lineage_batches.py
```

Local sample dictionaries and source files may live in `dict_*.csv` and `code/`, but they are not required for the package itself.

## Requirements

```bash
pip install pandas
```

The extractor uses Python standard library AST parsing plus `pandas`.

## Extract Facts

Use the single-file wrapper:

```bash
python3 variable_dict_extractor.py dict_income.csv code/txn_income_v1_1.py -o outputs/income_facts.csv
```

Or use the package entry point:

```bash
python3 -m variable_dict_tool dict_income.csv code/txn_income_v1_1.py -o outputs/income_facts.csv
```

The facts CSV includes fields such as:

```text
feature
source_file
source_module
source_function
metric_family
metric_subject
metric_statistic
time_window
time_window_unit
has_time_window
input_fields
filter_conditions
groupby_keys
aggregation_method
calculation_expression
match_status
match_confidence
```

## Prepare LLM Batches

```bash
python3 skills/variable-dictionary-generator/scripts/prepare_lineage_batches.py \
  outputs/income_facts.csv \
  --out-dir outputs/income_lineage_batches \
  --batch-size 25
```

Then use `skills/variable-dictionary-generator/references/llm_prompt.md` for each JSONL batch.

## Final Output Schema

The final Chinese lineage table should be concise and contain:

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

Raw technical fields such as `source_function`, `match_confidence`, and extraction details should stay in the facts CSV for audit, not in the final business-facing output.

## Design Principle

Keep deterministic extraction and LLM explanation separate:

- The Python package extracts facts from code and variable names.
- The skill converts facts into stable Chinese descriptions.
- The LLM should not invent fields that are not present in the extracted facts.

