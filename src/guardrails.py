from __future__ import annotations

import re
import sqlite3
from typing import Any
import pandas as pd

DEFAULT_MAX_ROWS = 50

FORBIDDEN_KEYWORDS: set[str] = {
    "INSERT",
    "UPDATE",
    "DELETE",
    "DROP",
    "ALTER",
    "CREATE",
    "TRUNCATE",
    "REPLACE",
    "ATTACH",
    "DETACH",
    "PRAGMA",
    "VACUUM",
    "GRANT",
    "REVOKE",
}

SQL_CLAUSES_NOT_ALIASES: set[str] = {
    "WHERE",
    "GROUP",
    "ORDER",
    "HAVING",
    "LIMIT",
    "JOIN",
    "INNER",
    "LEFT",
    "RIGHT",
    "FULL",
    "CROSS",
    "ON",
    "SET",
    "UNION",
    "EXCEPT",
    "INTERSECT",
}

COLUMN_PERMISSIONS: dict[str, dict[str, Any]] = {
    "viewer": {
        "allowed_tables": {"organizations", "projects", "invoices"},
        "denied_columns": {
            "audit_logs": {"id", "actor", "details"},
            "users": {"monthly_compensation", "ssn", "password_hash"},
        },
    },
    "analyst": {
        "allowed_tables": {"organizations", "projects", "invoices", "users"},
        "denied_columns": {
            "audit_logs": {"id", "actor", "details"},
            "users": {"ssn", "password_hash"},
        },
    },
}


def validate_and_guard_sql(
    sql: str,
    role: str = "viewer",
    max_rows: int = DEFAULT_MAX_ROWS,
    permissions: dict[str, dict[str, Any]] | None = None,
    forbidden_keywords: set[str] | None = None,
) -> tuple[bool, str, str]:
    """Validate read-only SQL, enforce role/column permissions, and apply LIMIT."""
    if not sql or not sql.strip():
        return False, "Empty SQL query", ""

    cleaned = sql.strip()
    without_trailing_semi = cleaned[:-1].strip() if cleaned.endswith(";") else cleaned
    if ";" in without_trailing_semi:
        return False, "Multiple SQL statements are not allowed", ""

    tokens = re.findall(r"[A-Za-z_][A-Za-z0-9_]*", without_trailing_semi)
    upper_tokens = [t.upper() for t in tokens]

    if not upper_tokens or upper_tokens[0] not in {"SELECT", "WITH"}:
        first_tok = upper_tokens[0] if upper_tokens else "unknown"
        return False, f"Only read-only SELECT/CTE queries are allowed (got {first_tok})", ""

    blocked_kw = forbidden_keywords if forbidden_keywords is not None else FORBIDDEN_KEYWORDS
    for kw in blocked_kw:
        if kw in upper_tokens:
            return False, f"Forbidden SQL keyword detected: {kw}", ""

    perm_map = permissions if permissions is not None else COLUMN_PERMISSIONS
    role_perms = perm_map.get(role, perm_map.get("viewer", {"allowed_tables": set(), "denied_columns": {}}))
    allowed_tables: set[str] = {t.lower() for t in role_perms.get("allowed_tables", set())}
    denied_cols: dict[str, set[str]] = {
        tbl.lower(): {c.lower() for c in cols}
        for tbl, cols in role_perms.get("denied_columns", {}).items()
    }

    referenced_tables = {
        m.group(1).lower()
        for m in re.finditer(
            r"\b(?:FROM|JOIN)\s+([A-Za-z_][A-Za-z0-9_]*)",
            without_trailing_semi,
            flags=re.IGNORECASE,
        )
    }
    for tbl in referenced_tables:
        if tbl not in allowed_tables:
            return False, f"Role '{role}' is not permitted to access table '{tbl}'", ""

    alias_to_table: dict[str, str] = {}
    for m in re.finditer(
        r"\b(?:FROM|JOIN)\s+([A-Za-z_][A-Za-z0-9_]*)(?:\s+(?:AS\s+)?([A-Za-z_][A-Za-z0-9_]*))?",
        without_trailing_semi,
        flags=re.IGNORECASE,
    ):
        tbl_name = m.group(1).lower()
        alias_to_table[tbl_name] = tbl_name
        candidate_alias = m.group(2)
        if candidate_alias and candidate_alias.upper() not in SQL_CLAUSES_NOT_ALIASES:
            alias_to_table[candidate_alias.lower()] = tbl_name

    for q_match in re.finditer(
        r"\b([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)\b",
        without_trailing_semi,
    ):
        qualifier = q_match.group(1).lower()
        col_name = q_match.group(2).lower()
        resolved_tbl = alias_to_table.get(qualifier, qualifier)
        if col_name in denied_cols.get(resolved_tbl, set()):
            return False, f"Role '{role}' is not permitted to access column '{col_name}' on '{resolved_tbl}'", ""

    if len(referenced_tables) == 1:
        only_tbl = next(iter(referenced_tables))
        for col in denied_cols.get(only_tbl, set()):
            if re.search(rf"(?<!\.)\b{re.escape(col)}\b", without_trailing_semi, flags=re.IGNORECASE):
                return False, f"Role '{role}' is not permitted to access column '{col}' on '{only_tbl}'", ""

    has_limit = re.search(r"\bLIMIT\b", without_trailing_semi, flags=re.IGNORECASE) is not None
    if has_limit:
        guarded_sql = without_trailing_semi + ";"
    else:
        guarded_sql = f"SELECT * FROM ({without_trailing_semi}) AS _guarded_sub LIMIT {int(max_rows)};"

    return True, "Approved", guarded_sql


def execute_guarded_sql(conn: sqlite3.Connection, guarded_sql: str) -> pd.DataFrame:
    """Execute a validated, guarded read-only SQL query against SQLite."""
    return pd.read_sql_query(guarded_sql, conn)


def project_for_compare_safe(df: pd.DataFrame, cols: list[str] | None) -> pd.DataFrame:
    """Project available comparison columns safely without failing on missing optional columns."""
    if not cols or (df.empty and len(df.columns) == 0):
        return df
    present = [c for c in cols if c in df.columns]
    return df[present] if present else df