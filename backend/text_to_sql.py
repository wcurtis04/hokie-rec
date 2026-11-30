"""Ask Hokie Rec: an LLM (ARC) writes a SELECT for a question; it runs on a read-only role.

Shared by POST /api/ask and sql_grading/run_prompts.py so the evaluation measures the real feature.
"""

import json
import os
import re
import time
import urllib.error
import urllib.request

import psycopg
from psycopg import sql
from psycopg.rows import tuple_row

from database import llm_db

CONDITIONS = ("A", "B", "C")
MAX_ROWS = 200

INSTRUCTIONS = (
    "You write PostgreSQL queries for Hokie Rec, a university intramural sports league app. "
    "Answer the user's question with exactly one read-only SELECT statement (a WITH clause is fine). "
    "Use only the tables and columns listed below. Reply with the query in a ```sql block and nothing else."
)

# Prompt C's worked examples. None of them is in sql_grading/question_bank.json (a test checks this).
EXAMPLES = [
    ("Which leagues are in the Fall 2026 term?",
     "SELECT league_id, league_name FROM LeagueView WHERE term = 'Fall 2026' ORDER BY league_name"),
    ("Which leagues are open for registration right now?",
     "SELECT league_id, league_name FROM LeagueView WHERE NOW() BETWEEN reg_open_at AND reg_close_at "
     "ORDER BY league_name"),
    ("How many home games has each team been scheduled for?",
     "SELECT t.team_name, COUNT(g.game_id) AS home_games FROM Team t LEFT JOIN Game g ON g.home_team_id = t.team_id "
     "GROUP BY t.team_id, t.team_name ORDER BY t.team_name"),
    ("Which completed games were decided by a forfeit, and which team forfeited?",
     "SELECT g.game_id, ft.team_name AS forfeiting_team FROM Game g "
     "JOIN LatestScoreReport s ON s.game_id = g.game_id JOIN Team ft ON ft.team_id = s.forfeit_team_id "
     "WHERE g.status = 'completed' ORDER BY g.game_id"),
    ("Which sport allows the largest roster?",
     "SELECT sport_name, max_roster_size FROM Sport ORDER BY max_roster_size DESC LIMIT 1"),
]

# shortcut: keyword scan can refuse a SELECT that mentions e.g. a column or string named "update";
# upgrade to a SQL parser if that shows up in the eval. The read-only role is the real guard.
WRITE_WORDS = re.compile(
    r"\b(insert|update|delete|merge|truncate|alter|drop|create|grant|revoke|copy|call|do|vacuum|lock)\b", re.I)


class AskError(Exception):
    """A question or model reply that can't become a safe query; the message is safe to show."""

    def __init__(self, message, sql=None):
        super().__init__(message)
        self.sql = sql


class LlmUnavailable(Exception):
    """ARC could not be reached or refused the request (for example, off the VT VPN)."""


def extract_sql(reply: str) -> str:
    fenced = re.search(r"```(?:sql)?\s*(.*?)```", reply or "", re.S | re.I)
    text = fenced.group(1) if fenced else reply or ""
    start = re.search(r"\b(select|with)\b", text, re.I)
    if not start:
        raise AskError("The model did not return a SQL query. Try rephrasing the question.")
    return text[start.start():].strip().rstrip(";").strip()


def check_select(query: str) -> None:
    text = re.sub(r"--[^\n]*|/\*.*?\*/", " ", query or "", flags=re.S).strip().rstrip(";").strip()
    if not re.match(r"(select|with)\b", text, re.I):
        raise AskError("Only SELECT queries can be run.", query)
    if ";" in text:
        raise AskError("Only a single SELECT statement can be run.", query)
    if WRITE_WORDS.search(text):
        raise AskError("The generated query tries to change data, so it was not run.", query)


def _tables(conn):
    rows = conn.execute("""
        SELECT c.table_name, c.column_name, c.data_type
        FROM information_schema.columns c
        WHERE c.table_schema = current_schema()
          AND EXISTS (SELECT 1 FROM information_schema.column_privileges p
                      WHERE p.table_schema = c.table_schema AND p.table_name = c.table_name
                        AND p.column_name = c.column_name AND p.privilege_type = 'SELECT'
                        AND p.grantee IN (current_user, 'PUBLIC'))
        ORDER BY c.table_name, c.ordinal_position
    """).fetchall()
    tables = {}
    for row in rows:
        tables.setdefault(row["table_name"], []).append((row["column_name"], row["data_type"]))
    return tables


def schema_text(conn) -> str:
    return "\n".join(f"{table}({', '.join(f'{c} {t}' for c, t in cols)})" for table, cols in _tables(conn).items())


def _sample_rows(conn) -> str:
    parts = []
    for table, cols in _tables(conn).items():
        names = [c for c, _ in cols]
        rows = conn.execute(sql.SQL("SELECT {} FROM {} ORDER BY 1 LIMIT 3").format(
            sql.SQL(", ").join(map(sql.Identifier, names)), sql.Identifier(table))).fetchall()
        lines = [" | ".join(names)] + [" | ".join(str(r[c]) for c in names) for r in rows]
        parts.append(f"{table}:\n" + "\n".join(lines))
    return "\n\n".join(parts)


def build_prompt(condition: str, conn) -> list[dict]:
    if condition not in CONDITIONS:
        raise AskError(f"Unknown prompt condition {condition!r}; use A, B or C.")
    system = f"{INSTRUCTIONS}\n\nSchema (table(column type, ...)):\n{schema_text(conn)}"
    if condition == "B":
        system += f"\n\nThree sample rows from each table:\n{_sample_rows(conn)}"
    if condition == "C":
        system += "\n\nExample questions and their SQL:\n" + "\n\n".join(
            f"Question: {q}\n```sql\n{s}\n```" for q, s in EXAMPLES)
    return [{"role": "system", "content": system}]


def generate_sql(messages: list[dict], question: str) -> str:
    base = os.environ.get("ARC_LLM_BASE_URL", "https://llm-api.arc.vt.edu/api/v1").rstrip("/")
    key = os.environ.get("ARC_LLM_API_KEY")
    if not key:
        raise LlmUnavailable("ARC_LLM_API_KEY is not set on the server.")
    body = json.dumps({
        "model": os.environ.get("ARC_LLM_MODEL", "gpt-oss-120b"),
        "messages": messages + [{"role": "user", "content": question}],
        "temperature": 0,
        "max_tokens": 2000,  # gpt-oss reasoning tokens count against this
    }).encode()
    request = urllib.request.Request(f"{base}/chat/completions", data=body, headers={
        "Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": "hokie-rec"})
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            reply = json.load(response)["choices"][0]["message"].get("content")
    except urllib.error.HTTPError as e:
        raise LlmUnavailable(f"ARC LLM returned HTTP {e.code}: {e.read(300).decode(errors='replace').strip()}") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise LlmUnavailable(f"Could not reach ARC LLM: {e}") from e
    except (KeyError, IndexError, ValueError) as e:
        raise LlmUnavailable("ARC LLM sent a response in an unexpected format.") from e
    return extract_sql(reply)


def run_sql(conn, query: str, limit: int = MAX_ROWS) -> dict:
    check_select(query)
    with conn.transaction():
        conn.execute("SET TRANSACTION READ ONLY")
        # Server-side cursor: only limit + 1 rows ever reach the app, however large the result
        with conn.cursor("ask", row_factory=tuple_row) as cursor:
            cursor.execute(query)
            rows = cursor.fetchmany(limit + 1)
            columns = [d.name for d in cursor.description] if cursor.description else []
    return {"columns": columns, "rows": [list(r) for r in rows[:limit]], "truncated": len(rows) > limit}


def ask(question: str, condition: str, full: bool) -> dict:
    question = (question or "").strip()
    if not question:
        raise AskError("Type a question first.")
    start = time.perf_counter()
    with llm_db(full) as conn:  # closed before the ARC call, which can take up to 90 s
        messages = build_prompt(condition, conn)
    query = generate_sql(messages, question)
    result, error = {"columns": [], "rows": [], "truncated": False}, None
    try:
        with llm_db(full) as conn:
            result = run_sql(conn, query)
    except psycopg.Error as e:
        error = e.diag.message_primary or str(e)
    latency = time.perf_counter() - start
    return {"sql": query, **result, "latency_seconds": round(latency, 3), "error": error}
