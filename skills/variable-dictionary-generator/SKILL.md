---
name: variable-dictionary-generator
description: Generate Chinese variable lineage dictionaries for derived model variables. Use when the user has dict_*.csv files and corresponding Python feature-engineering code and wants each variable's source module, indicator category, input data, filtering, grouping, calculation method, and readable Chinese lineage summary. Especially useful with the local variable_dict_extractor.py fact extractor.
---

# Variable Lineage

## Core Workflow

Use this skill to produce a readable Chinese variable lineage table from a module-level variable dictionary and its corresponding Python derivation file.

This skill, not the project CLI, owns the LLM step. The project code should only extract deterministic facts. Do not call external LLM APIs from the package CLI.

1. Locate the project's fact extractor.
   - Prefer `variable_dict_extractor.py` in the current workspace.
   - If absent, ask for the extractor path or create facts by inspecting code manually.

2. Run fact extraction first. Prefer writing facts to a temporary or debug path; facts are an audit/debug artifact, not the final delivery.

```bash
python3 variable_dict_extractor.py dict_income.csv code/txn_income_v1_1.py -o /private/tmp/income_facts.csv
```

3. Generate the final Chinese lineage rows with Codex in the skill workflow.
   - Read the facts CSV directly.
   - Process rows in memory-sized chunks when the file is large.
   - Do not write intermediate JSONL batch files.
   - Do not call external OpenAI-compatible APIs from the project code.

4. For each in-memory chunk, use the prompt intent in `references/llm_prompt.md`.
   - The LLM must only use facts provided in the batch.
   - The LLM must output one object per input row.
   - If evidence is insufficient, use conservative wording such as `根据现有事实无法完全确定` inside the relevant explanation field.

5. Write only the final lineage table to the requested output path, usually under `outputs/final/`.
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

Do not persist intermediate JSON or JSONL files unless the user explicitly asks for an audit artifact.

## Quality Checks

After generating the lineage table:

- Verify row count matches the facts CSV.
- Verify every `feature` appears exactly once.
- Spot-check 5-10 rows across different `source_function_cn` values.
- Use conservative wording in rows where the facts are incomplete; do not add separate confidence or uncertainty columns to the final table.

## Notes

- Keep the Python extractor deterministic and separate from the LLM layer.
- Prefer chunks of 20-40 variables when context allows. Smaller chunks improve explanation quality.
- Do not ask the LLM to read the full source file unless a row is ambiguous after fact extraction.
