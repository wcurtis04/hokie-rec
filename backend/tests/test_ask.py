"""Ask Hokie Rec (text-to-SQL) tests; every write stays in a disposable schema."""

import json
import os
import re
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import psycopg
from psycopg import sql as pgsql
from psycopg.conninfo import make_conninfo

from fastapi.testclient import TestClient

import database
import text_to_sql
from main import app
from routers import ask as ask_router
from routers.auth import password_hasher
from migrate import ensure_llm_roles
from text_to_sql import AskError, EXAMPLES, build_prompt, check_select, extract_sql, run_sql, schema_text

PASSWORD = "Ask test password"
PLAYER, ADMIN = "simvt0001", "simvt0133"
BASE_URL = None
TEST_SCHEMA = "hokie_ask_test_" + uuid.uuid4().hex


def setUpModule():
    global BASE_URL
    if not os.environ.get("LLM_DB_PASSWORD"):
        raise unittest.SkipTest("LLM_DB_PASSWORD is not set; see .env.example")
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
            conn.execute("INSERT INTO UserCredentials (user_id, password_hash) SELECT user_id, %s FROM Users "
                         "WHERE vt_pid = ANY(%s)", (password_hasher.hash(PASSWORD), [PLAYER, ADMIN]))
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


class MigrateTest(unittest.TestCase):
    def test_missing_password_skips_roles_instead_of_failing(self):
        with patch.dict(os.environ), database.db() as conn:
            os.environ.pop("LLM_DB_PASSWORD")
            self.assertFalse(ensure_llm_roles(conn))
            self.assertEqual(conn.execute("SELECT 1 AS ok").fetchone()["ok"], 1)  # transaction still usable


class RoleTest(unittest.TestCase):
    def test_public_cannot_read_private_columns(self):
        for query in ("SELECT email FROM Users", "SELECT * FROM IncidentReport",
                      "SELECT * FROM UserCredentials", "SELECT submitted_by FROM LatestScoreReport",
                      "SELECT role FROM Users", "SELECT first_name FROM Users",
                      "SELECT joined_at FROM RosterMembership"):
            with self.subTest(query=query):
                self.assertTrue(denied(False, query))

    def test_public_reads_public_data(self):
        with database.llm_db(False) as conn:
            self.assertTrue(conn.execute("SELECT first_name FROM PublicPlayer LIMIT 1").fetchall())
            self.assertTrue(conn.execute("SELECT status FROM RosterMembership LIMIT 1").fetchall())
            self.assertTrue(conn.execute("SELECT league_name FROM LeagueView LIMIT 1").fetchall())
            self.assertTrue(conn.execute("SELECT home_score FROM LatestScoreReport LIMIT 1").fetchall())

    def test_public_names_only_for_roster_members_and_captains(self):
        with database.db() as conn:
            expected = {r["user_id"] for r in conn.execute(
                "SELECT user_id FROM RosterMembership UNION SELECT captain_id FROM Team").fetchall()}
            admin = conn.execute("SELECT user_id FROM Users WHERE vt_pid = %s", (ADMIN,)).fetchone()["user_id"]
        with database.llm_db(False) as conn:
            visible = {r["user_id"] for r in conn.execute("SELECT user_id FROM PublicPlayer").fetchall()}
        self.assertEqual(visible, expected)
        self.assertNotIn(admin, visible)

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

    def test_run_sql_streams_only_needed_rows(self):
        # Each row sleeps 10 ms: buffering all 1,000 rows would take 10 s and hit the 5 s timeout
        query = "SELECT g FROM (SELECT g, pg_sleep(0.01) FROM generate_series(1, 1000) g) s"
        with database.llm_db(False) as conn:
            result = run_sql(conn, query, limit=3)
        self.assertEqual([r[0] for r in result["rows"]], [1, 2, 3])
        self.assertTrue(result["truncated"])

    def test_ask_releases_connection_during_llm_call(self):
        seen = {}
        real_build = text_to_sql.build_prompt

        def build(condition, conn):
            seen["conn"] = conn
            return real_build(condition, conn)

        def generate(messages, question):
            seen["closed_during_call"] = seen["conn"].closed
            return "SELECT 1 AS n"

        with patch.object(text_to_sql, "build_prompt", build), patch.object(text_to_sql, "generate_sql", generate):
            result = text_to_sql.ask("anything", "A", full=False)
        self.assertTrue(seen["closed_during_call"])
        self.assertEqual(result["rows"], [[1]])

    def test_ask_records_sql_error(self):
        with patch.object(text_to_sql, "generate_sql", return_value="SELECT nope FROM Team"):
            result = text_to_sql.ask("anything", "A", full=False)
        self.assertEqual(result["sql"], "SELECT nope FROM Team")
        self.assertIn("nope", result["error"])
        self.assertGreaterEqual(result["latency_seconds"], 0)


client = TestClient(app, headers={"X-Requested-With": "HokieRec"})


class AskApiTest(unittest.TestCase):
    def setUp(self):
        client.cookies.clear()
        with database.db() as conn:
            conn.execute("DELETE FROM AuthLoginAttempt")

    def sign_in(self, pid):
        response = client.post("/api/auth/login", json={"vt_pid": pid, "password": PASSWORD})
        self.assertEqual(response.status_code, 200, response.text)

    def ask(self, generated, condition="A"):
        with patch.object(text_to_sql, "generate_sql", return_value=generated):
            return client.post("/api/ask", json={"question": "anything", "condition": condition})

    def test_requires_sign_in(self):
        self.assertEqual(self.ask("SELECT 1").status_code, 401)

    def test_player_uses_public_role(self):
        self.sign_in(PLAYER)
        response = self.ask("SELECT email FROM Users")
        self.assertEqual(response.status_code, 200)
        self.assertIn("permission denied", response.json()["error"])
        self.assertEqual(response.json()["rows"], [])

    def test_admin_uses_full_role(self):
        self.sign_in(ADMIN)
        response = self.ask("SELECT incident_id FROM IncidentReport")
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["error"])
        self.assertEqual(response.json()["columns"], ["incident_id"])

    def test_admin_still_cannot_read_secrets(self):
        self.sign_in(ADMIN)
        self.assertIn("permission denied", self.ask("SELECT password_hash FROM UserCredentials").json()["error"])

    def test_write_sql_refused(self):
        self.sign_in(ADMIN)
        with database.db() as conn:
            before = conn.execute("SELECT COUNT(*) AS n FROM Team").fetchone()["n"]
        response = self.ask("DELETE FROM Team")
        self.assertEqual(response.status_code, 422)
        with database.db() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM Team").fetchone()["n"], before)

    def test_bad_condition_is_422(self):
        self.sign_in(PLAYER)
        self.assertEqual(self.ask("SELECT 1", condition="D").status_code, 422)

    def test_llm_down_is_502(self):
        self.sign_in(PLAYER)
        with patch.object(text_to_sql, "generate_sql", side_effect=text_to_sql.LlmUnavailable("off VPN")):
            response = client.post("/api/ask", json={"question": "anything", "condition": "A"})
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json()["detail"], "off VPN")

    def test_rate_limited(self):
        self.sign_in(PLAYER)
        with patch.object(ask_router, "RATE_LIMIT", 2):
            codes = [self.ask("SELECT 1").status_code for _ in range(3)]
        self.assertEqual(codes, [200, 200, 429])


if __name__ == "__main__":
    unittest.main()
