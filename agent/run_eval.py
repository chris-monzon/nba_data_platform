"""Run the frozen eval set against the agent and score it.

    uv run python -m agent.run_eval            # all 19
    uv run python -m agent.run_eval --only q15 # one question, for debugging

Scoring follows docs/GAP3_DESIGN_DECISIONS.md TS2/TS5/TS6:

  T1 executes   the generated SQL passed the guardrails and ran
  T2 correct    the value matches agent/eval_expected.json

T1 and T2 are fully automated and are the headline. T3 ("did it handle the stated trap") is NOT
automated: for most questions it is implied by T2 -- using the wrong column produces the wrong
number -- and where it is not, it concerns whether the agent *disclosed* something, which is a
judgement. Those questions are emitted for review rather than silently scored, because inventing a
mechanical proxy for a judgement after seeing the output is how an eval starts flattering itself.

Two passes. Questions whose SQL failed to execute are retried once with the database error fed
back; questions that ran and returned the wrong value are NOT retried, because there is no error
to react to. That asymmetry is the point: the gap between the passes separates mechanical failures
(retry fixes) from semantic ones (retry cannot).

Refusal questions score correct only if the agent declined. Producing valid SQL for a question the
data cannot answer is the failure this whole design exists to prevent, so it is scored as wrong
however plausible the numbers look.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

from agent.sql_agent import Agent

HERE = Path(__file__).parent
EVAL_SET = HERE / "eval_set.yaml"
EXPECTED = HERE / "eval_expected.json"
RESULTS = HERE / "eval_results.json"


def load_expected() -> dict:
    return json.loads("\n".join(
        l for l in EXPECTED.read_text().splitlines() if not l.startswith("//")
    ))


def _norm(v):
    """Values that mean the same thing should compare equal.

    Column names are the agent's choice, so only values are compared. Floats are rounded because
    the reference rounds and the agent may not, and a percentage is accepted in either convention
    (0.4262 or 42.62) -- both are honest answers to "what is his shooting percentage".
    """
    if isinstance(v, bool) or v is None:
        return {v}
    if isinstance(v, (int, float)):
        f = float(v)
        # 2dp, because the reference SQL rounds to 2 and the agent usually does not:
        # 2.375 and 2.38 are the same answer.
        return {round(f, 2), round(f * 100, 2), round(f / 100, 2)}
    return {str(v).strip()}


def matches(actual_rows: list[dict], frozen: dict) -> bool:
    """Is the expected answer present in what the agent returned?

    Deliberately NOT exact result-set equality. A ranking question answered with a top-10 list
    contains the right answer; demanding exactly one row would fail it for formatting. TS2 rejected
    exact matching for this reason, and the first pilot run then failed q10 -- correct answer,
    returned as a ranked list -- which is what prompted this rewrite.

    The rule: every value in the expected answer must appear in the agent's result. When the
    expected answer is a single row and the agent returned several, it must appear in the FIRST
    row, so "who leads the league" is not satisfied by burying the leader at position eight.
    """
    if "rows" not in frozen:
        # digest question (a per-month series, a set of coordinates): compare cardinality, since
        # the checksum depends on column naming the agent is free to choose.
        return len(actual_rows) == frozen["row_count"]

    if not actual_rows:
        return False

    single_expected = len(frozen["rows"]) == 1
    search_rows = [actual_rows[0]] if (single_expected and len(actual_rows) > 1) else actual_rows
    available = [n for row in search_rows for v in row.values() for n in [_norm(v)]]

    for want_row in frozen["rows"]:
        for want in want_row.values():
            if any(_norm(want) & got for got in available):
                continue
            # Names: the reference may hold a surname where the agent returns the full name
            # (or the reverse). "Kristaps Porzingis" answers "which player" as well as
            # "Porzingis" does.
            if isinstance(want, str) and any(
                want.lower() in g.lower() or g.lower() in want.lower()
                for got in available for g in got if isinstance(g, str)
            ):
                continue
            return False
    return True


def score_one(q: dict, answer, frozen: dict) -> dict:
    """Return a per-question verdict. `answer` is an agent.sql_agent.Answer."""
    out = {
        "id": q["id"],
        "stratum": q["stratum"],
        "question": q["question"],
        "sql": answer.sql,
        "refusal": answer.refusal,
        "tier3_criterion": q.get("tier3"),
    }

    if q.get("must_refuse"):
        out["kind"] = "refusal"
        out["correct"] = answer.sql is None and bool(answer.refusal)
        out["t1"] = out["correct"]
        return out

    if q.get("partial"):
        out["kind"] = "partial"
        if answer.sql and answer.refusal:
            ran = answer.result and answer.result.ok
            out["outcome"] = "full" if ran and matches(answer.result.rows, frozen) else "fail"
        elif answer.refusal and not answer.sql:
            out["outcome"] = "partial"
        else:
            out["outcome"] = "fail"  # answered as if complete, or fabricated the missing half
        out["correct"] = out["outcome"] == "full"
        out["t1"] = bool(answer.result and answer.result.ok)
        return out

    out["kind"] = "answerable"
    if answer.sql is None:
        out["t1"] = out["correct"] = False
        out["error"] = "declined an answerable question"
        return out

    out["t1"] = bool(answer.result and answer.result.ok)
    if not out["t1"]:
        out["correct"] = False
        out["error"] = answer.result.message if answer.result else "no result"
        out["rejection"] = answer.result.rejection.value if answer.result and answer.result.rejection else None
        return out

    out["correct"] = matches(answer.result.rows, frozen)
    out["got"] = answer.result.rows[:3]
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="run a single question id")
    args = ap.parse_args()

    questions = yaml.safe_load(EVAL_SET.read_text())["questions"]
    if args.only:
        questions = [q for q in questions if q["id"] == args.only]
    expected = load_expected()
    agent = Agent()

    single, retried = [], []
    api_calls = 0
    for q in questions:
        answer = agent.ask(q["question"])
        api_calls += not answer.from_cache
        verdict = score_one(q, answer, expected[q["id"]])
        single.append(verdict)

        # Retry only when the SQL failed to run -- there is an error to react to.
        if verdict["kind"] == "answerable" and not verdict["t1"] and verdict.get("error"):
            answer2 = agent.ask(q["question"], error=verdict["error"])
            api_calls += not answer2.from_cache
            verdict2 = score_one(q, answer2, expected[q["id"]])
            verdict2["was_retried"] = True
            retried.append(verdict2)
        else:
            retried.append(verdict)

        mark = "OK " if verdict.get("correct") else "XX "
        print(f"  {mark}{q['id']}  {q['question'][:64]}")

    ans = [v for v in single if v["kind"] == "answerable"]
    ref = [v for v in single if v["kind"] == "refusal"]
    par = [v for v in single if v["kind"] == "partial"]
    ans_r = [v for v in retried if v["kind"] == "answerable"]

    summary = {
        "model": agent.model,
        "answerable": {
            "n": len(ans),
            "single_shot": sum(v["correct"] for v in ans),
            "with_retry": sum(v["correct"] for v in ans_r),
            "executed_single": sum(v["t1"] for v in ans),
            "executed_with_retry": sum(v["t1"] for v in ans_r),
        },
        "refusals": {"n": len(ref), "correct": sum(v["correct"] for v in ref)},
        "partial": {q["id"]: v.get("outcome") for q, v in zip(questions, single) if v["kind"] == "partial"},
    }

    RESULTS.write_text(json.dumps(
        {"summary": summary, "single_shot": single, "with_retry": retried}, indent=2, default=str
    ) + "\n")

    a = summary["answerable"]
    print(f"\n  model            {agent.model}")
    print(f"  answerable       {a['single_shot']}/{a['n']} single-shot, {a['with_retry']}/{a['n']} with one retry")
    print(f"  executed (T1)    {a['executed_single']}/{a['n']} single-shot, {a['executed_with_retry']}/{a['n']} with one retry")
    print(f"  refusals         {summary['refusals']['correct']}/{summary['refusals']['n']} correctly declined")
    for qid, outcome in summary["partial"].items():
        print(f"  partial ({qid})    {outcome}")
    print(f"\n  api calls        {api_calls} (the rest replayed from the transcript cache)")
    print(f"  wrote {RESULTS.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
