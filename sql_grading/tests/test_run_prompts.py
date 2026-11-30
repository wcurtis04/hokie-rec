import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sql_grading import grade_sql, run_prompts


class RunPromptsTest(unittest.TestCase):
    def test_output_is_valid_grader_input(self):
        questions = [
            {"id": "q01", "difficulty": "easy", "question": "Q1?", "gold_sql": "SELECT 1"},
            {"id": "q02", "difficulty": "hard", "question": "Q2?", "gold_sql": "SELECT 2"},
        ]
        replies = iter([
            {"sql": "SELECT 1", "latency_seconds": 1.5, "error": None},
            run_prompts.text_to_sql.AskError("refused", "DELETE FROM Team"),
            run_prompts.text_to_sql.LlmUnavailable("off VPN"),
        ] + [{"sql": "SELECT 2", "latency_seconds": 2.0, "error": "boom"}] * 3)

        def fake_ask(question, condition, full):
            self.assertTrue(full)
            reply = next(replies)
            if isinstance(reply, Exception):
                raise reply
            return reply

        with tempfile.TemporaryDirectory() as tmp, patch.object(run_prompts.text_to_sql, "ask", fake_ask):
            path = Path(tmp) / "bench.json"
            run_prompts.run(questions, path, prompt_text={"prompt_a": "x"})
            data = json.loads(path.read_text())
            grade_sql.load_benchmark(path, None)  # raises if the grader can't read it

        self.assertEqual(data["prompts"], ["prompt_a", "prompt_b", "prompt_c"])
        q1 = data["questions"][0]["runs"]
        self.assertEqual(q1["prompt_a"]["sql"], "SELECT 1")
        self.assertIsNone(q1["prompt_b"]["sql"])  # the grader runs `sql` as the main user, so refused SQL stays out
        self.assertEqual(q1["prompt_b"]["refused_sql"], "DELETE FROM Team")
        self.assertEqual(q1["prompt_b"]["generation_error"], "refused")
        self.assertIsNone(q1["prompt_c"]["sql"])
        self.assertIn("off VPN", q1["prompt_c"]["generation_error"])
        self.assertEqual(data["questions"][1]["runs"]["prompt_a"]["execution_error"], "boom")
        self.assertIn("model", data)
        self.assertIn("run_date", data)


if __name__ == "__main__":
    unittest.main()
