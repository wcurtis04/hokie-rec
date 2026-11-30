"""Bring an existing database up to date: auth tables, roster rules, and the Phase III schema."""

import os
from pathlib import Path

from psycopg import sql

from database import LLM_ROLES, db

ROOT = Path(__file__).resolve().parents[1]


def ensure_llm_roles(conn):
    # Read-only login roles that run LLM-written SQL for the Ask feature (db/llm_readonly.sql)
    password = os.environ.get("LLM_DB_PASSWORD")
    if not password:
        raise RuntimeError("LLM_DB_PASSWORD is not set. Add it to the project .env (see .env.example).")
    for role in LLM_ROLES.values():
        exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone()
        conn.execute(sql.SQL("{} ROLE {} LOGIN PASSWORD {}").format(
            sql.SQL("ALTER" if exists else "CREATE"), sql.Identifier(role), sql.Literal(password)))
        conn.execute(sql.SQL("ALTER ROLE {} SET default_transaction_read_only = on").format(sql.Identifier(role)))
        conn.execute(sql.SQL("ALTER ROLE {} SET statement_timeout = '5s'").format(sql.Identifier(role)))
    conn.execute((ROOT / "db" / "llm_readonly.sql").read_text())


def migrate():
    with db() as conn:
        for name in ("auth.sql", "roster.sql", "phase3.sql", "final_features.sql"):
            conn.execute((ROOT / "db" / name).read_text())
        ensure_llm_roles(conn)


if __name__ == "__main__":
    migrate()
    print("Auth tables, roster rules, the Phase III schema, final feature updates, and the Ask read-only roles are ready. Existing data was preserved.")
