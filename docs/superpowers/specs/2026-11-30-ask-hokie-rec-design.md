# Ask Hokie Rec (text-to-SQL) design

Owner: Rahil Desai. Source: the Direction 1 proposal (Part 1). Phase 2 is due Dec 2, 2026.

## What this is for

Most Hokie Rec users don't know SQL. With this feature they type a question about the league, an LLM
writes a SELECT, and the app runs it safely and shows both the SQL and the results. The research
question is which of three prompts gets the most of our 40 test questions right. Curtis's grader
(`sql_grading/grade_sql.py`) does the scoring.

## Goals

- `POST /api/ask` and an Ask page with a question box, a prompt A/B/C selector, the generated SQL,
  and a results table.
- Three prompts. A gives the schema only. B adds 3 sample rows per table. C adds 5 example questions
  with their SQL. None of C's examples may appear in `question_bank.json`, or C's score is inflated.
- `sql_grading/run_prompts.py` sends all 40 bank questions through A, B and C using the same code the
  app uses. It writes the benchmark JSON the grader reads (`sql` and `latency_seconds` per prompt).
- Generated SQL runs under dedicated read-only login roles. Only a single SELECT is allowed, inside a
  read-only transaction with a 5 second timeout, and the app fetches a capped number of rows.

## Out of scope

Chat history, editing the generated SQL, charts, comparing models, caching, and labeling error types
(Curtis's part).

## Must not happen

- The LLM path reads `UserCredentials`, `AuthSession`, `AuthLoginAttempt`, or the `email`, `phone`,
  `vt_pid` or `suspended_until` columns of `Users`.
- A signed-in user sees data through Ask that the rest of the app hides from them.

## Constraints

- ARC LLM lives at `https://llm-api.arc.vt.edu/api/v1` and speaks the OpenAI chat API. It only answers
  from the VT VPN. Each non-streaming request is capped at 8,000 tokens, and each user gets 10
  concurrent requests per model. The service is free.
- The key sits in `.env` as `ARC_LLM_API_KEY`, next to `ARC_LLM_BASE_URL` and
  `ARC_LLM_MODEL=gpt-oss-120b`. It is never committed or shared, because ARC prohibits key sharing.
- The stack stays FastAPI + psycopg and React + Vite. HTTP calls use stdlib `urllib`, so there is no
  new dependency.

## Approaches considered

1. One backend module used by both the endpoint and the eval script. This is the one we picked:
   with a single code path, the accuracy and latency we report describe the feature people use.
2. An eval script with no app UI. It is the smallest build, but Phase 2 needs the feature working
   in the app.
3. Running the eval through the HTTP server. That brings in sessions and CSRF headers and adds server
   time to the latency numbers, and gains nothing.

## Design

### Database roles (`db/llm_readonly.sql`, applied by `backend/migrate.py`)

There are two LOGIN roles, `hokierec_llm_public` and `hokierec_llm_full`. Both have
`default_transaction_read_only = on` and `statement_timeout = 5s`, and neither has any write
privilege. `migrate.py` creates them because their passwords come from `.env`, which the Docker init
scripts can't read. The README setup steps already run `migrate.py`.

- The public role can read what the app already serves without a login: Sport, League, LeagueView,
  Team, Facility, Game, `RosterMembership(membership_id, team_id, user_id, status)`,
  `LatestScoreReport(game_id, home_score, away_score, forfeit_team_id)`, and a `PublicPlayer` view
  with the names of roster members and team captains only. The public pages show roster status but
  not invite, join or leave dates, and scores but not who submitted them, so those columns stay out.
- The full role reads Sport, League, LeagueView, Team, Facility, Game, all of RosterMembership,
  LatestScoreReport, ScoreReport, OfficiatingAssignment, IncidentReport and MembershipPeriod, and
  `Users(user_id, first_name, last_name, role, is_active)`.
- Views run with their owner's rights, so the role gets grants on the views and their columns, not
  on any table a view reads from.

A separate role is required. Running generated SQL on the main connection with `SET LOCAL ROLE`
would not be safe: the main user is a superuser, and a generated `SELECT set_config('role', ...)`
could switch back to it.

### Shared module (`backend/text_to_sql.py`)

- `schema_text(conn)` builds the schema description from the role's own column privileges, so the
  prompt only names what that role can read.
- `build_prompt(condition, ...)` assembles prompt A, B or C. B's sample rows come from the same role.
- `generate_sql(...)` calls ARC with temperature 0 and a `max_tokens` limit that leaves room for
  gpt-oss reasoning tokens, then pulls one SQL statement out of the reply.
- `run_sql(...)` rejects anything that isn't a single SELECT or WITH statement. It runs the query
  on the role's connection in a READ ONLY transaction with a timeout and fetches at most
  N + 1 rows, so it can report that results were cut off without loading a huge result into memory.

### Endpoint (`backend/routers/ask.py`)

`POST /api/ask {question, condition}` requires a signed-in user. Admins run on the full role and
everyone else on the public role. Each user is rate limited with the existing `limit_attempts`
helper, so one account can't use up the ARC concurrency limit. The response is
`{sql, columns, rows, truncated, latency_seconds, error}`, with at most 200 rows.

### Frontend

`Ask.tsx`, a `/ask` route and a header link, following the existing components and CSS. Requests go
through `api.ts`, which already sends the `X-Requested-With: HokieRec` header that POSTs need.

### Eval runner (`sql_grading/run_prompts.py`)

It runs on the full role, makes 40 × 3 calls one at a time, and writes
`sql_grading/runs/<date>-benchmark.json`. That file is committed because it is both the grader's
input and report evidence. It also records the model name, run date and exact prompt text, which
Section 3 and Appendix A of the report need. Latency covers generation plus execution, as the grader
README defines it.

### Tests

The SQL guard gets unit tests: it rejects multiple statements, writes, and data-modifying CTEs. The
prompt builder is tested for each condition, including a check that no prompt C example matches a
bank question. Endpoint tests stub ARC and cover the following:
- a caller who isn't signed in gets 401
- a player can't read IncidentReport or `Users.email`
- an admin can
- generated write SQL is refused

## Open decision

Who may use Ask, and over which data? The options are (a) any signed-in user over all safe tables,
(b) tiered access, with public data for everyone signed in and full data for admins, or (c) admins
only. Until the group decides, we use (b). It meets "signed-in users only" and loosens none of the
app's existing checks.

Open decision: may signed-in users see every account's name through Ask? Options: all accounts, or
only people the public pages already name. Interim: only roster members and captains (`PublicPlayer`).

## Risks to note in the progress report (2.5)

- Everything depends on the VT VPN, including the demo.
- Questions typed into Ask go to ARC under Rahil's key, and ARC logs them. For a local class demo
  that is fine. A shared deployment would need a different setup so it doesn't count as key sharing.
- The grader runs candidate SQL as the main database user, not as the LLM role. That is Curtis's code.
  A query that the app would refuse could still be graded. Gold SQL never touches the blocked tables,
  so such a query would not match anyway.

## Left to the builder

The exact prompt wording, the five prompt C examples, how SQL is pulled out of the model reply, and
how the roles' passwords are named in `.env`.
