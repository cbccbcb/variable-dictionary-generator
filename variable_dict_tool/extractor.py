"""Extract deterministic facts for variables listed in dict.csv.

The extractor intentionally stays factual: it records what can be inferred from
dict.csv, variable names, and nearby source code. It does not generate Chinese
business descriptions or rewrite code semantics.
"""

from __future__ import annotations

import ast
import csv
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import pandas as pd


OUTPUT_COLUMNS = [
    "feature",
    "model_vars",
    "default",
    "source_file",
    "source_module",
    "source_function",
    "metric_family",
    "metric_subject",
    "metric_statistic",
    "time_window",
    "time_window_unit",
    "has_time_window",
    "name_prefix",
    "name_tokens",
    "parsed_pattern",
    "raw_pattern",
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

DOMAIN_BY_MODEL_VARS = {
    "model_vars_balance": "balance",
    "model_vars_category": "category",
    "model_vars_expense": "expense",
    "model_vars_income": "income",
    "model_vars_industry": "industry",
    "model_vars_lender": "lender",
    "model_vars_surplus": "surplus",
    "model_vars_worthiness": "worthiness",
}

DOMAIN_SOURCE_HINTS = {
    "balance": ["balance", "eod"],
    "category": ["category", "cate"],
    "expense": ["expense"],
    "income": ["income"],
    "industry": ["industry"],
    "lender": ["lender"],
    "surplus": ["surplus"],
    "worthiness": ["worthiness", "worth"],
}

STAT_TOKENS = [
    "stddev",
    "standard_deviation",
    "median",
    "mean",
    "avg",
    "sum",
    "count",
    "cnt",
    "max",
    "min",
    "std",
    "cv",
    "ratio",
    "share",
    "rate",
    "slope",
    "delta",
    "accel",
    "p50",
    "p90",
    "amt",
    "amount",
    "latest",
    "streak",
    "gap",
    "freq",
]

AGG_HINTS = [
    "sum",
    "count",
    "size",
    "mean",
    "median",
    "max",
    "min",
    "std",
    "nanmean",
    "nanmax",
    "nanmin",
    "percentile",
    "nanpercentile",
    "average",
    "nunique",
    "LinearRegression",
    "_calc_slope",
    "_calc_slope_from_daily",
    "_ols_linear",
    "_safe_div",
]

INPUT_FIELD_CANDIDATES = [
    "user_id",
    "sample_datetime",
    "flowTime",
    "bank_account_id",
    "amount",
    "balance",
    "balance_date",
    "transaction_date",
    "transaction_id",
    "date",
    "dr_cr",
    "category",
    "account_type",
    "third_party",
    "tag_level1",
    "tag_level2",
    "trac_days",
    "trac_diffdays",
    "month_num",
    "competitor",
    "product_type",
]

TXN_CATE_PREPARED_INPUT_FIELDS = [
    "user_id",
    "sample_datetime",
    "flowTime",
    "account_type",
    "bank_account_id",
    "amount",
    "dr_cr",
    "category",
    "transaction_date",
    "trac_days",
]

TXN_CATE_L0_INPUT_FIELDS = [
    "user_id",
    "sample_datetime",
    "account_type",
    "amount",
    "dr_cr",
    "category",
    "transaction_date",
    "trac_days",
]

TXN_CATE_L34_INPUT_FIELDS = [
    "user_id",
    "sample_datetime",
    "account_type",
    "bank_account_id",
    "amount",
    "dr_cr",
    "category",
    "transaction_date",
    "trac_days",
]

TXN_CATE_ALLOWED_ACCOUNT_TYPES_FILTER = (
    "account_type in ['transaction', 'investments', 'savings', 'trading', "
    "'Unlabeled'] or account_type is blank"
)


@dataclass
class SourceCandidate:
    path: Path
    module: str
    class_name: str
    function_name: str
    start_line: int
    end_line: int
    snippet: str
    assignment_context: str
    raw_pattern: str
    literal_prefixes: list[str]
    literal_fragments: list[str]
    input_fields: list[str]
    filter_conditions: list[str]
    groupby_keys: list[str]
    aggregation_methods: list[str]
    calculation_expression: str
    depends_on_features: list[str]


class _SourceVisitor(ast.NodeVisitor):
    def __init__(self, path: Path, lines: list[str]) -> None:
        self.path = path
        self.lines = lines
        self.class_stack: list[str] = []
        self.function_stack: list[ast.AST] = []
        self.candidates: list[SourceCandidate] = []

    def visit_ClassDef(self, node: ast.ClassDef) -> Any:
        self.class_stack.append(node.name)
        self.generic_visit(node)
        self.class_stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> Any:
        self.function_stack.append(node)
        self.generic_visit(node)
        self.function_stack.pop()

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> Any:
        self.visit_FunctionDef(node)

    def visit_Assign(self, node: ast.Assign) -> Any:
        for target in node.targets:
            self._maybe_add_assignment(target, node.value, node)
            self._maybe_add_column_assignment(target, node.value, node)
        self.generic_visit(node)

    def visit_AugAssign(self, node: ast.AugAssign) -> Any:
        self._maybe_add_assignment(node.target, node.value, node)
        self._maybe_add_list_append(node.target, node.value, node)
        self.generic_visit(node)

    def _maybe_add_assignment(
        self, target: ast.AST, value: ast.AST, node: ast.AST
    ) -> None:
        context = _assignment_context(target)
        if not context:
            return
        pattern_text = _pattern_text_from_target(target)
        if "bank_txn" not in pattern_text and "feature_key" not in pattern_text:
            return
        self.candidates.append(self._build_candidate(node, context, pattern_text, value))

    def _maybe_add_list_append(
        self, target: ast.AST, value: ast.AST, node: ast.AST
    ) -> None:
        context = _list_append_context(target)
        if not context:
            return
        pattern_text = _bank_txn_text_from_node(value)
        if not pattern_text:
            return
        self.candidates.append(self._build_candidate(node, context, pattern_text, value))

    def _maybe_add_column_assignment(
        self, target: ast.AST, value: ast.AST, node: ast.AST
    ) -> None:
        context = _column_assignment_context(target)
        if not context:
            return
        pattern_text = _bank_txn_text_from_node(value)
        if not pattern_text:
            return
        self.candidates.append(self._build_candidate(node, context, pattern_text, value))

    def _build_candidate(
        self, node: ast.AST, context: str, pattern_text: str, value: ast.AST
    ) -> SourceCandidate:
        function_node = self.function_stack[-1] if self.function_stack else None
        function_name = getattr(function_node, "name", "<module>")
        start_line = getattr(node, "lineno", 1)
        end_line = getattr(node, "end_lineno", start_line)
        func_start = getattr(function_node, "lineno", start_line)
        func_end = getattr(function_node, "end_lineno", end_line)
        window_start = max(func_start, start_line - 6)
        window_end = min(func_end, end_line + 6)
        snippet = _slice_lines(self.lines, window_start, window_end)
        func_source = _slice_lines(self.lines, func_start, func_end)
        expression = _safe_unparse(value)
        pattern_info = _pattern_info(pattern_text)
        return SourceCandidate(
            path=self.path,
            module=self.path.stem,
            class_name=self.class_stack[-1] if self.class_stack else "",
            function_name=function_name,
            start_line=start_line,
            end_line=end_line,
            snippet=snippet,
            assignment_context=context,
            raw_pattern=pattern_text,
            literal_prefixes=pattern_info["prefixes"],
            literal_fragments=pattern_info["fragments"],
            input_fields=_find_input_fields(func_source),
            filter_conditions=_find_filter_conditions(func_source),
            groupby_keys=_find_groupby_keys(func_source),
            aggregation_methods=_find_aggregation_methods(func_source),
            calculation_expression=expression,
            depends_on_features=_find_depends_on_features(func_source),
        )


def extract_variable_facts(dict_csv_path: str | Path, code_path: str | Path) -> pd.DataFrame:
    """Return a DataFrame with one fact row per variable in dict.csv."""

    dict_df = _read_dict_csv(Path(dict_csv_path))
    code_file = _resolve_single_code_file(Path(code_path))
    source_index = build_source_index([code_file])

    rows: list[dict[str, Any]] = []
    for record in dict_df.to_dict(orient="records"):
        feature = str(record.get("feature", "")).strip()
        model_vars = str(record.get("model_vars", "")).strip()
        parsed = parse_feature_name(feature, model_vars)
        match = match_source_candidate(feature, parsed, source_index)
        row = {
            "feature": feature,
            "model_vars": model_vars,
            "default": record.get("default", ""),
            "source_file": str(code_file),
            "source_module": code_file.stem,
            **parsed,
            **_candidate_to_row(match, code_file=code_file),
        }
        if code_file.stem == "txn_cate":
            row["source_function"] = _infer_txn_cate_source_function(feature)
            row = _apply_txn_cate_domain_facts(row)
        elif code_file.stem == "txn_eod":
            row["source_function"] = _infer_txn_eod_source_function(feature)
        elif code_file.stem == "txn_lender":
            row["source_function"] = _infer_txn_lender_source_function(feature)
        rows.append(_normalize_row(row))

    return pd.DataFrame(rows, columns=OUTPUT_COLUMNS)


def build_source_index(code_files: Iterable[Path]) -> list[SourceCandidate]:
    candidates: list[SourceCandidate] = []
    for path in code_files:
        text = path.read_text(encoding="utf-8-sig")
        lines = text.splitlines()
        try:
            tree = ast.parse(text, filename=str(path))
        except SyntaxError:
            continue
        visitor = _SourceVisitor(path, lines)
        visitor.visit(tree)
        candidates.extend(visitor.candidates)
    return candidates


def parse_feature_name(feature: str, model_vars: str = "") -> dict[str, Any]:
    tokens = [tok for tok in feature.split("_") if tok]
    domain = DOMAIN_BY_MODEL_VARS.get(model_vars, _domain_from_tokens(tokens))
    prefix = _name_prefix(tokens, domain)
    time_value, time_unit = _parse_time_window(feature)
    body_tokens = tokens[len(prefix.split("_")) :] if prefix else tokens
    body_tokens = _remove_time_tokens(body_tokens)
    statistic = _metric_statistic(body_tokens)
    subject = _metric_subject(body_tokens, statistic, domain)
    family = _metric_family(body_tokens, statistic, domain)
    parsed_pattern = _parsed_pattern(domain, subject, statistic, time_value, body_tokens)
    raw_pattern = _raw_pattern_from_feature(feature, time_value, time_unit)
    return {
        "source_module_hint": domain,
        "metric_family": family,
        "metric_subject": subject,
        "metric_statistic": statistic,
        "time_window": time_value if time_value is not None else "",
        "time_window_unit": time_unit or "",
        "has_time_window": bool(time_value is not None),
        "name_prefix": prefix,
        "name_tokens": json.dumps(tokens, ensure_ascii=False),
        "parsed_pattern": parsed_pattern,
        "raw_pattern": raw_pattern,
    }


def match_source_candidate(
    feature: str,
    parsed: dict[str, Any],
    candidates: list[SourceCandidate],
) -> SourceCandidate | None:
    ranked: list[tuple[float, SourceCandidate]] = []
    for candidate in candidates:
        score = _candidate_score(feature, parsed, candidate)
        if score > 0:
            ranked.append((score, candidate))
    if not ranked:
        return None
    ranked.sort(key=lambda item: item[0], reverse=True)
    return ranked[0][1]


def _candidate_score(feature: str, parsed: dict[str, Any], candidate: SourceCandidate) -> float:
    score = 0.0
    score += _expected_function_score(feature, parsed, candidate.function_name)
    if feature in candidate.snippet or feature in candidate.raw_pattern:
        score += 1.0
    prefix = parsed.get("name_prefix")
    if prefix and any(prefix in item for item in candidate.literal_prefixes):
        score += 0.35
    if prefix and prefix in candidate.snippet:
        score += 0.25
    statistic = str(parsed.get("metric_statistic") or "")
    if statistic and statistic in candidate.raw_pattern:
        score += 0.25
    subject = str(parsed.get("metric_subject") or "")
    if subject and subject != "global" and subject in candidate.snippet:
        score += 0.2
    time_window = str(parsed.get("time_window") or "")
    if time_window and ("window" in candidate.raw_pattern or "day" in candidate.raw_pattern or time_window in candidate.snippet):
        score += 0.15
    if _function_name_matches(parsed, candidate.function_name):
        score += 0.3
    return score


def _expected_function_score(
    feature: str, parsed: dict[str, Any], function_name: str
) -> float:
    """Boost source functions that match the variable naming intent."""

    name = function_name.lower()
    tokens = set(str(feature).split("_"))
    statistic = str(parsed.get("metric_statistic") or "")
    family = str(parsed.get("metric_family") or "")
    subject = str(parsed.get("metric_subject") or "")
    has_entity = "3rdparty" in tokens or "category" in tokens

    amount_stats = {"sum", "count", "mean", "median", "max", "min", "std", "cv"}

    if "3rdparty" in tokens:
        scope = "third_party"
        generator_scope = "entity"
    elif "category" in tokens:
        scope = "category"
        generator_scope = "entity"
    else:
        scope = ""
        generator_scope = ""

    if "latest_amount" in statistic or "latest_amount" in feature:
        return 0.8 if "latest_amount" in name else -0.15
    if "growth_rate" in statistic or "growth_rate" in feature:
        return 0.8 if "growth" in name else -0.15
    if "trend_slope" in statistic or "trend_slope" in feature:
        return 0.8 if "trend_slope" in name else -0.15
    if "interval" in statistic or "_interval_" in feature:
        return 0.8 if "interval" in name else -0.15
    if "consumption_rate" in feature or "daily_consumption" in feature:
        return 0.8 if "consumption_rate" in name else -0.15
    if "max_consecutive" in statistic or "max_consecutive" in feature:
        return 0.8 if "consecutive" in name else -0.15
    if "_vs_" in feature:
        return 0.8 if "amount_comparison" in name else -0.15
    if "ratio" in statistic or family == "ratio":
        return 0.8 if "ratio" in name else -0.15

    if statistic in amount_stats:
        if has_entity:
            if "_generate_entity_amount_features" in name:
                return 0.9
            if scope and f"{scope}_amount" in name:
                return 0.6
            if "consecutive" in name or "ratio" in name:
                return -0.25
        if subject == "global":
            return 0.7 if name == "amount_global" else -0.05
        return 0.7 if name == "amount_by_type" else -0.05

    return 0.0


def _candidate_to_row(
    candidate: SourceCandidate | None,
    code_file: Path | None = None,
) -> dict[str, Any]:
    if candidate is None:
        source_file = str(code_file) if code_file else ""
        source_module = code_file.stem if code_file else ""
        return {
            "source_file": source_file,
            "source_module": source_module,
            "source_function": "",
            "input_fields": "",
            "filter_conditions": "",
            "groupby_keys": "",
            "aggregation_method": "",
            "calculation_expression": "",
            "depends_on_features": "",
            "assignment_context": "",
            "match_status": "unmatched",
            "match_confidence": 0.0,
        }
    return {
        "source_file": str(candidate.path),
        "source_module": candidate.module,
        "source_function": (
            f"{candidate.class_name}.{candidate.function_name}"
            if candidate.class_name
            else candidate.function_name
        ),
        "input_fields": _json_list(candidate.input_fields),
        "filter_conditions": _json_list(candidate.filter_conditions),
        "groupby_keys": _json_list(candidate.groupby_keys),
        "aggregation_method": _json_list(candidate.aggregation_methods),
        "calculation_expression": candidate.calculation_expression,
        "depends_on_features": _json_list(candidate.depends_on_features),
        "assignment_context": candidate.assignment_context,
        "match_status": "matched",
        "match_confidence": 0.75,
    }


def _read_dict_csv(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, encoding="utf-8-sig")
    if "feature" not in df.columns:
        raise ValueError("dict.csv must contain a 'feature' column.")
    if "model_vars" not in df.columns:
        df["model_vars"] = ""
    if "default" not in df.columns:
        df["default"] = ""
    return df


def _resolve_single_code_file(path: Path) -> Path:
    if not path.is_file():
        raise FileNotFoundError(f"Code path must be a Python file: {path}")
    if path.suffix != ".py":
        raise ValueError(f"Code path must be a .py file: {path}")
    return path


def _assignment_context(target: ast.AST) -> str:
    if isinstance(target, ast.Subscript):
        base = _safe_unparse(target.value)
        if base in {
            "features",
            "self.features",
            "variables",
            "self.variables",
            "f",
            "out",
            "M",
            "new_df",
            "cat_cd_cnt",
            "cat_cnt",
            "cat_amt_total",
            "cat_amt_credit",
            "cat_amt_debit",
        }:
            return f"{base}[...] = ..."
    if isinstance(target, ast.Name) and target.id in {"feature_key", "varname"}:
        return f"{target.id} = ..."
    return ""


def _list_append_context(target: ast.AST) -> str:
    if isinstance(target, ast.Name) and target.id in {"out", "cols_needed"}:
        return f"{target.id} += [...]"
    if isinstance(target, ast.Subscript):
        base = _safe_unparse(target.value)
        if base in {"M", "out"}:
            return f"{base}[...] += [...]"
    return ""


def _column_assignment_context(target: ast.AST) -> str:
    if isinstance(target, ast.Attribute) and target.attr == "columns":
        return f"{_safe_unparse(target.value)}.columns = ..."
    return ""


def _pattern_text_from_target(target: ast.AST) -> str:
    if isinstance(target, ast.Subscript):
        return _safe_unparse(target.slice)
    return _safe_unparse(target)


def _bank_txn_text_from_node(node: ast.AST) -> str:
    patterns: list[str] = []
    for child in ast.walk(node):
        if isinstance(child, ast.Constant) and isinstance(child.value, str):
            if "bank_txn" in child.value:
                patterns.append(child.value)
        elif isinstance(child, ast.JoinedStr):
            text = _safe_unparse(child)
            if "bank_txn" in text:
                patterns.append(text)
    return " | ".join(_dedupe(patterns))


def _safe_unparse(node: ast.AST) -> str:
    try:
        return ast.unparse(node)
    except Exception:
        return ""


def _slice_lines(lines: list[str], start: int, end: int) -> str:
    start = max(1, start)
    end = max(start, end)
    return "\n".join(lines[start - 1 : end]).strip()


def _pattern_info(pattern_text: str) -> dict[str, list[str]]:
    fragments = re.findall(r"bank_txn_[A-Za-z0-9_{}]+", pattern_text)
    prefixes = []
    for fragment in fragments:
        clean = fragment.split("{", 1)[0].rstrip("_")
        parts = clean.split("_")
        if len(parts) >= 3:
            prefixes.append("_".join(parts[:3]))
    return {
        "fragments": sorted(set(fragments)),
        "prefixes": sorted(set(prefixes)),
    }


def _find_input_fields(source: str) -> list[str]:
    found = []
    for field in INPUT_FIELD_CANDIDATES:
        patterns = [
            rf"\[['\"]{re.escape(field)}['\"]\]",
            rf"\.({re.escape(field)})\b",
            rf"\b{re.escape(field)}\b",
        ]
        if any(re.search(pattern, source) for pattern in patterns):
            found.append(field)
    return found


def _find_filter_conditions(source: str) -> list[str]:
    conditions: list[str] = []
    for line in source.splitlines():
        stripped = line.strip()
        if any(token in stripped for token in [".loc[", "==", "!=", ".isin(", "<=", ">=", "<", ">"]):
            if any(field in stripped for field in INPUT_FIELD_CANDIDATES):
                conditions.append(stripped[:300])
    return _dedupe(conditions)[:20]


def _find_groupby_keys(source: str) -> list[str]:
    keys: list[str] = []
    for match in re.finditer(r"groupby\((.*?)\)", source, flags=re.S):
        text = match.group(1)
        keys.extend(re.findall(r"['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]", text))
    return _dedupe(keys)


def _find_aggregation_methods(source: str) -> list[str]:
    found = []
    for hint in AGG_HINTS:
        if re.search(rf"\b{re.escape(hint)}\b|\.{re.escape(hint)}\(", source):
            found.append(hint)
    return _dedupe(found)


def _find_depends_on_features(source: str) -> list[str]:
    candidates = re.findall(r"['\"](bank_txn_[A-Za-z0-9_]+)['\"]", source)
    return _dedupe(candidates)[:100]


def _domain_from_tokens(tokens: list[str]) -> str:
    if len(tokens) >= 3 and tokens[:2] == ["bank", "txn"]:
        return tokens[2]
    return ""


def _name_prefix(tokens: list[str], domain: str) -> str:
    if len(tokens) >= 3 and tokens[:2] == ["bank", "txn"]:
        return "_".join(tokens[:3])
    if domain:
        return f"bank_txn_{domain}"
    return ""


def _parse_time_window(feature: str) -> tuple[int | None, str | None]:
    match = re.search(r"(?:^|_)(?:l)?(\d+)([dm])(?:_|$)", feature)
    if not match:
        return None, None
    return int(match.group(1)), match.group(2)


def _remove_time_tokens(tokens: list[str]) -> list[str]:
    return [tok for tok in tokens if not re.fullmatch(r"l?\d+[dm]", tok)]


def _metric_statistic(tokens: list[str]) -> str:
    joined = "_".join(tokens)
    compound_patterns = [
        ("growth_rate_max", "growth_rate_max"),
        ("growth_rate_min", "growth_rate_min"),
        ("trend_slope", "trend_slope"),
        ("latest_amount", "latest_amount"),
        ("max_ratio", "max_ratio"),
        ("min_ratio", "min_ratio"),
        ("avg_ticket", "avg_ticket"),
        ("burn_rate", "burn_rate"),
        ("saving_rate", "saving_rate"),
        ("income_share", "income_share"),
        ("debit_share", "debit_share"),
        ("active_days", "active_days"),
        ("max_consecutive_months", "max_consecutive_months"),
        ("max_consecutive_days", "max_consecutive_days"),
        ("interval_gap_30_count", "interval_gap_30_count"),
    ]
    for needle, value in compound_patterns:
        if needle in joined:
            return value
    for token in reversed(tokens):
        if token in STAT_TOKENS:
            return token
    return ""


def _metric_subject(tokens: list[str], statistic: str, domain: str) -> str:
    stop = set(STAT_TOKENS) | {"daily", "fortnightly", "3rdparty", "category", "cluster"}
    if statistic:
        stop.update(statistic.split("_"))
    subject_tokens = [tok for tok in tokens if tok not in stop]
    if subject_tokens and subject_tokens[0] == domain:
        subject_tokens = subject_tokens[1:]
    return "_".join(subject_tokens) if subject_tokens else "global"


def _metric_family(tokens: list[str], statistic: str, domain: str) -> str:
    joined = "_".join(tokens)
    if "3rdparty" in tokens:
        return "third_party"
    if "category" in tokens:
        return "category"
    if "cluster" in tokens:
        return "cluster"
    if "ratio" in statistic or "share" in statistic or statistic in {"rate", "burn_rate", "saving_rate"}:
        return "ratio"
    if "trend" in statistic or "slope" in statistic:
        return "trend"
    if "interval" in statistic or "gap" in statistic:
        return "interval"
    if "growth" in statistic or "delta" in statistic or "accel" in statistic:
        return "growth"
    if "streak" in statistic or "consecutive" in statistic:
        return "streak"
    if any(tok in joined for tok in ["amount", "amt", "sum", "mean", "median", "max", "min", "std", "cv"]):
        return "amount"
    if statistic in {"count", "cnt"}:
        return "count"
    return domain or ""


def _parsed_pattern(
    domain: str,
    subject: str,
    statistic: str,
    time_value: int | None,
    tokens: list[str],
) -> str:
    parts = [p for p in [domain, subject, statistic] if p]
    if time_value is not None:
        parts.append("window")
    if "3rdparty" in tokens:
        parts.append("third_party")
    if "category" in tokens:
        parts.append("category")
    if "cluster" in tokens:
        parts.append("cluster")
    return "_".join(parts)


def _raw_pattern_from_feature(feature: str, time_value: int | None, time_unit: str | None) -> str:
    pattern = re.escape(feature)
    if time_value is not None and time_unit:
        pattern = pattern.replace(re.escape(f"_{time_value}{time_unit}"), rf"_<window>{time_unit}")
        pattern = pattern.replace(re.escape(f"_l{time_value}{time_unit}"), rf"_l<window>{time_unit}")
    return pattern


def _domain_matches_source(domain: str, candidate: SourceCandidate) -> bool:
    hints = DOMAIN_SOURCE_HINTS.get(domain, [domain])
    source_text = f"{candidate.module} {candidate.path.name} {candidate.raw_pattern}".lower()
    return any(hint.lower() in source_text for hint in hints)


def _function_name_matches(parsed: dict[str, Any], function_name: str) -> bool:
    family = str(parsed.get("metric_family") or "")
    statistic = str(parsed.get("metric_statistic") or "")
    subject = str(parsed.get("metric_subject") or "")
    name = function_name.lower()
    return any(
        item and item in name
        for item in [family, statistic, subject, statistic.replace("_", "")]
    )


def _json_list(values: list[str]) -> str:
    return json.dumps(_dedupe([str(v) for v in values if str(v)]), ensure_ascii=False)


def _dedupe(values: Iterable[str]) -> list[str]:
    out: list[str] = []
    seen = set()
    for value in values:
        if value not in seen:
            seen.add(value)
            out.append(value)
    return out


def _normalize_row(row: dict[str, Any]) -> dict[str, Any]:
    row.pop("source_module_hint", None)
    if row.get("match_status") == "matched":
        row["match_confidence"] = _confidence(row)
    elif row.get("source_module") or row.get("source_file"):
        row["match_status"] = "partial"
    for key in OUTPUT_COLUMNS:
        row.setdefault(key, "")
    return row


def _confidence(row: dict[str, Any]) -> float:
    confidence = 0.45
    if row.get("source_file"):
        confidence += 0.15
    if row.get("source_function"):
        confidence += 0.1
    if row.get("code_snippet") and row.get("name_prefix") in row.get("code_snippet"):
        confidence += 0.1
    if row.get("metric_statistic") and row.get("metric_statistic") in row.get("code_snippet", ""):
        confidence += 0.1
    if row.get("input_fields") not in {"", "[]"}:
        confidence += 0.05
    if row.get("aggregation_method") not in {"", "[]"}:
        confidence += 0.05
    return round(min(confidence, 0.95), 2)


def _infer_txn_cate_source_function(feature: str) -> str:
    name = feature.lower()
    if any(
        needle in name
        for needle in [
            "_global_cnt",
            "_global_credit_cnt",
            "_global_debit_cnt",
            "_global_amt",
            "_global_credit_amt",
            "_global_debit_amt",
            "_cnt_",
            "_credit_cnt_",
            "_debit_cnt_",
            "_amt_",
            "_credit_amt_",
            "_debit_amt_",
        ]
    ):
        return "_agg_l0_vectorized"
    if any(
        needle in name
        for needle in [
            "active_days",
            "txn_freq_per_active_day",
            "weekend_share",
            "inter_txn_gap",
            "income_dom_std",
            "income_gap_mean",
            "income_gap_std",
            "rent_after_wage_lag",
            "pos_net_streak_days",
            "neg_net_streak_days",
        ]
    ):
        return "_agg_l34"
    if any(
        needle in name
        for needle in [
            "_share_",
            "_avg_ticket_",
            "_share_delta_",
            "_share_accel_",
            "_income_share_",
            "_debit_share_",
            "_burn_rate_",
            "_saving_rate_",
        ]
    ):
        return "post_derive"
    return "compute_bank_features"


def _apply_txn_cate_domain_facts(row: dict[str, Any]) -> dict[str, Any]:
    source_function = str(row.get("source_function") or "")
    if source_function == "_agg_l0_vectorized":
        return _apply_txn_cate_l0_facts(row)
    if source_function == "_agg_l34":
        return _apply_txn_cate_l34_facts(row)
    if source_function == "post_derive":
        return _apply_txn_cate_post_derive_facts(row)
    if source_function == "compute_bank_features":
        return _merge_row_facts(
            row,
            input_fields=TXN_CATE_PREPARED_INPUT_FIELDS,
            filter_conditions=[TXN_CATE_ALLOWED_ACCOUNT_TYPES_FILTER],
            groupby_keys=["user_id", "sample_datetime"],
            aggregation_method=["orchestration"],
            calculation_expression="compute_bank_features orchestrates _prepare, _agg_l0_vectorized, _agg_l34, and post_derive.",
            depends_on_features=[],
        )
    return row


def _apply_txn_cate_l0_facts(row: dict[str, Any]) -> dict[str, Any]:
    feature = str(row.get("feature") or "")
    statistic = str(row.get("metric_statistic") or "")
    filters = [TXN_CATE_ALLOWED_ACCOUNT_TYPES_FILTER]
    if row.get("has_time_window"):
        filters.append(f"trac_days <= {row.get('time_window')}{row.get('time_window_unit')}")
    if "_credit_" in feature or feature.endswith("_credit_cnt") or feature.endswith("_credit_amt"):
        filters.append("dr_cr == 'credit'")
    if "_debit_" in feature or feature.endswith("_debit_cnt") or feature.endswith("_debit_amt"):
        filters.append("dr_cr == 'debit'")

    groupby_keys = ["user_id", "sample_datetime"]
    if str(row.get("metric_subject") or "") != "global":
        groupby_keys.append("category")
    if "_credit_" in feature or "_debit_" in feature:
        groupby_keys.append("dr_cr")

    aggregation_method = _txn_cate_l0_aggregation_methods(statistic, feature)
    return _merge_row_facts(
        row,
        input_fields=TXN_CATE_L0_INPUT_FIELDS,
        filter_conditions=filters,
        groupby_keys=groupby_keys,
        aggregation_method=aggregation_method,
        calculation_expression=_txn_cate_l0_expression(row),
        depends_on_features=[],
        assignment_context="domain_rule:txn_cate._agg_l0_vectorized",
    )


def _apply_txn_cate_l34_facts(row: dict[str, Any]) -> dict[str, Any]:
    feature = str(row.get("feature") or "")
    filters = [TXN_CATE_ALLOWED_ACCOUNT_TYPES_FILTER]
    if row.get("has_time_window"):
        filters.append(f"trac_days <= {row.get('time_window')}{row.get('time_window_unit')}")
    if "income_" in feature:
        filters.append("category == 'Wages' for income periodicity calculations")
    if "rent_after_wage" in feature:
        filters.append("category in ['Wages', 'Rent'] for wage-to-rent lag calculations")

    return _merge_row_facts(
        row,
        input_fields=TXN_CATE_L34_INPUT_FIELDS,
        filter_conditions=filters,
        groupby_keys=["user_id", "sample_datetime", "bank_account_id", "_txn_date"],
        aggregation_method=_txn_cate_l34_aggregation_methods(feature),
        calculation_expression=_txn_cate_l34_expression(row),
        depends_on_features=[],
        assignment_context="domain_rule:txn_cate._agg_l34",
    )


def _apply_txn_cate_post_derive_facts(row: dict[str, Any]) -> dict[str, Any]:
    deps = _txn_cate_post_derive_dependencies(str(row.get("feature") or ""))
    return _merge_row_facts(
        row,
        input_fields=deps,
        filter_conditions=[],
        groupby_keys=["user_id", "sample_datetime"],
        aggregation_method=["safe_div", "arithmetic"],
        calculation_expression=_txn_cate_post_derive_expression(row, deps),
        depends_on_features=deps,
        assignment_context="domain_rule:txn_cate.post_derive",
    )


def _merge_row_facts(
    row: dict[str, Any],
    *,
    input_fields: list[str],
    filter_conditions: list[str],
    groupby_keys: list[str],
    aggregation_method: list[str],
    calculation_expression: str,
    depends_on_features: list[str],
    assignment_context: str | None = None,
) -> dict[str, Any]:
    row["input_fields"] = _json_list(list(input_fields))
    row["filter_conditions"] = _json_list(list(filter_conditions))
    row["groupby_keys"] = _json_list(list(groupby_keys))
    row["aggregation_method"] = _json_list(list(aggregation_method))
    row["depends_on_features"] = _json_list(list(depends_on_features))
    if calculation_expression:
        row["calculation_expression"] = calculation_expression
    if assignment_context:
        row["assignment_context"] = assignment_context
    if row.get("match_status") in {"", "unmatched"}:
        row["match_status"] = "matched"
    return row


def _txn_cate_l0_aggregation_methods(statistic: str, feature: str) -> list[str]:
    if statistic in {"cnt", "count"}:
        return ["size"] if "_credit_" not in feature and "_debit_" not in feature else ["size", "sum"]
    if statistic in {"amt", "amount", "sum"}:
        return ["sum"]
    return ["size", "sum"]


def _txn_cate_l0_expression(row: dict[str, Any]) -> str:
    feature = str(row.get("feature") or "")
    subject = str(row.get("metric_subject") or "global")
    statistic = str(row.get("metric_statistic") or "")
    subject_part = "all transactions" if subject == "global" else f"category == {subject}"
    window_part = (
        f" within trac_days <= {row.get('time_window')}{row.get('time_window_unit')}"
        if row.get("has_time_window")
        else ""
    )
    if statistic in {"cnt", "count"}:
        direction = _txn_cate_direction_filter(feature)
        return f"count rows for {subject_part}{direction}{window_part}"
    if statistic in {"amt", "amount", "sum"}:
        direction = _txn_cate_direction_filter(feature)
        amount_field = "_amt_debit_abs" if "_debit_" in feature else "_amt_total"
        return f"sum {amount_field} for {subject_part}{direction}{window_part}"
    return f"aggregate prepared transaction rows for {subject_part}{window_part}"


def _txn_cate_direction_filter(feature: str) -> str:
    if "_credit_" in feature or feature.endswith("_credit_cnt") or feature.endswith("_credit_amt"):
        return " and dr_cr == 'credit'"
    if "_debit_" in feature or feature.endswith("_debit_cnt") or feature.endswith("_debit_amt"):
        return " and dr_cr == 'debit'"
    return ""


def _txn_cate_l34_aggregation_methods(feature: str) -> list[str]:
    if "active_days" in feature:
        return ["nunique"]
    if "txn_freq_per_active_day" in feature:
        return ["size", "nunique", "safe_div"]
    if "weekend_share" in feature:
        return ["mean", "safe_div"]
    if "inter_txn_gap" in feature or "rent_after_wage_lag" in feature:
        return ["diff", "percentile"]
    if "income_dom_std" in feature or "income_gap_std" in feature:
        return ["std", "average"]
    if "income_gap_mean" in feature:
        return ["diff", "mean", "average"]
    if "streak_days" in feature:
        return ["longest_streak"]
    return ["groupby", "arithmetic"]


def _txn_cate_l34_expression(row: dict[str, Any]) -> str:
    feature = str(row.get("feature") or "")
    window_part = (
        f"trac_days <= {row.get('time_window')}{row.get('time_window_unit')}"
        if row.get("has_time_window")
        else "all prepared rows"
    )
    if "active_days" in feature:
        return f"count distinct _txn_date values per user/sample over {window_part}"
    if "txn_freq_per_active_day" in feature:
        return f"divide transaction count by active day count over {window_part}"
    if "weekend_share" in feature:
        return f"calculate share of transactions where _txn_date weekday is Saturday or Sunday over {window_part}"
    if "inter_txn_gap" in feature:
        return f"sort account-level _txn_date values, diff adjacent dates, then take requested percentile over {window_part}"
    if "income_dom_std" in feature:
        return f"filter Wages transactions, compute day-of-month standard deviation over {window_part}"
    if "income_gap_mean" in feature or "income_gap_std" in feature:
        return f"filter Wages transactions, diff adjacent income dates, then aggregate gaps over {window_part}"
    if "rent_after_wage_lag" in feature:
        return f"compare Rent dates against prior Wages dates and take requested lag percentile over {window_part}"
    if "pos_net_streak_days" in feature:
        return f"calculate longest consecutive days with positive daily net amount over {window_part}"
    if "neg_net_streak_days" in feature:
        return f"calculate longest consecutive days with negative daily net amount over {window_part}"
    return f"calculate transaction category behavior features over {window_part}"


def _txn_cate_post_derive_dependencies(feature: str) -> list[str]:
    window = _window_suffix(feature)
    if not window:
        return _txn_cate_momentum_dependencies(feature)

    if "_global_income_share_" in feature:
        return [
            f"bank_txn_category_global_credit_amt_{window}",
            f"bank_txn_category_global_amt_{window}",
        ]
    if "_global_debit_share_" in feature:
        return [
            f"bank_txn_category_global_debit_amt_{window}",
            f"bank_txn_category_global_amt_{window}",
        ]
    if "_global_burn_rate_" in feature:
        return [
            f"bank_txn_category_global_debit_amt_{window}",
            f"bank_txn_category_global_credit_amt_{window}",
        ]
    if "_global_saving_rate_" in feature:
        return [
            f"bank_txn_category_global_credit_amt_{window}",
            f"bank_txn_category_global_debit_amt_{window}",
        ]
    if "_global_income_avg_ticket_" in feature:
        return [
            f"bank_txn_category_global_credit_amt_{window}",
            f"bank_txn_category_global_credit_cnt_{window}",
        ]
    if "_global_expense_avg_ticket_" in feature:
        return [
            f"bank_txn_category_global_debit_amt_{window}",
            f"bank_txn_category_global_debit_cnt_{window}",
        ]

    subject = _post_derive_subject_from_feature(feature)
    if "_avg_ticket_" in feature and subject:
        return [
            f"bank_txn_category_{subject}_amt_{window}",
            f"bank_txn_category_{subject}_cnt_{window}",
        ]
    if "_share_" in feature and subject:
        if feature.startswith("bank_txn_category_cluster_"):
            return [
                f"bank_txn_category_*_amt_{window}",
                f"bank_txn_category_global_amt_{window}",
                f"bank_txn_category_global_credit_amt_{window}",
                f"bank_txn_category_global_debit_amt_{window}",
            ]
        denom = "credit_amt" if subject == "wages" else "debit_amt"
        return [
            f"bank_txn_category_{subject}_amt_{window}",
            f"bank_txn_category_global_{denom}_{window}",
        ]
    return []


def _txn_cate_momentum_dependencies(feature: str) -> list[str]:
    match = re.search(r"bank_txn_category_cluster_(.+)_share_delta_(\d+)v(\d+)$", feature)
    if match:
        subject, w1, w2 = match.groups()
        return [
            f"bank_txn_category_cluster_{subject}_share_{w1}d",
            f"bank_txn_category_cluster_{subject}_share_{w2}d",
        ]
    match = re.search(r"bank_txn_category_cluster_(.+)_share_accel_(\d+)_(\d+)_(\d+)$", feature)
    if match:
        subject, w1, w2, w3 = match.groups()
        return [
            f"bank_txn_category_cluster_{subject}_share_{w1}d",
            f"bank_txn_category_cluster_{subject}_share_{w2}d",
            f"bank_txn_category_cluster_{subject}_share_{w3}d",
        ]
    return []


def _txn_cate_post_derive_expression(row: dict[str, Any], deps: list[str]) -> str:
    feature = str(row.get("feature") or "")
    if "_share_delta_" in feature and len(deps) >= 2:
        return f"{deps[0]} - {deps[1]}"
    if "_share_accel_" in feature and len(deps) >= 3:
        return f"({deps[0]} - {deps[1]}) - ({deps[1]} - {deps[2]})"
    if "_avg_ticket_" in feature and len(deps) >= 2:
        return f"safe_div({deps[0]}, max(1, {deps[1]}))"
    if "_share_" in feature and len(deps) >= 2:
        return f"safe_div({deps[0]}, denominator derived from {', '.join(deps[1:])})"
    if "_burn_rate_" in feature and len(deps) >= 2:
        return f"safe_div({deps[0]}, {deps[1]})"
    if "_saving_rate_" in feature and len(deps) >= 2:
        return f"safe_div({deps[0]} - {deps[1]}, max(1, {deps[0]}))"
    return "post_derive calculates category ratios, tickets, momentum, or global structure from bank_txn_category_* base features."


def _window_suffix(feature: str) -> str:
    match = re.search(r"_(\d+[dm])$", feature)
    return match.group(1) if match else ""


def _post_derive_subject_from_feature(feature: str) -> str:
    match = re.search(r"bank_txn_category_cluster_(.+?)_(?:share|avg_ticket)_\d+[dm]$", feature)
    if match:
        return f"cluster_{match.group(1)}"
    match = re.search(r"bank_txn_category_(.+?)_(?:share|avg_ticket)_\d+[dm]$", feature)
    if match:
        return match.group(1)
    return ""


def _infer_txn_eod_source_function(feature: str) -> str:
    name = feature.lower()
    series_needles = [
        "anomaly_days",
        "fluctuation_anomaly_days",
        "streak_inc",
        "streak_dec",
        "rate_inc",
        "rate_dec",
        "dev_from_hist_mean",
        "unchanged_days",
        "debit_big_ratio",
        "credit_big_ratio",
        "debit_after_big_avg_drop",
    ]
    if any(needle in name for needle in series_needles):
        return "_build_balance_series_features"

    aggregate_needles = [
        "_max_",
        "_min_",
        "_mean_",
        "_std_",
        "_sum_",
        "_days_",
        "_freq_",
        "_ratio_",
        "_cv_",
        "_concentration_",
        "_fortnight_",
        "global_balance_to_debit_ratio",
        "slope",
        "extreme_ratio",
        "corr",
        "autocorr",
        "quad_curvature",
        "monotonicity",
        "volatility",
        "max_drawdown",
        "skewness",
        "kurtosis",
        "hurst",
        "ols_",
        "poly2_",
        "ridge1_",
        "theilsen",
        "ar1_",
        "ewma_",
        "kmeans",
        "pca",
        "kgram",
        "sign_change",
        "positive_return",
        "below_avg",
        "pct_change",
        "snapshot",
        "gini",
        "entropy",
        "top1_share",
        "gap_",
        "tail_ratio",
        "savings_rate",
        "net_burn_per_day",
        "coverage_ratio",
    ]
    if any(needle in name for needle in aggregate_needles):
        return "agg_for_windows"

    return "compute_balance_timeseries_features"


def _infer_txn_lender_source_function(feature: str) -> str:
    name = feature.lower()
    prefix = "repay" if "_repay_" in name else "disburse" if "_disburse_" in name else ""

    if "_competitor_" in name:
        if prefix == "repay":
            return "TxnListSampleVar.calc_vars_repay_competitor_stat"
        if prefix == "disburse":
            return "TxnListSampleVar.calc_vars_disburse_competitor_stat"
        return "TxnListSampleVar._calc_competitor_stat"

    if "_single_" in name or name.endswith("_single_count_max") or name.endswith("_single_amount_max"):
        if prefix == "repay":
            return "TxnListSampleVar.calc_vars_repay_single_stat"
        if prefix == "disburse":
            return "TxnListSampleVar.calc_vars_disburse_single_stat"
        return "TxnListSampleVar._calc_single_stat"

    if "_jgs" in name:
        is_summary = re.search(r"bank_txn_lender_(repay|disburse)_jgs(?:_l\d+d)?$", name) is not None
        if is_summary:
            if prefix == "repay":
                return "TxnListSampleVar.calc_vars_summary_repay_jgs_stat"
            if prefix == "disburse":
                return "TxnListSampleVar.calc_vars_summary_disburse_jgs_stat"
            return "TxnListSampleVar._calc_summary_jgs_stat"
        if prefix == "repay":
            return "TxnListSampleVar.calc_vars_repay_jgs_stat"
        if prefix == "disburse":
            return "TxnListSampleVar.calc_vars_disburse_jgs_stat"
        return "TxnListSampleVar._calc_jgs_stat"

    is_summary_amount = re.search(
        r"bank_txn_lender_(repay|disburse)_amount_(sum|avg|count|min|max)(?:_l\d+d)?$",
        name,
    ) is not None
    if is_summary_amount:
        if prefix == "repay":
            return "TxnListSampleVar.calc_vars_summary_repay_stat"
        if prefix == "disburse":
            return "TxnListSampleVar.calc_vars_summary_disburse_stat"
        return "TxnListSampleVar._calc_summary_stat"

    if prefix == "repay":
        return "TxnListSampleVar.calc_vars_repay_stat"
    if prefix == "disburse":
        return "TxnListSampleVar.calc_vars_disburse_stat"
    return "TxnListSampleVar"


def write_variable_facts_csv(
    dict_csv_path: str | Path,
    code_path: str | Path,
    output_path: str | Path,
) -> Path:
    """Convenience wrapper that writes the extracted facts to CSV."""

    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    df = extract_variable_facts(dict_csv_path, code_path)
    df.to_csv(output, index=False, encoding="utf-8-sig", quoting=csv.QUOTE_MINIMAL)
    return output
