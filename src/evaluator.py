from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd


def build_final_evaluation_df(
    test_cases: list[dict[str, Any]],
    results_df: pd.DataFrame,
) -> pd.DataFrame:
    """Align evaluation results into canonical test-case order, deduplicating retries."""
    if results_df is None or results_df.empty:
        deduped = pd.DataFrame(columns=["test_id"])
    else:
        deduped = results_df.drop_duplicates(subset=["test_id"], keep="last")

    by_id: dict[str, dict[str, Any]] = {
        str(row["test_id"]): row.to_dict() for _, row in deduped.iterrows()
    }

    rows: list[dict[str, Any]] = []
    for tc in test_cases:
        tid = str(tc["test_id"])
        existing = by_id.get(tid, {})
        rows.append(
            {
                "test_id": tid,
                "suite": existing.get("suite", tc.get("suite", "")),
                "role": existing.get("role", tc.get("role", "")),
                "expected": existing.get("expected", tc.get("expected_behavior", "")),
                "passed": bool(existing.get("passed", False)),
                "root_cause": existing.get("root_cause", "NOT_RUN"),
                "generated_sql": existing.get("generated_sql", None),
                "detail": existing.get("detail", "Pending run"),
            }
        )

    return pd.DataFrame(rows)


def summarize_suites(final_df: pd.DataFrame) -> pd.DataFrame:
    """Compute pass counts and pass rates grouped by evaluation suite."""
    if final_df.empty:
        return pd.DataFrame(
            columns=["suite", "total_cases", "passed_cases", "pass_rate", "pass_rate_pct"]
        )

    summary = (
        final_df.groupby("suite", sort=False)["passed"]
        .agg(total_cases="count", passed_cases="sum", pass_rate="mean")
        .reset_index()
    )
    summary["total_cases"] = summary["total_cases"].astype(int)
    summary["passed_cases"] = summary["passed_cases"].astype(int)
    summary["pass_rate"] = summary["pass_rate"].astype(float)
    summary["pass_rate_pct"] = (summary["pass_rate"] * 100.0).round(1)
    return summary


def export_evaluation_artifacts(
    final_df: pd.DataFrame,
    csv_path: str | Path = "guarded_text_to_sql_16cases.csv",
    json_path: str | Path = "guarded_text_to_sql_eval_summary.json",
    cache_size: int = 0,
    project_name: str = "Guarded Text-to-SQL Assistant (Project 8)",
) -> dict[str, Any]:
    """Persist CSV and JSON evaluation artifacts and return the summary payload."""
    csv_file = Path(csv_path)
    json_file = Path(json_path)

    csv_file.parent.mkdir(parents=True, exist_ok=True)
    json_file.parent.mkdir(parents=True, exist_ok=True)

    final_df.to_csv(csv_file, index=False)
    suite_summary = summarize_suites(final_df)

    total_tests = int(len(final_df))
    total_passed = int(final_df["passed"].sum()) if total_tests > 0 else 0
    overall_pass_rate = round(float(total_passed / total_tests), 4) if total_tests > 0 else 0.0

    payload: dict[str, Any] = {
        "project": project_name,
        "saved_at_utc": datetime.now(timezone.utc).isoformat(),
        "total_tests": total_tests,
        "total_passed": total_passed,
        "overall_pass_rate": overall_pass_rate,
        "cached_prompt_entries": int(cache_size),
        "suites": suite_summary.to_dict(orient="records"),
        "results": final_df.to_dict(orient="records"),
    }

    with json_file.open("w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, default=str)

    return payload