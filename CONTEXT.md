# Project Context

## Goal

The project generates variable lineage dictionaries for derived model variables.

For each variable listed in a module-level `dict_*.csv`, the desired result is a readable explanation of:

- which source module produced it
- which indicator category it belongs to
- what time window it uses
- what input fields it depends on
- what filtering, grouping, and aggregation logic it applies
- how the variable is calculated
- a concise Chinese lineage summary

The final output is meant for risk, model, and data analysis users who need variable lineage understanding, not raw code diagnostics.

## Current Architecture

The implementation intentionally has two layers.

### Layer 1: Deterministic Fact Extraction

Implemented in:

```text
variable_dict_extractor.py
variable_dict_tool/
```

This layer parses:

- dictionary CSV rows
- variable names
- Python AST patterns
- assignments, list generation patterns, DataFrame column naming, and wide-table assignment patterns

It outputs factual fields such as source file, source module, source function, time window, input fields, filters, groupby keys, aggregation method, and calculation expression.

### Layer 2: Chinese Lineage Generation

Implemented as the Codex skill:

```text
skills/variable-dictionary-generator/
```

This layer uses the facts CSV as evidence and generates concise Chinese lineage fields.

The LLM layer should only explain and summarize facts. It should not become the source of truth.

## Why Not a Pure Rule Mapping Table

The project avoids relying on a large manual metric template table because that would require constant maintenance across different feature modules.

Instead:

- facts are extracted from code and variable names
- generic prompts translate those facts into readable Chinese
- domain-specific wording can be improved incrementally without changing the extractor contract

## Current Final Schema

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

## Known Decisions

- `source_function` is useful for audit but too technical for final users, so the final output uses `source_function_cn` only.
- `uncertainty_cn` and `llm_confidence` are not part of the final output.
- `time_window_cn` is required in the final output.
- Generated output files should stay local unless they are explicitly requested as fixtures.

## Current Repository Status

The first source commit contains:

- deterministic extractor package
- single-file extractor wrapper
- `variable-dictionary-generator` skill
- ignore rules for generated outputs and caches

