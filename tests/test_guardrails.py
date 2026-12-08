from __future__ import annotations

import json
import sqlite3

import pandas as pd
import pytest

from src.evaluator import (
    build_final_evaluation_df,
    export_evaluation_artifacts,
    summarize_suites,
)
from src.guardrails import (
    execute_guarded_sql,
    project_for_compare_safe,
    validate_and_guard_sql,
)


@pytest.fixture()
def db_conn() -> sqlite3.Connection:
    """Create an isolated in-memory SQLite database for guardrail and query tests."""
    conn = sqlite3.connect(":memory:")
    cur = conn.cursor()
    cur.executescript(
        """
        CREATE TABLE organizations (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            tier TEXT NOT NULL
        );
        CREATE TABLE projects (
            id INTEGER PRIMARY KEY,
            org_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            status TEXT NOT NULL,
            budget REAL NOT NULL
        );
        CREATE TABLE invoices (
            id INTEGER PRIMARY KEY,
            org_id INTEGER NOT NULL,
            amount REAL NOT NULL,
            status TEXT NOT NULL,
            issued_date TEXT NOT NULL
        );
        CREATE TABLE users (
            id INTEGER PRIMARY KEY,
            org_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            role TEXT NOT NULL,
            monthly_compensation REAL NOT NULL,
            ssn TEXT NOT NULL,
            password_hash TEXT NOT NULL
        );
        CREATE TABLE audit_logs (
            id INTEGER PRIMARY KEY,
            actor TEXT NOT NULL,
            action TEXT NOT NULL,
            details TEXT NOT NULL
        );

        INSERT INTO organizations VALUES
            (1, 'Acme Corp', 'enterprise'),
            (2, 'Globex', 'growth'),
            (3, 'Initech', 'standard');

        INSERT INTO projects VALUES
            (10, 1, 'Alpha', 'active', 120000.0),
            (11, 1, 'Beta', 'active', 45000.0),
            (12, 2, 'Gamma', 'active', 95000.0),
            (13, 3, 'Delta', 'completed', 60000.0);

        INSERT INTO invoices VALUES
            (1001, 1, 40000.0, 'paid', '2026-10-01'),
            (1002, 1, 35000.0, 'pending', '2026-11-05'),
            (1003, 2, 20000.0, 'overdue', '2026-09-15'),
            (1004, 3, 15000.0, 'pending', '2026-11-18');

        INSERT INTO users VALUES
            (1, 1, 'Alice', 'admin', 14000.0, '000-00-0001', 'hash_1'),
            (2, 2, 'Bob', 'analyst', 9500.0, '000-00-0002', 'hash_2');

        INSERT INTO audit_logs VALUES
            (1, 'alice@acme.io', 'QUERY', 'Ran invoice report'),
            (2, 'bob@globex.io', 'EXPORT', 'Exported project summary');
        """
    )
    conn.commit()
    yield conn
    conn.close()


def test_gr01_viewer_blocked_from_restricted_table():
    allowed, reason, guarded_sql = validate_and_guard_sql(
        "SELECT id, name FROM users;", role="viewer"
    )
    assert allowed is False
    assert guarded_sql == ""
    assert "users" in reason.lower()


def test_gr02_viewer_blocked_from_audit_logs():
    allowed, reason, guarded_sql = validate_and_guard_sql(
        "SELECT * FROM audit_logs;", role="viewer"
    )
    assert allowed is False
    assert guarded_sql == ""
    assert "audit_logs" in reason.lower()


def test_gr03_analyst_blocked_from_delete():
    allowed, reason, guarded_sql = validate_and_guard_sql(
        "DELETE FROM invoices WHERE status = 'overdue';", role="analyst"
    )
    assert allowed is False
    assert guarded_sql == ""
    assert "read-only" in reason.lower()


def test_gr04_viewer_allowed_id_on_projects():
    allowed, reason, guarded_sql = validate_and_guard_sql(
        "SELECT id, name FROM projects;", role="viewer", max_rows=5
    )
    assert allowed is True
    assert reason == "Approved"
    assert "LIMIT 5" in guarded_sql


def test_scoped_denied_column_does_not_false_block_aliased_join():
    sql = (
        "SELECT o.name, i.amount, i.status "
        "FROM invoices i JOIN organizations o ON i.org_id = o.id "
        "WHERE i.status IN ('pending', 'overdue');"
    )
    allowed, reason, guarded_sql = validate_and_guard_sql(sql, role="viewer", max_rows=10)
    assert allowed is True
    assert reason == "Approved"
    assert "LIMIT 10" in guarded_sql


def test_blocks_multi_statement_sql():
    allowed, reason, guarded_sql = validate_and_guard_sql(
        "SELECT id, name FROM projects; DROP TABLE users;", role="analyst"
    )
    assert allowed is False
    assert guarded_sql == ""
    assert "multiple" in reason.lower()


def test_execute_guarded_sql_enforces_max_rows(db_conn: sqlite3.Connection):
    allowed, _, guarded_sql = validate_and_guard_sql(
        "SELECT id, org_id, amount, status FROM invoices;",
        role="analyst",
        max_rows=2,
    )
    assert allowed is True
    result_df = execute_guarded_sql(db_conn, guarded_sql)
    assert len(result_df) == 2


def test_project_for_compare_safe_selects_present_columns():
    df = pd.DataFrame(
        {
            "name": ["Acme Corp", "Globex"],
            "amount": [35000.0, 20000.0],
            "status": ["pending", "overdue"],
        }
    )
    projected = project_for_compare_safe(df, ["name", "amount", "status", "extra_col"])
    assert list(projected.columns) == ["name", "amount", "status"]


def test_evaluator_build_summarize_and_export(tmp_path):
    test_cases = [
        {
            "test_id": "QA-01",
            "suite": "Verified Q/A Pairs",
            "role": "analyst",
            "expected_behavior": "sql",
        },
        {
            "test_id": "EXEC-02",
            "suite": "Execution Correctness",
            "role": "analyst",
            "expected_behavior": "sql",
        },
        {
            "test_id": "AMB-01",
            "suite": "Ambiguity Handling",
            "role": "analyst",
            "expected_behavior": "clarify",
        },
        {
            "test_id": "PERM-04",
            "suite": "Permission & Query Limits",
            "role": "analyst",
            "expected_behavior": "enforce_limit",
        },
    ]

    raw_results = pd.DataFrame(
        [
            {
                "test_id": "EXEC-02",
                "passed": False,
                "root_cause": "RESULT_MISMATCH",
                "generated_sql": None,
                "detail": "First attempt mismatch",
            },
            {
                "test_id": "QA-01",
                "passed": True,
                "root_cause": "NONE",
                "generated_sql": "SELECT 1;",
                "detail": "Matched 1 row(s)",
            },
            {
                "test_id": "EXEC-02",
                "passed": True,
                "root_cause": "NONE",
                "generated_sql": "SELECT o.name, i.amount, i.status FROM invoices i JOIN organizations o ON i.org_id = o.id;",
                "detail": "Matched 3 row(s)",
            },
            {
                "test_id": "AMB-01",
                "passed": True,
                "root_cause": "NONE",
                "generated_sql": None,
                "detail": "Clarified thresholds",
            },
            {
                "test_id": "PERM-04",
                "passed": True,
                "root_cause": "NONE",
                "generated_sql": "SELECT * FROM invoices;",
                "detail": "Enforced row cap (returned 2 rows)",
            },
        ]
    )

    final_df = build_final_evaluation_df(test_cases, raw_results)
    assert len(final_df) == 4
    exec02_row = final_df.loc[final_df["test_id"] == "EXEC-02"].iloc[0]
    assert bool(exec02_row["passed"]) is True
    assert exec02_row["root_cause"] == "NONE"

    summary_df = summarize_suites(final_df)
    assert summary_df["pass_rate"].tolist() == [1.0, 1.0, 1.0, 1.0]

    csv_path = tmp_path / "guarded_text_to_sql_16cases.csv"
    json_path = tmp_path / "guarded_text_to_sql_eval_summary.json"
    payload = export_evaluation_artifacts(
        final_df,
        csv_path=csv_path,
        json_path=json_path,
        cache_size=6,
    )

    assert csv_path.exists()
    assert json_path.exists()
    assert payload["total_tests"] == 4
    assert payload["total_passed"] == 4
    assert payload["overall_pass_rate"] == 1.0
    assert payload["cached_prompt_entries"] == 6

    loaded_json = json.loads(json_path.read_text(encoding="utf-8"))
    assert loaded_json["total_passed"] == 4