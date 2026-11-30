"""Shared PostgreSQL connection factory."""

import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row

load_dotenv(Path(__file__).resolve().parents[1] / ".env")
DATABASE_URL = os.environ["DATABASE_URL"]


def db():
    # The connection context commits on success and rolls back on exceptions.
    return psycopg.connect(DATABASE_URL, row_factory=dict_row)


LLM_ROLES = {False: "hokierec_llm_public", True: "hokierec_llm_full"}


def llm_db(full: bool):
    # Runs LLM-written SQL as a read-only role; full adds the admin-only tables (db/llm_readonly.sql)
    url = make_conninfo(DATABASE_URL, user=LLM_ROLES[full], password=os.environ["LLM_DB_PASSWORD"])
    return psycopg.connect(url, row_factory=dict_row, autocommit=True)
