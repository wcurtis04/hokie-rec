# Ask Hokie Rec Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A signed-in user types a question, ARC LLM writes a SELECT, and Hokie Rec runs it on a read-only role and shows the SQL and results. A runner records 40 × 3 prompt runs for the grader.

**Architecture:** `backend/text_to_sql.py` holds the prompts, the ARC call, the SQL guard and execution. `routers/ask.py` and `sql_grading/run_prompts.py` both call it. Two LOGIN roles (`hokierec_llm_public`, `hokierec_llm_full`) are created by `migrate.py` and granted in `db/llm_readonly.sql`.

**Tech Stack:** FastAPI, psycopg 3, PostgreSQL 17, React + TypeScript + Vite, stdlib `urllib` for ARC.

**Spec:** `docs/superpowers/specs/2026-11-30-ask-hokie-rec-design.md`

## Global Constraints

- ARC: `ARC_LLM_BASE_URL=https://llm-api.arc.vt.edu/api/v1`, `ARC_LLM_MODEL=gpt-oss-120b`, key in `ARC_LLM_API_KEY`. VPN required. No new Python or npm dependency.
- Role password comes from a new `.env` variable, `LLM_DB_PASSWORD`. Both roles use it. `.env.example` gets a placeholder.
- Generated SQL: a single SELECT or WITH statement, READ ONLY transaction, `statement_timeout` 5 s, app returns at most 200 rows.
- Public role: Sport, League, LeagueView, Team, RosterMembership, Facility, Game, `Users(user_id, first_name, last_name)`, `LatestScoreReport(game_id, home_score, away_score, forfeit_team_id)`. Full role: public plus all of LatestScoreReport, ScoreReport, OfficiatingAssignment, IncidentReport, MembershipPeriod, `Users(role, is_active)`.
- Never reachable: UserCredentials, AuthSession, AuthLoginAttempt, `Users.email/phone/vt_pid/suspended_until`.
- Ask requires sign-in. Admins use the full role, everyone else the public role.
- Backend tests use the existing disposable-schema pattern in `backend/tests/test_main.py` and run from `backend/` with `.venv/bin/python -m unittest`.

## Review Focus

1. The model replies with prose, a fenced block, or a trailing `;`: extract the SQL, and if there is none, return a readable error rather than a 500. Tested in Task 2.
2. ARC is unreachable (off VPN, 403/429/timeout): `/api/ask` returns 502 with ARC's message, not 500. Tested in Task 3.
3. A generated query hits a permission error or the timeout: return `error` with the SQL still shown, status 200. Tested in Task 3.
4. A huge result: `truncated: true` and 200 rows. Tested in Task 2.
5. The roles must see the test schema (search_path is inherited from `DATABASE_URL` options): grants are applied with `current_schema()`. Tested in Task 1.

---

### Task 1: Read-only roles

**Files:**
- Create: `db/llm_readonly.sql`
- Modify: `backend/migrate.py`, `backend/database.py`, `.env.example`
- Test: `backend/tests/test_ask.py` (new; copies `setUpModule`/`tearDownModule` from test_main and also applies `llm_readonly.sql` via `ensure_llm_roles`)

**Interfaces:**
- Produces: `migrate.ensure_llm_roles(conn) -> None` (creates or alters both roles with `LLM_DB_PASSWORD`, then executes `db/llm_readonly.sql`); `database.llm_db(full: bool) -> psycopg.Connection` (dict_row, `autocommit=True`, conninfo = `DATABASE_URL` with user and password swapped in through `psycopg.conninfo.make_conninfo`).

- [ ] **Step 1: Write the failing tests** in `RoleTest`:
  - `test_public_cannot_read_private_columns`: on `llm_db(False)`, `SELECT email FROM Users`, `SELECT * FROM IncidentReport`, `SELECT * FROM UserCredentials` and `SELECT submitted_by FROM LatestScoreReport` each raise `psycopg.errors.InsufficientPrivilege`.
  - `test_public_reads_public_data`: `SELECT first_name FROM Users LIMIT 1` and `SELECT league_name FROM LeagueView LIMIT 1` return rows.
  - `test_full_reads_admin_data_not_secrets`: `llm_db(True)` reads IncidentReport and `Users.role`, but `Users.email` and `AuthSession` raise InsufficientPrivilege.
  - `test_roles_cannot_write`: `DELETE FROM Team` raises (ReadOnlySqlTransaction or InsufficientPrivilege) on both roles.
- [ ] **Step 2: Run** `.venv/bin/python -m unittest tests.test_ask -v`. Expected: ImportError or failures.
- [ ] **Step 3: Implement.** `llm_readonly.sql` revokes everything from both roles in `current_schema()`, then grants USAGE on the schema plus the table, view and column privileges listed in Global Constraints. Use a `DO` block with `format('%I', current_schema())` for the schema grant so it works in test schemas. `ensure_llm_roles` uses `psycopg.sql.Literal` for the password, sets `default_transaction_read_only` and `statement_timeout = '5s'` with `ALTER ROLE ... SET`, and is called from `migrate()`. Fail with a clear message if `LLM_DB_PASSWORD` is unset.
- [ ] **Step 4: Run tests.** Expected: PASS. Also run `tests.test_main` and expect no new failures.
- [ ] **Step 5: Commit** `feat(ask): read-only LLM database roles`.

### Task 2: text_to_sql module

**Files:**
- Create: `backend/text_to_sql.py`
- Test: `backend/tests/test_ask.py` (`TextToSqlTest`)

**Interfaces:**
- Consumes: `llm_db(full)`.
- Produces:
  - `CONDITIONS = ("A", "B", "C")`
  - `class AskError(Exception)` for a bad question or reply (the message is safe to show)
  - `class LlmUnavailable(Exception)` for ARC network or HTTP failures
  - `extract_sql(reply: str) -> str` (takes the first fenced ```sql block, else the text from the first SELECT/WITH; strips trailing `;`; raises AskError if none)
  - `check_select(query: str) -> None` (raises AskError unless it is one statement starting with SELECT or WITH, ignoring comments and whitespace)
  - `schema_text(conn) -> str` (from `information_schema.column_privileges` for `current_user` in `current_schema()`)
  - `build_prompt(condition: str, conn) -> list[dict]` (chat messages; the system message holds schema plus B rows or C examples; `EXAMPLES` is a module-level list of 5 `(question, sql)` pairs)
  - `generate_sql(messages, question: str) -> str` (POST `{base}/chat/completions`, `temperature 0`, `max_tokens 2000`, timeout 90 s)
  - `run_sql(conn, query: str, limit: int = 200) -> dict` with `{columns, rows, truncated}` (`check_select` first; transaction READ ONLY; `fetchmany(limit + 1)`)
  - `ask(question: str, condition: str, full: bool) -> dict` with `{sql, columns, rows, truncated, latency_seconds, error}` (latency from before generate to after run; an SQL execution error goes into `error`, not raised)

- [ ] **Step 1: Write failing tests:**
  - `extract_sql("```sql\nSELECT 1;\n```") == "SELECT 1"`
  - `extract_sql("Here you go: SELECT 2") == "SELECT 2"`
  - `extract_sql("I can't")` raises AskError
  - `check_select` raises for `"SELECT 1; DROP TABLE Team"`, `"DELETE FROM Team"`, `"WITH x AS (DELETE FROM Team RETURNING *) SELECT * FROM x"`, and `"UPDATE Team SET team_name='x'"`
  - `check_select` allows `"-- note\nWITH x AS (SELECT 1) SELECT * FROM x"`
  - `test_examples_not_in_bank`: no `EXAMPLES` question (case-folded, whitespace-normalized) equals a `question_bank.json` question
  - `test_schema_text_hides_email`: `schema_text(llm_db(False))` contains `first_name` and not `email` or `usercredentials`
  - `test_prompt_conditions`: B's system text contains a sample `team_name`, C's contains `EXAMPLES[0][0]`, A's contains neither
  - `test_run_sql_truncates`: `run_sql(conn, "SELECT generate_series(1, 500)", limit=200)` gives 200 rows and `truncated` True
  - `test_ask_records_sql_error`: patch `generate_sql` to return `"SELECT nope FROM Team"`; `ask(...)["error"]` is non-empty and `sql` is set
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement** in `backend/text_to_sql.py`. `check_select` strips comments and rejects any data-modifying keyword (INSERT, UPDATE, DELETE, MERGE, TRUNCATE, ALTER, DROP, CREATE, GRANT, COPY) as a whole word. That is defense in depth on top of the role. A false refusal is acceptable; record it as `shortcut: keyword scan can refuse a SELECT that mentions e.g. a column named "update"; upgrade to a parser if it shows up in the eval`.
- [ ] **Step 4: Run.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(ask): prompts, SQL guard and execution`.

### Task 3: `/api/ask` endpoint

**Files:**
- Create: `backend/routers/ask.py`
- Modify: `backend/main.py` (import and include the router)
- Test: `backend/tests/test_ask.py` (`AskApiTest`, uses `client`/`sign_in` like test_main)

**Interfaces:**
- Consumes: `ask`, `AskError`, `LlmUnavailable`, `CONDITIONS`, `AuthenticatedUser`, `limit_attempts`.
- Produces: `POST /api/ask` with body `{question: str (1..500 chars), condition: "A"|"B"|"C" = "C"}`. Returns 200 with the `ask()` dict, 401 when not signed in, 422 for a bad body or AskError, 429 when the rate limit is hit, 502 for LlmUnavailable.

- [ ] **Step 1: Write failing tests** (patch `text_to_sql.generate_sql`):
  - `test_requires_sign_in` gives 401
  - `test_player_uses_public_role`: SQL `SELECT email FROM Users` gives 200 with `error` containing "permission denied"
  - `test_admin_uses_full_role`: SQL `SELECT incident_id FROM IncidentReport` gives 200, no error
  - `test_write_sql_refused`: SQL `DELETE FROM Team` gives 422 and the Team count is unchanged
  - `test_llm_down_is_502`: the patch raises `LlmUnavailable("off VPN")`, giving 502 with detail "off VPN"
  - `test_rate_limited`: patch `ask.RATE_LIMIT` to 2, and the third call gives 429
- [ ] **Step 2: Run.** Expected: FAIL.
- [ ] **Step 3: Implement.** `RATE_LIMIT = 30` per 15 minutes, keyed `f"ask:{user_id}"` through `limit_attempts`. Use `full = user["role"] == "admin"`.
- [ ] **Step 4: Run** all backend tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat(ask): /api/ask endpoint`.

### Task 4: Ask page

**Files:**
- Create: `frontend/src/components/Ask.tsx`, `frontend/src/styles/Ask.css`
- Modify: `frontend/src/App.tsx` (route `/ask`), `frontend/src/components/Header.tsx` (an "Ask" link shown when signed in), `frontend/src/api.ts` (`AskResult` type)

**Interfaces:**
- Consumes: `POST /api/ask` through `api<AskResult>`.
- Produces: `AskResult = { sql: string; columns: string[]; rows: unknown[][]; truncated: boolean; latency_seconds: number; error: string | null }`.

- [ ] **Step 1: Implement** a form with a textarea, an A/B/C select (default C) and a submit button. Signed-out users see a sign-in link, following how other pages read auth. Show a loading state, the generated SQL in `<pre>`, the error, a results table, a "showing first 200 rows" note, and the latency.
- [ ] **Step 2: Verify** with `npm run build` in `frontend/` (no errors) and `npx oxlint`. Then run the app, sign in as a demo player and an admin, and ask one question under each condition. Save screenshots to `docs/screenshots/ask-*.png`.
- [ ] **Step 3: Commit** `feat(ask): Ask page`.

### Task 5: Prompt runner and first results

**Files:**
- Create: `sql_grading/run_prompts.py`, `sql_grading/runs/` output
- Modify: `sql_grading/README.md` (how to run), `README.md` (`LLM_DB_PASSWORD`, VPN note, Ask screenshot)

**Interfaces:**
- Consumes: `text_to_sql.ask(question, condition, full=True)`.
- Produces: `python sql_grading/run_prompts.py [--limit N] [--output PATH]`, which writes `{prompts: ["prompt_a","prompt_b","prompt_c"], model, run_date, prompt_text: {...}, questions: [... bank fields + runs]}`. Each run is `{sql, latency_seconds}`. When generation fails, `sql` is null and the error is kept under `generation_error`.

- [ ] **Step 1: Test** `test_runner_shape` in `sql_grading/tests/test_run_prompts.py` with `ask` patched: the output for 2 questions passes `grade_sql.load_benchmark(path, None)`.
- [ ] **Step 2: Implement.** Run sequentially, print progress, and on error write the partial output as it goes.
- [ ] **Step 3: Run for real** on the VPN with all 40. Grade with `python sql_grading/grade_sql.py sql_grading/runs/<date>-benchmark.json --output sql_grading/runs/<date>-grades.json`.
- [ ] **Step 4: Commit** the runner, run output and grades: `feat(ask): prompt runner and first eval run`.
