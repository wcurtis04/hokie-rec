"""Ask Hokie Rec (text-to-SQL) tests; every write stays in a disposable schema."""

import json
import re
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import psycopg
from psycopg import sql as pgsql
from psycopg.conninfo import make_conninfo

import database
import text_to_sql
from migrate import ensure_llm_roles
from text_to_sql import AskError, EXAMPLES, build_prompt, check_select, extract_sql, run_sql, schema_text

BASE_URL = None
TEST_SCHEMA = "hokie_ask_test_" + uuid.uuid4().hex


def setUpModule():
    global BASE_URL
    BASE_URL = database.DATABASE_URL
    with psycopg.connect(BASE_URL) as conn:
        conn.execute(pgsql.SQL("CREATE SCHEMA {}").format(pgsql.Identifier(TEST_SCHEMA)))
    database.DATABASE_URL = make_conninfo(BASE_URL, options=f"-c search_path={TEST_SCHEMA}")
    try:
        root = Path(__file__).resolve().parents[2]
        with database.db() as conn:
            for name in ("schema", "auth", "roster", "phase3", "final_features", "seed"):
                conn.execute((root / f"db/{name}.sql").read_text())
            ensure_llm_roles(conn)
    except Exception:
        tearDownModule()
        raise


def tearDownModule():
    if BASE_URL is not None:
        with psycopg.connect(BASE_URL) as conn:
            conn.execute(pgsql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(pgsql.Identifier(TEST_SCHEMA)))
        database.DATABASE_URL = BASE_URL


def denied(full, query):
    with database.llm_db(full) as conn:
        try:
            conn.execute(query)
        except psycopg.errors.InsufficientPrivilege:
            return True
    return False


class RoleTest(unittest.TestCase):
    def test_public_cannot_read_private_columns(self):
        for query in ("SELECT email FROM Users", "SELECT * FROM IncidentReport",
                      "SELECT * FROM UserCredentials", "SELECT submitted_by FROM LatestScoreReport",
                      "SELECT role FROM Users"):
            with self.subTest(query=query):
                self.assertTrue(denied(False, query))

    def test_public_reads_public_data(self):
        with database.llm_db(False) as conn:
            self.assertTrue(conn.execute("SELECT first_name FROM Users LIMIT 1").fetchall())
            self.assertTrue(conn.execute("SELECT league_name FROM LeagueView LIMIT 1").fetchall())
            self.assertTrue(conn.execute("SELECT home_score FROM LatestScoreReport LIMIT 1").fetchall())

    def test_full_reads_admin_data_not_secrets(self):
        with database.llm_db(True) as conn:
            self.assertTrue(conn.execute("SELECT incident_id FROM IncidentReport LIMIT 1").fetchall())
            self.assertTrue(conn.execute("SELECT role FROM Users LIMIT 1").fetchall())
        for query in ("SELECT email FROM Users", "SELECT * FROM AuthSession", "SELECT vt_pid FROM Users"):
            with self.subTest(query=query):
                self.assertTrue(denied(True, query))

    def test_roles_cannot_write(self):
        for full in (False, True):
            with self.subTest(full=full), database.llm_db(full) as conn:
                with self.assertRaises((psycopg.errors.ReadOnlySqlTransaction, psycopg.errors.InsufficientPrivilege)):
                    conn.execute("DELETE FROM Team")


def normalize(text):
    return re.sub(r"\s+", " ", text).strip().casefold()


class TextToSqlTest(unittest.TestCase):
    def test_extract_sql_from_fenced_block(self):
        self.assertEqual(extract_sql("```sql\nSELECT 1;\n```"), "SELECT 1")

    def test_extract_sql_from_prose(self):
        self.assertEqual(extract_sql("Here you go: SELECT 2"), "SELECT 2")

    def test_extract_sql_without_sql_is_error(self):
        with self.assertRaises(AskError):
            extract_sql("I can't answer that.")

    def test_check_select_rejects_non_selects(self):
        for query in ("SELECT 1; DROP TABLE Team", "DELETE FROM Team",
                      "WITH x AS (DELETE FROM Team RETURNING *) SELECT * FROM x",
                      "UPDATE Team SET team_name = 'x'", ""):
            with self.subTest(query=query), self.assertRaises(AskError):
                check_select(query)

    def test_check_select_allows_comment_and_cte(self):
        check_select("-- note\nWITH x AS (SELECT 1) SELECT * FROM x")

    def test_examples_not_in_bank(self):
        bank = json.loads((Path(__file__).resolve().parents[2] / "sql_grading/question_bank.json").read_text())
        questions = {normalize(q["question"]) for q in bank["questions"]}
        self.assertEqual(len(EXAMPLES), 5)
        for question, _ in EXAMPLES:
            self.assertNotIn(normalize(question), questions)

    def test_examples_run_on_public_role(self):
        with database.llm_db(False) as conn:
            for question, query in EXAMPLES:
                with self.subTest(question=question):
                    self.assertIn("columns", run_sql(conn, query))

    def test_schema_text_hides_email(self):
        with database.llm_db(False) as conn:
            text = schema_text(conn).casefold()
        self.assertIn("first_name", text)
        self.assertNotIn("email", text)
        self.assertNotIn("usercredentials", text)

    def test_prompt_conditions(self):
        with database.llm_db(False) as conn:
            team = conn.execute("SELECT team_name FROM Team ORDER BY team_id LIMIT 1").fetchone()["team_name"]
            prompts = {c: build_prompt(c, conn)[0]["content"] for c in ("A", "B", "C")}
        self.assertNotIn(team, prompts["A"])
        self.assertNotIn(EXAMPLES[0][0], prompts["A"])
        self.assertIn(team, prompts["B"])
        self.assertIn(EXAMPLES[0][0], prompts["C"])

    def test_run_sql_truncates(self):
        with database.llm_db(False) as conn:
            result = run_sql(conn, "SELECT generate_series(1, 500) AS n", limit=200)
        self.assertEqual(len(result["rows"]), 200)
        self.assertTrue(result["truncated"])
        self.assertEqual(result["columns"], ["n"])

    def test_ask_records_sql_error(self):
        with patch.object(text_to_sql, "generate_sql", return_value="SELECT nope FROM Team"):
            result = text_to_sql.ask("anything", "A", full=False)
        self.assertEqual(result["sql"], "SELECT nope FROM Team")
        self.assertIn("nope", result["error"])
        self.assertGreaterEqual(result["latency_seconds"], 0)


if __name__ == "__main__":
    unittest.main()
