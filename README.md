# Variable Dictionary Generator

Generate deterministic facts for derived model variables, then use the bundled Codex skill to produce Chinese lineage dictionaries.

This repository contains two parts:

- `variable_dict_tool`: deterministic fact extraction from dictionaries and Python derivation code.
- `skills/variable-dictionary-generator`: the official Chinese lineage generation workflow.

The intended workflow is:

1. Provide a module-level variable dictionary CSV, such as `dict_income.csv`.
2. Provide the corresponding Python derivation file, such as `code/txn_income_v1_1.py`.
3. Run the `variable-dictionary-generator` skill to create the final business-readable Chinese variable lineage dictionary.

## Repository Layout

```text
variable_dict_extractor.py                  # Fact extraction entry point used by the skill
variable_dict_tool/                         # Importable Python package
  __init__.py
  __main__.py
  cli.py
  extractor.py
skills/variable-dictionary-generator/       # Codex skill
  SKILL.md
  agents/openai.yaml
  references/llm_prompt.md
  scripts/prepare_lineage_batches.py         # Optional legacy/debug helper
```

Local sample dictionaries and source files may live in `dict_*.csv` and `code/`, but they are not required for the package itself.

## Requirements

```bash
pip install pandas
```

The extractor uses Python standard library AST parsing plus `pandas`. The project
package does not call external LLM APIs.

## Extract Facts

Use the project entry point to generate deterministic facts:

```bash
python3 variable_dict_extractor.py dict_income.csv code/txn_income_v1_1.py -o outputs/debug/income_facts.csv
```

The facts CSV is a technical audit artifact consumed by the skill. It includes
source module, source function, parsed metric information, input fields, filters,
grouping, calculation expression, and match confidence.

## Generate Chinese Lineage

Use the Codex skill `variable-dictionary-generator` for final Chinese lineage
generation. The skill reads the facts CSV in chunks, uses the model in the skill
workflow, and writes only the final CSV. It does not require `OPENAI_API_KEY`,
`OPENAI_MODEL`, `OPENAI_BASE_URL`, or project-level LLM CLI flags.

The final CSV contains:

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

Recommended final path:

```text
outputs/final/income_lineage.csv
```

## Design Principle

Keep deterministic extraction and skill-based LLM presentation separate:

- The package extracts facts from code and variable names.
- The skill converts facts into stable, readable Chinese lineage descriptions.
- Do not persist intermediate JSON or JSONL files unless the user explicitly asks for an audit artifact.
