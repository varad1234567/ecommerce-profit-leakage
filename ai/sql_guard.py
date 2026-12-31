"""Token-aware allowlist validator for read-only analytics SQL."""
from __future__ import annotations

from dataclasses import dataclass
import re
import unicodedata

import sqlparse
from sqlparse import tokens as T
from sqlparse.sql import Function, Identifier, IdentifierList, Parenthesis, Statement

ALLOWED_RELATIONS = frozenset({
    "vw_monthly_margin_waterfall", "vw_margin_killing_skus", "vw_discount_band_impact",
    "vw_regional_profitability", "vw_sales_enriched",
})
ALLOWED_FUNCTIONS = frozenset({"SUM", "AVG", "COUNT", "MIN", "MAX", "ROUND", "ABS", "COALESCE",
                               "NULLIF", "CAST", "LOWER", "UPPER", "SUBSTR"})
ALLOWED_CAST_TYPES = frozenset({"REAL", "INTEGER", "TEXT", "DECIMAL", "FLOAT", "NUMERIC"})
BLOCKED_WORDS = frozenset({"INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "TRUNCATE", "CREATE",
                           "GRANT", "REVOKE", "EXEC", "EXECUTE", "CALL", "REPLACE", "MERGE",
                           "ATTACH", "DETACH", "PRAGMA", "INTO", "LOAD_FILE", "SLEEP", "BENCHMARK", "SET"})
BLOCKED_SETS = frozenset({"UNION", "INTERSECT", "EXCEPT"})


@dataclass(frozen=True)
class ValidationResult:
    ok: bool
    reason: str
    safe_sql: str | None


def _meaningful(tokens):
    return [tok for tok in tokens if not tok.is_whitespace and tok.ttype not in T.Comment]


def _walk(tokens):
    for tok in tokens:
        yield tok
        if tok.is_group:
            yield from _walk(tok.tokens)


def _cte_names(statement: Statement) -> set[str]:
    """Read CTE declarations from sqlparse groups; nested query bodies are scanned too."""
    names: set[str] = set()

    def scan(tokens):
        for index, tok in enumerate(tokens):
            if tok.ttype in T.Keyword and tok.normalized == "WITH":
                j = index + 1
                while j < len(tokens):
                    item = tokens[j]
                    if item.is_whitespace or item.ttype in T.Comment:
                        j += 1
                        continue
                    if item.ttype in T.Keyword and item.normalized in {"SELECT", "INSERT", "UPDATE", "DELETE"}:
                        break
                    if isinstance(item, Identifier):
                        next_real = j + 1
                        while next_real < len(tokens) and tokens[next_real].is_whitespace:
                            next_real += 1
                        # sqlparse commonly groups `name AS (...)` as one Identifier.
                        name = item.get_name()
                        if name and (" AS " in item.value.upper() or (next_real < len(tokens) and tokens[next_real].normalized == "AS")):
                            names.add(name.strip('`"[]').casefold())
                    elif isinstance(item, IdentifierList):
                        for child in item.get_identifiers():
                            name = child.get_name() if isinstance(child, Identifier) else None
                            if name and " AS " in child.value.upper():
                                names.add(name.strip('`"[]').casefold())
                    # A comma starts the next CTE; the main SELECT ends declaration scanning.
                    j += 1
                    if item.ttype in T.Keyword and item.normalized == "SELECT":
                        break
            if tok.is_group:
                scan(tok.tokens)
    scan(statement.tokens)
    return names


def _relation_names(statement: Statement) -> tuple[set[str], str | None]:
    names: set[str] = set()
    problem: str | None = None

    def add_identifier(item):
        nonlocal problem
        if isinstance(item, IdentifierList):
            for child in item.get_identifiers():
                add_identifier(child)
            return
        if isinstance(item, Parenthesis):
            scan(item.tokens)
            return
        if isinstance(item, Function):
            problem = "table-valued functions are not allowed"
            return
        if isinstance(item, Identifier):
            real = item.get_real_name()
            parent = item.get_parent_name()
            if parent:
                problem = "schema-qualified relations are not allowed"
            if real:
                names.add(real.strip('`"[]').casefold())
            return
        raw = item.value.strip().strip("`\"[]")
        if raw:
            # Bare relation names can arrive as Name or Keyword tokens.
            if raw.endswith(".") or "." in raw:
                problem = "schema-qualified relations are not allowed"
            names.add(raw.casefold())

    def scan(tokens):
        nonlocal problem
        i = 0
        while i < len(tokens):
            tok = tokens[i]
            if tok.is_group:
                if isinstance(tok, Parenthesis):
                    scan(tok.tokens)
                elif isinstance(tok, Identifier):
                    for child in tok.tokens:
                        if isinstance(child, Parenthesis):
                            scan(child.tokens)
                elif isinstance(tok, IdentifierList):
                    for child in tok.get_identifiers():
                        if isinstance(child, Identifier):
                            for nested in child.tokens:
                                if isinstance(nested, Parenthesis): scan(nested.tokens)
            if tok.ttype in T.Keyword and tok.normalized in {"FROM", "JOIN"}:
                j = i + 1
                while j < len(tokens) and (tokens[j].is_whitespace or tokens[j].ttype in T.Comment):
                    j += 1
                if j < len(tokens):
                    add_identifier(tokens[j])
            i += 1
    scan(statement.tokens)
    return names, problem


def _comments_or_bad_chars(sql: str) -> str | None:
    for char in sql:
        code = ord(char)
        if char in "\u00a0\u200b\u200c\u200d\ufeff" or (char.isspace() and code > 127):
            return "Unicode whitespace or invisible characters are not allowed"
        if unicodedata.category(char) == "Cc" and char not in "\t\r\n":
            return "control characters are not allowed"
    in_single = in_double = in_backtick = in_bracket = False
    i = 0
    while i < len(sql):
        char = sql[i]
        if in_single:
            if char == "'":
                if i + 1 < len(sql) and sql[i + 1] == "'": i += 1
                else: in_single = False
        elif in_double:
            if char == '"':
                if i + 1 < len(sql) and sql[i + 1] == '"': i += 1
                else: in_double = False
        elif in_backtick:
            if char == "`": in_backtick = False
        elif in_bracket:
            if char == "]": in_bracket = False
        elif char == "'": in_single = True
        elif char == '"': in_double = True
        elif char == "`": in_backtick = True
        elif char == "[": in_bracket = True
        elif char == "#": return "SQL comments are not allowed"
        elif sql.startswith("--", i) or sql.startswith("/*", i): return "SQL comments are not allowed"
        i += 1
    if in_single or in_double or in_backtick or in_bracket:
        return "unclosed quoted token"
    return None


def _top_level_limit(statement: Statement):
    for i, tok in enumerate(statement.tokens):
        if tok.ttype in T.Keyword and tok.normalized == "LIMIT":
            return i
    return None


def _clamp_limit(statement: Statement, sql: str) -> tuple[str | None, str | None]:
    idx = _top_level_limit(statement)
    if idx is None:
        return sql.rstrip() + " LIMIT 100", None
    tokens = statement.tokens
    j = idx + 1
    while j < len(tokens) and tokens[j].is_whitespace: j += 1
    if j >= len(tokens): return None, "LIMIT needs a numeric count"
    count_token = tokens[j]
    if isinstance(count_token, IdentifierList):
        return None, "MySQL LIMIT offset,count syntax is not allowed"
    if count_token.ttype not in T.Literal.Number.Integer or not count_token.value.isdigit():
        return None, "LIMIT must use a non-negative integer count"
    k = j + 1
    while k < len(tokens) and tokens[k].is_whitespace: k += 1
    if k < len(tokens) and tokens[k].value == ",":
        return None, "MySQL LIMIT offset,count syntax is not allowed"
    replacement = str(min(int(count_token.value), 100))
    if replacement == count_token.value:
        return sql, None
    position = sum(len(tok.value) for tok in tokens[:j])
    return sql[:position] + replacement + sql[position + len(count_token.value):], None


def validate_sql(sql: str, allowed_relations: set[str] | frozenset[str] = ALLOWED_RELATIONS,
                 dialect: str = "sqlite") -> ValidationResult:
    if not isinstance(sql, str) or not sql.strip():
        return ValidationResult(False, "SQL must be a non-empty string", None)
    if len(sql) > 2000:
        return ValidationResult(False, "SQL exceeds 2,000 characters", None)
    if dialect.casefold() not in {"sqlite", "mysql"}:
        return ValidationResult(False, "unsupported SQL dialect", None)
    hygiene = _comments_or_bad_chars(sql)
    if hygiene:
        return ValidationResult(False, hygiene, None)
    normalized = sql.strip()
    if normalized.endswith(";"):
        normalized = normalized[:-1].rstrip()
    if ";" in normalized:
        return ValidationResult(False, "exactly one SQL statement is allowed", None)
    parsed = [statement for statement in sqlparse.parse(normalized) if _meaningful(statement.tokens)]
    if len(parsed) != 1:
        return ValidationResult(False, "exactly one SQL statement is allowed", None)
    statement = parsed[0]
    tokens = _meaningful(statement.tokens)
    if not tokens or tokens[0].normalized not in {"SELECT", "WITH"}:
        return ValidationResult(False, "only SELECT or WITH queries are allowed", None)
    flat = list(_walk(statement.tokens))
    words = [tok.normalized.upper() for tok in flat if tok.ttype in T.Keyword]
    if "WITH" in words and any(words[i + 1:i + 2] == ["RECURSIVE"] for i, word in enumerate(words) if word == "WITH"):
        return ValidationResult(False, "WITH RECURSIVE is not allowed", None)
    blocked = next((word for word in words if word in BLOCKED_WORDS or word.split()[0] in BLOCKED_SETS), None)
    if blocked:
        return ValidationResult(False, f"blocked SQL keyword: {blocked}", None)
    for tok in flat:
        if tok.ttype in T.Comment:
            return ValidationResult(False, "SQL comments are not allowed", None)
        if isinstance(tok, Function):
            name = (tok.get_name() or "").upper()
            if name not in ALLOWED_FUNCTIONS:
                return ValidationResult(False, f"function is not allowed: {name or 'unknown'}", None)
            if name == "CAST":
                inner = list(tok.flatten())
                for index, child in enumerate(inner):
                    if child.ttype in T.Keyword and child.normalized == "AS":
                        following = next((item for item in inner[index + 1:] if not item.is_whitespace), None)
                        if following is None or following.normalized.upper() not in ALLOWED_CAST_TYPES:
                            return ValidationResult(False, "CAST type is not allowed", None)
    ctes = _cte_names(statement)
    relations, relation_problem = _relation_names(statement)
    if relation_problem:
        return ValidationResult(False, relation_problem, None)
    allowed = {name.casefold() for name in allowed_relations} | ctes
    denied = sorted(name for name in relations if name and name not in allowed)
    if denied:
        return ValidationResult(False, f"relation is not allowed: {denied[0]}", None)
    safe_sql, limit_problem = _clamp_limit(statement, normalized)
    if limit_problem:
        return ValidationResult(False, limit_problem, None)
    return ValidationResult(True, "ok", safe_sql)
