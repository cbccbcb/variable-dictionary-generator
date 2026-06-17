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

COMPACT_LINEAGE_COLUMNS = [
    "feature",
    "model_vars",
    "metric_domain",
    "source_file",
    "source_module",
    "source_function",
    "source_function_role",
    "metric_family",
    "metric_subject",
    "time_window",
    "time_window_unit",
    "input_fields_cn",
    "filter_logic_cn",
    "groupby_logic_cn",
    "operation_type",
    "calculation_logic_cn",
    "processing_steps_cn",
    "lineage_summary_cn",
    "evidence_level",
    "readable_confidence",
    "warnings",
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

FIELD_CN = {
    "user_id": "用户ID",
    "sample_datetime": "样本时间",
    "flowTime": "样本时间",
    "bank_account_id": "账户ID",
    "amount": "交易金额",
    "balance": "账户余额",
    "balance_date": "余额日期",
    "transaction_date": "交易日期",
    "transaction_id": "交易ID",
    "date": "日期",
    "dr_cr": "借贷方向",
    "category": "交易类别",
    "account_type": "账户类型",
    "third_party": "交易对手",
    "tag_level1": "一级交易标签",
    "tag_level2": "二级交易标签",
    "trac_days": "距样本日天数",
    "trac_diffdays": "距样本日天数",
    "month_num": "月份序号",
    "competitor": "借贷机构",
    "product_type": "借贷产品类型",
}

DOMAIN_CN = {
    "balance": "余额",
    "category": "交易分类",
    "expense": "支出",
    "income": "收入",
    "industry": "行业",
    "lender": "借贷",
    "surplus": "结余",
    "worthiness": "资质评估",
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


def enhance_lineage(facts_df: pd.DataFrame) -> pd.DataFrame:
    df = facts_df.copy()
    df["metric_domain"] = df.apply(_lineage_metric_domain, axis=1)
    df["source_function_role"] = df["source_function"].apply(_infer_source_function_role_cn)
    df["input_fields_cn"] = df["input_fields"].apply(_translate_field_list)
    df["filter_logic_cn"] = df["filter_conditions"].apply(_translate_filter_logic)
    df["groupby_logic_cn"] = df["groupby_keys"].apply(_translate_groupby_logic)
    df["operation_type"] = df.apply(_infer_operation_type, axis=1)
    df["calculation_logic_cn"] = df.apply(_build_calculation_logic_cn, axis=1)
    df["dependency_logic_cn"] = df["depends_on_features"].apply(_build_dependency_logic_cn)
    df["processing_steps_cn"] = df.apply(_build_processing_steps_cn, axis=1)
    df["lineage_summary_cn"] = df.apply(_build_lineage_summary_cn, axis=1)
    df["evidence_level"] = df.apply(_infer_evidence_level, axis=1)
    df["readable_confidence"] = df.apply(_readable_confidence, axis=1)
    df["warnings"] = df.apply(_lineage_warnings, axis=1)
    return df


def write_variable_lineage_csv(
    dict_csv_path: str | Path,
    code_path: str | Path,
    facts_output_path: str | Path,
    lineage_output_path: str | Path,
    compact: bool = False,
) -> tuple[Path, Path]:
    facts_output = Path(facts_output_path)
    lineage_output = Path(lineage_output_path)
    facts_output.parent.mkdir(parents=True, exist_ok=True)
    lineage_output.parent.mkdir(parents=True, exist_ok=True)
    facts_df = extract_variable_facts(dict_csv_path, code_path)
    facts_df.to_csv(facts_output, index=False, encoding="utf-8-sig", quoting=csv.QUOTE_MINIMAL)
    lineage_df = enhance_lineage(facts_df)
    if compact:
        cols = [col for col in COMPACT_LINEAGE_COLUMNS if col in lineage_df.columns]
        lineage_df = lineage_df.loc[:, cols]
    lineage_df.to_csv(lineage_output, index=False, encoding="utf-8-sig", quoting=csv.QUOTE_MINIMAL)
    return facts_output, lineage_output


def _parse_json_list_cell(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, float) and pd.isna(value):
        return []
    if isinstance(value, list):
        return [str(v) for v in value if str(v)]
    text = str(value).strip()
    if not text or text in {"nan", "None", "[]"}:
        return []
    try:
        parsed = json.loads(text)
        if isinstance(parsed, list):
            return [str(v) for v in parsed if str(v)]
    except Exception:
        pass
    return [text]


def _lineage_metric_domain(row: pd.Series) -> str:
    model_domain = DOMAIN_BY_MODEL_VARS.get(str(row.get("model_vars", "")), "")
    if model_domain:
        return model_domain
    prefix = str(row.get("name_prefix", ""))
    return prefix.replace("bank_txn_", "") if prefix.startswith("bank_txn_") else ""


def _infer_source_function_role_cn(source_function: Any) -> str:
    name = str(source_function or "").lower()
    if not name:
        return "未知函数角色"
    if "clean" in name or "prepare" in name or "transform" in name or "build_balance_series" in name:
        return "明细预处理与基础派生"
    if "agg_for_windows" in name or "window" in name:
        return "时间窗口聚合"
    if "post_derive" in name:
        return "二次派生计算"
    if "compute_" in name or "generate_all" in name:
        return "总入口编排"
    if "amount_comparison" in name or "_vs_" in name:
        return "跨窗口对比计算"
    if "amount" in name:
        return "金额统计"
    if "ratio" in name or "share" in name:
        return "比例或占比计算"
    if "trend" in name or "slope" in name:
        return "趋势计算"
    if "interval" in name or "gap" in name:
        return "间隔或节奏计算"
    if "growth" in name:
        return "增长变化计算"
    if "consecutive" in name or "streak" in name:
        return "连续性计算"
    if "jgs" in name or "competitor" in name:
        return "机构维度统计"
    return "变量计算"


def _translate_field_list(value: Any) -> str:
    fields = _parse_json_list_cell(value)
    if not fields:
        return ""
    return "、".join(f"{FIELD_CN.get(field, field)}({field})" for field in fields)


def _translate_filter_logic(value: Any) -> str:
    filters = _parse_json_list_cell(value)
    if not filters:
        return "未抽取到显式筛选条件"
    short = "；".join(filters[:3])
    suffix = "等" if len(filters) > 3 else ""
    return f"应用来源函数中的筛选条件：{short}{suffix}"


def _translate_groupby_logic(value: Any) -> str:
    keys = _parse_json_list_cell(value)
    if not keys:
        return "未抽取到显式分组字段"
    keys_cn = "、".join(f"{FIELD_CN.get(key, key)}({key})" for key in keys)
    return f"按{keys_cn}分组聚合"


def _infer_operation_type(row: pd.Series) -> str:
    text = " ".join(
        [
            str(row.get("source_function", "")),
            str(row.get("calculation_expression", "")),
            str(row.get("aggregation_method", "")),
            str(row.get("metric_statistic", "")),
            str(row.get("feature", "")),
        ]
    ).lower()
    if "_vs_" in text or "amount_comparison" in text:
        return "跨窗口对比"
    if "ratio" in text or "share" in text or "safe_div" in text or "/" in text:
        return "比例或比值"
    if "slope" in text or "regression" in text or "ols" in text or "linear" in text:
        return "趋势或回归"
    if "interval" in text or "gap" in text or "np.diff" in text:
        return "间隔或节奏"
    if "growth" in text or "delta" in text or "change" in text:
        return "变化量或增长"
    if "streak" in text or "consecutive" in text:
        return "连续性"
    if "nunique" in text:
        return "去重计数"
    if "count" in text or ".size" in text or "'size'" in text or '"size"' in text:
        return "计数"
    if "sum" in text:
        return "求和"
    if "mean" in text or "avg" in text or "average" in text or "nanmean" in text:
        return "均值"
    if "median" in text or "p50" in text:
        return "中位数或分位数"
    if "max" in text or "nanmax" in text:
        return "最大值"
    if "min" in text or "nanmin" in text:
        return "最小值"
    if "std" in text or "cv" in text:
        return "波动性统计"
    return "代码表达式计算"


def _window_logic_cn(row: pd.Series) -> str:
    has_window = str(row.get("has_time_window", "")).lower() == "true"
    if not has_window:
        return ""
    value = row.get("time_window", "")
    unit = str(row.get("time_window_unit", "d") or "d")
    unit_cn = "天" if unit == "d" else "月" if unit == "m" else unit
    try:
        value = int(float(value))
    except Exception:
        pass
    return f"截取距样本时间近{value}{unit_cn}内的数据"


def _build_calculation_logic_cn(row: pd.Series) -> str:
    op = str(row.get("operation_type", "")) or _infer_operation_type(row)
    fields_cn = str(row.get("input_fields_cn", ""))
    subject = str(row.get("metric_subject", ""))
    expr = str(row.get("calculation_expression", "")).strip()
    target = f"指标对象为 {subject}" if subject and subject != "global" else "面向全局或当前分组"
    if fields_cn:
        base = f"基于{fields_cn}，{target}，执行{op}"
    else:
        base = f"基于来源函数中的相关字段，{target}，执行{op}"
    if expr:
        return f"{base}；代码表达式证据：{expr}"
    return base


def _build_dependency_logic_cn(value: Any) -> str:
    deps = _parse_json_list_cell(value)
    if not deps:
        return "未抽取到显式依赖变量"
    shown = "、".join(deps[:5])
    suffix = "等" if len(deps) > 5 else ""
    return f"依赖中间变量或其他衍生变量：{shown}{suffix}"


def _build_processing_steps_cn(row: pd.Series) -> str:
    steps = ["原始输入数据"]
    filter_logic = str(row.get("filter_logic_cn", ""))
    window_logic = _window_logic_cn(row)
    group_logic = str(row.get("groupby_logic_cn", ""))
    calc_logic = str(row.get("calculation_logic_cn", ""))
    if filter_logic and not filter_logic.startswith("未抽取"):
        steps.append("筛选")
    if window_logic:
        steps.append(window_logic)
    if group_logic and not group_logic.startswith("未抽取"):
        steps.append("分组聚合")
    if calc_logic:
        steps.append(str(row.get("operation_type", "计算")))
    steps.append(f"输出变量 {row.get('feature', '')}")
    return " -> ".join(steps)


def _build_lineage_summary_cn(row: pd.Series) -> str:
    domain = str(row.get("metric_domain", ""))
    domain_cn = DOMAIN_CN.get(domain, domain or "未知指标域")
    function = str(row.get("source_function", ""))
    role = str(row.get("source_function_role", "变量计算"))
    window_logic = _window_logic_cn(row)
    group_logic = str(row.get("groupby_logic_cn", ""))
    calc_logic = str(row.get("calculation_logic_cn", ""))
    pieces = [
        f"变量 {row.get('feature', '')} 属于{domain_cn}类指标",
        f"来源于函数 {function or '未知函数'}，函数角色为{role}",
    ]
    if window_logic:
        pieces.append(window_logic)
    if group_logic and not group_logic.startswith("未抽取"):
        pieces.append(group_logic)
    if calc_logic:
        pieces.append(calc_logic)
    return "；".join(pieces) + "。"


def _infer_evidence_level(row: pd.Series) -> str:
    if str(row.get("match_status", "")) == "unmatched":
        return "unmatched"
    context = str(row.get("assignment_context", ""))
    raw_pattern = str(row.get("raw_pattern", ""))
    feature = str(row.get("feature", ""))
    if feature and feature in raw_pattern:
        return "exact"
    if "..." in context or "<window>" in raw_pattern or "{" in raw_pattern:
        return "pattern"
    if str(row.get("source_function", "")):
        return "inferred"
    return "unmatched"


def _readable_confidence(row: pd.Series) -> float:
    score = 0.4
    if str(row.get("source_function", "")):
        score += 0.18
    if str(row.get("input_fields_cn", "")):
        score += 0.12
    if not str(row.get("filter_logic_cn", "")).startswith("未抽取"):
        score += 0.08
    if not str(row.get("groupby_logic_cn", "")).startswith("未抽取"):
        score += 0.08
    if str(row.get("calculation_expression", "")):
        score += 0.1
    if str(row.get("operation_type", "")) != "代码表达式计算":
        score += 0.04
    return round(min(score, 0.95), 2)


def _lineage_warnings(row: pd.Series) -> str:
    warnings = []
    if str(row.get("match_status", "")) != "matched":
        warnings.append("事实抽取未完全匹配")
    if not str(row.get("source_function", "")):
        warnings.append("缺少来源函数")
    if not str(row.get("calculation_expression", "")):
        warnings.append("缺少明确计算表达式")
    if str(row.get("operation_type", "")) == "代码表达式计算":
        warnings.append("计算类型仅能按代码表达式泛化")
    return "；".join(warnings)


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(
        description="Extract variable facts from one dict CSV and one Python module."
    )
    parser.add_argument("dict_csv", help="Path to dict_*.csv.")
    parser.add_argument("code_path", help="Path to the corresponding .py file.")
    parser.add_argument("-o", "--output", required=True, help="Output CSV path.")
    parser.add_argument(
        "--lineage-output",
        help="Optional output CSV path for Chinese readable lineage results.",
    )
    parser.add_argument(
        "--compact-lineage",
        action="store_true",
        help="Write a compact lineage CSV with only core lineage columns.",
    )
    args = parser.parse_args()

    if args.lineage_output:
        write_variable_lineage_csv(
            args.dict_csv,
            args.code_path,
            args.output,
            args.lineage_output,
            compact=args.compact_lineage,
        )
    else:
        write_variable_facts_csv(args.dict_csv, args.code_path, args.output)


if __name__ == "__main__":
    main()
