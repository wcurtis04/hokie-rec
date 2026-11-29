import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from sql_grading.grade_sql import (
    BenchmarkFormatError,
    execute_read_only,
    grade_benchmark,
    load_benchmark,
    rows_as_multiset,
)


def benchmark_fixture():
    prompts = ["prompt_a", "prompt_b", "prompt_c"]
    question = {
        "id": "q1",
        "question": "How many teams are there?",
        "difficulty": "easy",
        "gold_sql": "SELECT COUNT(*) AS team_count FROM Team",
        "runs": {
            prompt: {
                "sql": "SELECT COUNT(*) AS team_count FROM Team",
                "latency_seconds": 1.0,
            }
            for prompt in prompts
        },
    }
    return {"prompts": prompts, "questions": [question]}


class BenchmarkFormatTest(unittest.TestCase):
    def test_loads_valid_benchmark(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "benchmark.json"
            path.write_text(json.dumps(benchmark_fixture()), encoding="utf-8")
            result = load_benchmark(path, expected_questions=1)
        self.assertEqual(len(result["questions"]), 1)

    def test_requires_exact_question_count_and_all_prompt_runs(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "benchmark.json"
            path.write_text(json.dumps(benchmark_fixture()), encoding="utf-8")
            with self.assertRaisesRegex(BenchmarkFormatError, "Expected 2 questions"):
                load_benchmark(path, expected_questions=2)

            invalid = benchmark_fixture()
            del invalid["questions"][0]["runs"]["prompt_c"]
            path.write_text(json.dumps(invalid), encoding="utf-8")
            with self.assertRaisesRegex(BenchmarkFormatError, "exactly one run"):
                load_benchmark(path, expected_questions=1)

    def test_rejects_unknown_error_category(self):
        invalid = benchmark_fixture()
        invalid["questions"][0]["runs"]["prompt_a"]["error_type"] = "bad_group_by"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "benchmark.json"
            path.write_text(json.dumps(invalid), encoding="utf-8")
            with self.assertRaisesRegex(BenchmarkFormatError, "error_type"):
                load_benchmark(path, expected_questions=1)


class QuestionBankTest(unittest.TestCase):
    def test_question_bank_has_40_complete_unique_questions(self):
        path = Path(__file__).resolve().parents[1] / "question_bank.json"
        questions = json.loads(path.read_text(encoding="utf-8"))["questions"]

        self.assertEqual(len(questions), 40)
        self.assertEqual(len({question["id"] for question in questions}), 40)
        self.assertTrue(
            all(
                question["difficulty"] in {"easy", "medium", "hard"}
                and question["question"].strip()
                and question["gold_sql"].strip()
                for question in questions
            )
        )


class ResultComparisonTest(unittest.TestCase):
    def test_ignores_row_order_but_preserves_duplicate_rows(self):
        self.assertEqual(
            rows_as_multiset([{"id": 2}, {"id": 1}, {"id": 1}]),
            rows_as_multiset([{"id": 1}, {"id": 1}, {"id": 2}]),
        )
        self.assertNotEqual(
            rows_as_multiset([{"id": 1}, {"id": 1}]),
            rows_as_multiset([{"id": 1}]),
        )

    def test_queries_execute_in_read_only_timed_transactions(self):
        connection = MagicMock()
        connection.execute.return_value.fetchall.return_value = [{"value": 1}]

        result = execute_read_only(connection, "SELECT 1 AS value", timeout_ms=1000)

        self.assertEqual(result, [{"value": 1}])
        connection.execute.assert_any_call("SET TRANSACTION READ ONLY")
        connection.execute.assert_any_call(
            "SELECT set_config('statement_timeout', %s, true)", ("1000ms",)
        )
        connection.execute.assert_any_call("SELECT 1 AS value", prepare=True)

    def test_reports_difficulty_latency_and_manual_error_categories(self):
        benchmark = benchmark_fixture()
        benchmark["questions"][0]["runs"]["prompt_b"]["sql"] = "SELECT 0"
        benchmark["questions"][0]["runs"]["prompt_b"]["error_type"] = "bad_filter"

        def fake_execute(_connection, query, _timeout_ms):
            return [{"count": 1}] if query.startswith("SELECT COUNT") else [{"count": 0}]

        with patch("sql_grading.grade_sql.execute_read_only", side_effect=fake_execute):
            report = grade_benchmark(benchmark, connection=object())

        self.assertEqual(report["prompts"]["prompt_a"]["accuracy"], 1)
        prompt_b = report["prompts"]["prompt_b"]
        self.assertEqual(prompt_b["accuracy"], 0)
        self.assertEqual(prompt_b["accuracy_by_difficulty"]["easy"]["accuracy"], 0)
        self.assertEqual(prompt_b["median_latency_seconds"], 1.0)
        self.assertEqual(prompt_b["error_types"]["Bad filter"]["count"], 1)
        self.assertEqual(prompt_b["question_results"][0]["error_type"], "bad_filter")


if __name__ == "__main__":
    unittest.main()
