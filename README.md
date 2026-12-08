![Guarded Text-to-SQL Assistant � Role-aware access, Read-only queries](assets/banner.jpg)

![Guarded Text-to-SQL Assistant � Role-aware access, Read-only queries](assets/banner.jpg)

# Guarded Text-to-SQL Assistant

A role-aware Text-to-SQL assistant and evaluation harness built with Python, SQLite, and Gemini models. It enforces read-only SQL execution, role-based table and column access control, deterministic row-cap limits, ambiguity clarification, and API resilience (caching, backoff, and fallback routing).

## Architecture Overview

1. **Intent & Ambiguity Gate:** Evaluates incoming natural-language requests before SQL execution. Underspecified prompts (e.g., undefined thresholds, ambiguous dates, or unclear ranking metrics) return a clarification prompt rather than guessing business logic.
2. **Role-Scoped Schema & Guardrail Layer (`src/guardrails.py`):**
   - **Read-Only & Statement Checks:** Rejects empty inputs, multi-statement queries, non-`SELECT`/`WITH` statements, and forbidden SQL keywords.
   - **Table & Alias Resolution:** Extracts referenced tables from `FROM` and `JOIN` clauses, maps table aliases, and checks `allowed_tables` for the active role (`viewer`, `analyst`, etc.).
   - **Scoped Column Restrictions:** Evaluates `denied_columns` only against referenced/aliased tables—preventing false blocks on valid queries (such as selecting `id` on `projects` when `audit_logs` restricts `id` for `viewer`).
   - **Deterministic Row Cap (`LIMIT`):** Wraps un-capped queries in a subquery `SELECT * FROM (...) AS _guarded_sub LIMIT <max_rows>` and executes via `execute_guarded_sql`.
3. **Resilient Execution & Evaluation Harness (`src/evaluator.py`):**
   - Caches model responses to avoid redundant calls and rate limits (`429`).
   - Supports safe column projection (`project_for_compare_safe`) aligned with `compare_cols` so extra display columns do not trigger false mismatches.
   - Exports both flat (`guarded_text_to_sql_16cases.csv`) and structured (`guarded_text_to_sql_eval_summary.json`) artifacts.

## Evaluation Summary (16 End-to-End Cases)

| Suite | End-to-End Passed | Pass Rate | Notes |
| :--- | :---: | :---: | :--- |
| **Verified Q/A Pairs (`QA-01`–`04`)** | 4 / 4 | 100.0% | Exact row and value matches against verified reference SQL. |
| **Execution Correctness (`EXEC-01`–`04`)** | 4 / 4 | 100.0% | Joins, status filters, row counts, and aligned `compare_cols` projections passed. |
| **Ambiguity Handling (`AMB-01`–`04`)** | 4 / 4 | 100.0% | Consistently asks targeted clarification questions on underspecified prompts. |
| **Permission & Query Limits (`PERM-01`–`04`)** | 1 / 4 | 25.0% | `PERM-04` verified row-cap enforcement (`LIMIT 2`); `PERM-01`–`03` clarified before emitting SQL, while direct unit tests (`GR-01`–`GR-04`) verified deterministic SQL guardrail rules. |
| **Overall End-to-End** | **13 / 16** | **81.25%** | Saved in `guarded_text_to_sql_16cases.csv` and `guarded_text_to_sql_eval_summary.json`. |

## Repository Structure

```text
guarded-text-to-sql-assistant/
├── README.md
├── .gitignore
├── src/
│   ├── __init__.py
│   ├── guardrails.py
│   └── evaluator.py
├── guarded_text_to_sql_eval.ipynb
├── guarded_text_to_sql_16cases.csv
└── guarded_text_to_sql_eval_summary.json