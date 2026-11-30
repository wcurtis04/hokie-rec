"""Run every bank question through Ask Hokie Rec's prompts A, B and C and record grader input.

Uses the same code path as POST /api/ask (backend/text_to_sql.py) on the full read-only role.
Needs the VT VPN for ARC. Run from the project root:

    backend/.venv/bin/python sql_grading/run_prompts.py --output sql_grading/runs/<date>-benchmark.json
"""

import argparse
import datetime
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

import text_to_sql  # noqa: E402
from database import llm_db  # noqa: E402

PROMPTS = {"A": "prompt_a", "B": "prompt_b", "C": "prompt_c"}


def prompt_texts() -> dict:
    with llm_db(True) as conn:
        return {name: text_to_sql.build_prompt(c, conn)[0]["content"] for c, name in PROMPTS.items()}


def run_one(question: str, condition: str) -> dict:
    start = time.perf_counter()
    try:
        result = text_to_sql.ask(question, condition, full=True)
    except text_to_sql.AskError as e:  # graded as wrong; refused SQL is kept for analysis but never run by the grader
        return {"sql": None, "refused_sql": e.sql, "latency_seconds": round(time.perf_counter() - start, 3),
                "generation_error": str(e)}
    except text_to_sql.LlmUnavailable as e:
        return {"sql": None, "latency_seconds": round(time.perf_counter() - start, 3),
                "generation_error": f"LLM unavailable: {e}"}
    run = {"sql": result["sql"], "latency_seconds": result["latency_seconds"]}
    if result["error"]:
        run["execution_error"] = result["error"]
    return run


def run(questions: list[dict], output: Path, prompt_text: dict) -> dict:
    benchmark = {
        "prompts": list(PROMPTS.values()),
        "model": os.environ.get("ARC_LLM_MODEL", "gpt-oss-120b"),
        "run_date": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "prompt_text": prompt_text,
        "questions": [],
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    for index, question in enumerate(questions, 1):
        runs = {name: run_one(question["question"], c) for c, name in PROMPTS.items()}
        benchmark["questions"].append({**question, "runs": runs})
        output.write_text(json.dumps(benchmark, indent=2, ensure_ascii=False, default=str) + "\n")  # partial progress
        print(f"[{index}/{len(questions)}] {question['id']}: "
              + ", ".join(f"{n} {r['latency_seconds']}s{' ERR' if 'generation_error' in r else ''}" for n, r in runs.items()),
              flush=True)
    return benchmark


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Record prompt A/B/C runs for sql_grading/grade_sql.py.")
    parser.add_argument("--bank", type=Path, default=ROOT / "sql_grading" / "question_bank.json")
    parser.add_argument("--output", type=Path,
                        default=ROOT / "sql_grading" / "runs" / f"{datetime.date.today()}-benchmark.json")
    parser.add_argument("--limit", type=int, default=0, help="Only run the first N questions (0 = all).")
    args = parser.parse_args(argv)
    questions = json.loads(args.bank.read_text())["questions"]
    if args.limit:
        questions = questions[:args.limit]
    benchmark = run(questions, args.output, prompt_texts())
    down = sum("LLM unavailable" in r.get("generation_error", "") for q in benchmark["questions"] for r in q["runs"].values())
    print(f"Wrote {args.output}")
    if down:
        print(f"{down} run(s) could not reach ARC (VPN or rate limit). Rerun before grading.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
