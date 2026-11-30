# Natural-language-to-SQL Grader

This folder contains a standalone evaluator for comparing three prompts that
generate SQL for Hokie Rec. It grades recorded generations against trusted
reference SQL using the project's PostgreSQL database.

## What it reports

- **Execution accuracy:** result rows are compared without regard to row order;
  duplicate rows are preserved.
- **Median latency:** median end-to-end time in seconds across the questions.
- **Accuracy by difficulty:** easy, medium, and hard question results.
- **Error types:** counts bad joins, bad filters, missing tables/columns, incorrect
  aggregation, and SQL that fails to run. SQL execution errors are classified
  automatically where possible. Add an `error_type` to a run to classify logical
  mistakes; otherwise they are reported as unclassified.

## Setup and run

Configure the project root `.env` with `DATABASE_URL`, start PostgreSQL using
Docker Compose, and install the backend dependencies if they are not already
installed:

```bash
pip install -r backend/requirements.txt
docker compose up -d db
```

From the project root, run:

```bash
python sql_grading/grade_sql.py path/to/benchmark.json \
  --output path/to/grading-results.json
```

The grader expects exactly 40 questions by default. Use
`--expected-questions 0` to disable the count check while developing a smaller
benchmark. Each SQL statement executes in a read-only transaction with a
five-second timeout; override it with `--timeout-ms`.

The grader evaluates previously recorded SQL and latency. It does not call an
LLM or measure latency itself. Record each `latency_seconds` from sending the
question until query results are returned, including SQL generation and query
execution.

## Recording runs from the Ask feature

`run_prompts.py` sends every question in `question_bank.json` through the Ask feature's
prompts A (schema only), B (schema plus 3 sample rows per table) and C (schema plus 5 example
questions with their SQL), using the same code as `POST /api/ask` on the full read-only role.
It needs the VT VPN, `ARC_LLM_API_KEY` and `LLM_DB_PASSWORD` in `.env`, and `python migrate.py`
already run. From the project root:

```bash
backend/.venv/bin/python sql_grading/run_prompts.py --output sql_grading/runs/2026-11-30-benchmark.json
python sql_grading/grade_sql.py sql_grading/runs/2026-11-30-benchmark.json --output sql_grading/runs/2026-11-30-grades.json
```

The output also stores the model name, run date and exact prompt text for the report. Each run may
carry `generation_error` (the model gave no usable SQL, or the SQL guard refused it; refused SQL is
saved as `refused_sql`, not `sql`, so the grader never runs it) or
`execution_error` (the query failed on the read-only role). The runner exits with an error if any
call could not reach ARC; rerun before grading.

## Input format

The ready-to-use set of 40 natural-language questions and reference queries is in
[question_bank.json](./question_bank.json). It is deliberately separate from model
run data so it can be reused unchanged for each prompt. After generating SQL with
the feature, copy these question objects into the grader's benchmark structure and
add one recorded `sql` and `latency_seconds` entry per prompt under each question's
`runs` object. Classify any logical mistakes with the optional `error_type` field.

Provide three distinct prompt names and one run per prompt for each question:

```json
{
  "prompts": ["prompt_a", "prompt_b", "prompt_c"],
  "questions": [
    {
      "id": "q1",
      "question": "How many teams are in each league?",
      "difficulty": "easy",
      "gold_sql": "SELECT league_id, COUNT(*) FROM Team GROUP BY league_id",
      "runs": {
        "prompt_a": {
          "sql": "SELECT league_id, COUNT(*) FROM Team GROUP BY league_id",
          "latency_seconds": 0.82
        },
        "prompt_b": {
          "sql": "SELECT league_id, COUNT(*) FROM Team GROUP BY league_id",
          "latency_seconds": 1.14,
          "error_type": null
        },
        "prompt_c": {
          "sql": null,
          "latency_seconds": 2.4,
          "error_type": "sql_wont_run"
        }
      }
    }
  ]
}
```

`difficulty` must be `easy`, `medium`, or `hard`. `sql` can be `null` when the
prompt did not return executable SQL. Optional `error_type` values are
`bad_join`, `bad_filter`, `missing_table_or_column`, `wrong_aggregation`, and
`sql_wont_run`.

## Tests

Run the grader's focused unit tests from the project root:

```bash
python -m unittest sql_grading.tests.test_grade_sql
```
