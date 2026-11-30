"""Ask Hokie Rec (text-to-SQL) tests; every write stays in a disposable schema."""

import unittest
import uuid
from pathlib import Path

import psycopg
from psycopg import sql as pgsql
from psycopg.conninfo import make_conninfo

import database
from migrate import ensure_llm_roles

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


if __name__ == "__main__":
    unittest.main()
