"""Grade recorded natural-language-to-SQL runs against PostgreSQL."""

import argparse
from collections import Counter
import json
import math
import os
from pathlib import Path
import statistics
import sys
from typing import Any

import psycopg
from psycopg.rows import dict_row


DIFFICULTIES = ("easy", "medium", "hard")
ERROR_TYPES = (
    "bad_join",
    "bad_filter",
    "missing_table_or_column",
    "wrong_aggregation",
    "sql_wont_run",
)
ERROR_LABELS = {
    "bad_join": "Bad join",
    "bad_filter": "Bad filter",
    "missing_table_or_column": "Missing table or column",
    "wrong_aggregation": "Wrong aggregation",
    "sql_wont_run": "SQL won't run",
    "unclassified": "Unclassified logical error",
}
SQLSTATE_ERROR_TYPES = {
    "42P01": "missing_table_or_column",
    "42703": "missing_table_or_column",
}


class BenchmarkFormatError(ValueError):
    """Raised when the benchmark input does not match the grading format."""


def load_benchmark(
    path: Path, expected_questions: int | None
) -> dict[str, Any]:
    try:
        benchmark = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BenchmarkFormatError(f"Could not read benchmark JSON: {exc}") from exc

    if not isinstance(benchmark, dict):
        raise BenchmarkFormatError("The benchmark JSON root must be an object.")
    prompts = benchmark.get("prompts")
    if (
        not isinstance(prompts, list)
        or len(prompts) != 3
        or any(not isinstance(prompt, str) or not prompt.strip() for prompt in prompts)
        or len(set(prompts)) != 3
    ):
        raise BenchmarkFormatError("'prompts' must contain three distinct, non-empty names.")

    questions = benchmark.get("questions")
    if not isinstance(questions, list) or (
        expected_questions is not None and len(questions) != expected_questions
    ):
        count = len(questions) if isinstance(questions, list) else "not a list"
        if expected_questions is not None:
            raise BenchmarkFormatError(
                f"Expected {expected_questions} questions, found {count}."
            )
        raise BenchmarkFormatError("'questions' must be a list.")

    seen_ids: set[str] = set()
    for index, question in enumerate(questions, start=1):
        prefix = f"Question {index}"
        if not isinstance(question, dict):
            raise BenchmarkFormatError(f"{prefix} must be an object.")
        question_id = question.get("id")
        if not isinstance(question_id, str) or not question_id.strip():
            raise BenchmarkFormatError(f"{prefix} needs a non-empty string 'id'.")
        if question_id in seen_ids:
            raise BenchmarkFormatError(f"Duplicate question id: {question_id}.")
        seen_ids.add(question_id)
        if question.get("difficulty") not in DIFFICULTIES:
            raise BenchmarkFormatError(
                f"{prefix} difficulty must be one of: {', '.join(DIFFICULTIES)}."
            )
        if not isinstance(question.get("question"), str) or not question["question"].strip():
            raise BenchmarkFormatError(f"{prefix} needs a non-empty 'question'.")
        if not isinstance(question.get("gold_sql"), str) or not question["gold_sql"].strip():
            raise BenchmarkFormatError(f"{prefix} needs non-empty 'gold_sql'.")

        runs = question.get("runs")
        if not isinstance(runs, dict) or set(runs) != set(prompts):
            raise BenchmarkFormatError(
                f"{prefix} must have exactly one run for each of the three prompts."
            )
        for prompt in prompts:
            run = runs[prompt]
            if not isinstance(run, dict):
                raise BenchmarkFormatError(f"{prefix}, {prompt}: run must be an object.")
            query = run.get("sql")
            if query is not None and not isinstance(query, str):
                raise BenchmarkFormatError(f"{prefix}, {prompt}: 'sql' must be a string or null.")
            latency = run.get("latency_seconds")
            if (
                isinstance(latency, bool)
                or not isinstance(latency, (int, float))
                or not math.isfinite(latency)
                or latency < 0
            ):
                raise BenchmarkFormatError(
                    f"{prefix}, {prompt}: 'latency_seconds' must be a finite, non-negative number."
                )
            error_type = run.get("error_type")
            if error_type is not None and error_type not in ERROR_TYPES:
                raise BenchmarkFormatError(
                    f"{prefix}, {prompt}: 'error_type' must be one of "
                    f"{', '.join(ERROR_TYPES)} or null."
                )
    return benchmark


def _json_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def rows_as_multiset(rows: list[dict[str, Any]]) -> Counter[str]:
    """Represent results canonically, preserving duplicate rows but ignoring row order."""
    return Counter(
        json.dumps(
            [_json_value(value) for value in row.values()],
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        for row in rows
    )


def error_type_for_sqlstate(sqlstate: str | None) -> str:
    return SQLSTATE_ERROR_TYPES.get(sqlstate or "", "sql_wont_run")


def execute_read_only(connection: psycopg.Connection, query: str, timeout_ms: int) -> list[dict[str, Any]]:
    with connection.transaction():
        connection.execute("SET TRANSACTION READ ONLY")
        connection.execute(
            "SELECT set_config('statement_timeout', %s, true)",
            (f"{timeout_ms}ms",),
        )
        cursor = connection.execute(query, prepare=True)
        return cursor.fetchall()


def _error_report(error_counts: Counter[str]) -> dict[str, dict[str, int]]:
    return {
        ERROR_LABELS[error_type]: {"count": error_counts[error_type]}
        for error_type in (*ERROR_TYPES, "unclassified")
    }


def grade_benchmark(
    benchmark: dict[str, Any],
    connection: psycopg.Connection,
    timeout_ms: int = 5000,
) -> dict[str, Any]:
    prompts = benchmark["prompts"]
    questions = benchmark["questions"]
    prompt_reports: dict[str, Any] = {}

    for prompt in prompts:
        correct = 0
        errors: Counter[str] = Counter()
        difficulty_counts = {
            difficulty: {"correct": 0, "total": 0}
            for difficulty in DIFFICULTIES
        }
        latencies: list[float] = []
        question_results: list[dict[str, Any]] = []

        for question in questions:
            run = question["runs"][prompt]
            latency = float(run["latency_seconds"])
            latencies.append(latency)
            difficulty = question["difficulty"]
            difficulty_counts[difficulty]["total"] += 1
            inferred_error: str | None = None

            try:
                gold_rows = execute_read_only(connection, question["gold_sql"], timeout_ms)
            except psycopg.Error as exc:
                raise RuntimeError(
                    f"Gold SQL failed for question {question['id']}: {exc}"
                ) from exc

            query = run.get("sql")
            if not isinstance(query, str) or not query.strip():
                candidate_rows = None
                inferred_error = "sql_wont_run"
            else:
                try:
                    candidate_rows = execute_read_only(connection, query, timeout_ms)
                except psycopg.Error as exc:
                    candidate_rows = None
                    inferred_error = error_type_for_sqlstate(exc.sqlstate)

            is_correct = (
                candidate_rows is not None
                and rows_as_multiset(candidate_rows) == rows_as_multiset(gold_rows)
            )
            if is_correct:
                correct += 1
                difficulty_counts[difficulty]["correct"] += 1
                mistake = None
            else:
                mistake = inferred_error or run.get("error_type") or "unclassified"
                errors[mistake] += 1

            question_results.append(
                {
                    "id": question["id"],
                    "correct": is_correct,
                    "error_type": mistake,
                }
            )

        total = len(questions)
        prompt_reports[prompt] = {
            "accuracy": correct / total if total else 0,
            "correct": correct,
            "total": total,
            "median_latency_seconds": statistics.median(latencies) if latencies else None,
            "accuracy_by_difficulty": {
                difficulty: {
                    "accuracy": (
                        values["correct"] / values["total"] if values["total"] else None
                    ),
                    **values,
                }
                for difficulty, values in difficulty_counts.items()
            },
            "error_types": _error_report(errors),
            "question_results": question_results,
        }

    return {
        "question_count": len(questions),
        "prompts": prompt_reports,
    }


def _connect_database() -> psycopg.Connection:
    from dotenv import load_dotenv

    project_root = Path(__file__).resolve().parents[1]
    load_dotenv(project_root / ".env")
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise RuntimeError(
            f"DATABASE_URL is not set. Configure it in {project_root / '.env'}."
        )
    return psycopg.connect(database_url, row_factory=dict_row, autocommit=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compare three prompts' recorded SQL runs with gold SQL."
    )
    parser.add_argument("benchmark", type=Path, help="Path to the benchmark JSON file.")
    parser.add_argument(
        "--output",
        type=Path,
        help="Write the complete JSON report to this path (in addition to stdout).",
    )
    parser.add_argument(
        "--expected-questions",
        type=int,
        default=40,
        help="Require this many questions (default: 40; use 0 to disable the count check).",
    )
    parser.add_argument(
        "--timeout-ms",
        type=int,
        default=5000,
        help="PostgreSQL statement timeout for each query (default: 5000).",
    )
    args = parser.parse_args(argv)
    if args.expected_questions < 0:
        parser.error("--expected-questions must be zero or greater.")
    if args.timeout_ms <= 0:
        parser.error("--timeout-ms must be greater than zero.")

    try:
        benchmark = load_benchmark(
            args.benchmark,
            args.expected_questions or None,
        )
        with _connect_database() as connection:
            report = grade_benchmark(benchmark, connection, args.timeout_ms)
    except psycopg.Error as exc:
        parser.exit(2, f"Database error: {exc}\n")
    except (BenchmarkFormatError, OSError, json.JSONDecodeError, RuntimeError) as exc:
        parser.exit(2, f"Error: {exc}\n")

    rendered = json.dumps(report, indent=2, ensure_ascii=False)
    print(rendered)
    if args.output:
        try:
            args.output.write_text(rendered + "\n", encoding="utf-8")
        except OSError as exc:
            parser.exit(2, f"Could not write report: {exc}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
