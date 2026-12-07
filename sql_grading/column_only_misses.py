"""Find strict-grader misses that return the right rows with different columns.

A miss is "column-only" when both queries return the same number of rows and the
narrower result equals the wider one projected onto matching columns.
Usage: python sql_grading/column_only_misses.py RUN.json GRADES.json OUT.json
"""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row

from sql_grading.grade_sql import _json_value, execute_read_only


def _columns(rows: list[dict[str, Any]]) -> list[str]:
    return list(rows[0].keys()) if rows else []


def _column_values(rows: list[dict[str, Any]], column: str) -> Counter[str]:
    return Counter(json.dumps(_json_value(row[column]), sort_keys=True) for row in rows)


def _project(rows: list[dict[str, Any]], columns: list[str]) -> Counter[str]:
    return Counter(json.dumps([_json_value(row[c]) for c in columns], sort_keys=True) for row in rows)


def column_only(gold: list[dict[str, Any]], pred: list[dict[str, Any]]) -> bool:
    if not gold or not pred or len(gold) != len(pred):
        return False
    small, large = (gold, pred) if len(_columns(gold)) <= len(_columns(pred)) else (pred, gold)
    mapping: list[str] = []
    for column in _columns(small):
        values = _column_values(small, column)
        match = next(
            (c for c in _columns(large) if c not in mapping and _column_values(large, c) == values),
            None,
        )
        if match is None:
            return False
        mapping.append(match)
    return _project(small, _columns(small)) == _project(large, mapping)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("grades", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()

    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
    bench = json.loads(args.run.read_text(encoding="utf-8"))
    grades = json.loads(args.grades.read_text(encoding="utf-8"))
    connection = psycopg.connect(os.environ["DATABASE_URL"], autocommit=True, row_factory=dict_row)

    def run(query: str) -> tuple[list[dict[str, Any]] | None, str | None]:
        try:
            return execute_read_only(connection, query, 5000), None
        except psycopg.Error as exc:
            return None, str(exc).splitlines()[0]

    misses = []
    for prompt in bench["prompts"]:
        correct = {r["id"]: r["correct"] for r in grades["prompts"][prompt]["question_results"]}
        for question in bench["questions"]:
            if correct[question["id"]]:
                continue
            attempt = question["runs"][prompt]
            gold, _ = run(question["gold_sql"])
            pred, error = run(attempt["sql"]) if attempt.get("sql") else (None, "no sql")
            misses.append({
                "prompt": prompt,
                "id": question["id"],
                "difficulty": question["difficulty"],
                "column_only": not error and column_only(gold, pred),
                "gold_rows": len(gold),
                "pred_rows": None if pred is None else len(pred),
                "error": error,
                "sql": attempt.get("sql") or attempt.get("refused_sql"),
            })
    args.output.write_text(json.dumps(misses, indent=1), encoding="utf-8")
    print(Counter((m["prompt"], m["column_only"]) for m in misses))


if __name__ == "__main__":
    main()
