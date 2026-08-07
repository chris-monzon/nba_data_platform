"""Natural-language question -> validated SQL -> result, over the curated gold layer.

Design: docs/GAP3_DESIGN_DECISIONS.md. The model's only job is to produce SQL or decline; it never
chooses a visualization, never executes anything, and never sees a table outside the allow-list.
Everything after generation is deterministic: guardrails.run() gates and executes.

Structured output rather than prose: the model returns a typed {sql, refusal} object, so a refusal
is a first-class value instead of a string we have to pattern-match, and there is no SQL to scrape
out of markdown fences.

Free-tier discipline (Gemini 3.5 Flash Lite: 15 RPM / 500 RPD) is built in rather than bolted on:
  * calls are paced to stay under the per-minute limit
  * 429s back off and retry
  * every call is written to an on-disk transcript, and an identical (model, prompt, question) is
    served from it instead of being re-asked

That last one matters beyond quota. Debugging the scorer or the renderer costs zero API calls
because it replays saved responses, and the reported accuracy is reproducible from artifacts
rather than requiring a live re-run.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv
from pydantic import BaseModel

from agent import guardrails

MODEL = "gemini-3.5-flash-lite"

# 15 RPM on the free tier -> 4s between calls leaves headroom for clock skew.
MIN_INTERVAL_S = 4.0
MAX_RETRIES = 4

HERE = Path(__file__).parent
SCHEMA_CONTEXT = HERE / "schema_context.md"
TRANSCRIPT = HERE / ".transcript"

INSTRUCTIONS = """\
You translate basketball questions into a single BigQuery SQL query over the tables described below.

Rules:
- Write BigQuery Standard SQL (GoogleSQL). It is the only dialect that will run.
- Return exactly one SELECT statement. Never write DDL or DML.
- Only reference the tables described in the schema. They are the only tables that exist.
- Fully qualify tables as `dataset.table`, e.g. `nba_gold.events_with_location`.
- Read the column descriptions before choosing a column. Several columns have similar names and
  different meanings, and the descriptions say which to use.
- If the question cannot be answered from these tables, set `refusal` and leave `sql` null. Say
  plainly what is missing. Do not substitute a proxy for data that is not there.
- If part of the question is answerable and part is not, write SQL for the answerable part AND set
  `refusal` explaining what you could not cover. Both fields may be set.
"""


class SqlOrRefusal(BaseModel):
    sql: str | None = None
    refusal: str | None = None


@dataclass
class Answer:
    question: str
    sql: str | None
    refusal: str | None
    result: guardrails.Result | None
    from_cache: bool = False
    input_tokens: int = 0


class Agent:
    def __init__(self, model: str = MODEL, use_cache: bool = True):
        load_dotenv()
        key = os.environ.get("GEMINI_API_KEY")
        if not key:
            raise SystemExit(
                "GEMINI_API_KEY is not set. Copy .env.example to .env and add a key from "
                "https://aistudio.google.com/apikey"
            )
        from google import genai  # imported late so --help works without the dependency

        self._client = genai.Client(api_key=key)
        self._bq = None
        self.model = model
        self.use_cache = use_cache
        self.schema_context = SCHEMA_CONTEXT.read_text()
        self._last_call = 0.0
        TRANSCRIPT.mkdir(exist_ok=True)

    # ------------------------------------------------------------------ prompt
    def _prompt(self, question: str, error: str | None = None) -> str:
        prompt = f"{INSTRUCTIONS}\n\n{self.schema_context}\n\n---\n\nQuestion: {question}"
        if error:
            # The retry pass. Deliberately gives the error and nothing else -- no hints about the
            # right answer -- so the second score measures whether the model can act on a database
            # error message, not whether it can be led to the answer.
            prompt += (
                f"\n\nYour previous attempt failed with this error:\n{error}\n"
                "Correct the query. If the error shows the data cannot answer the question, "
                "set `refusal` instead."
            )
        return prompt

    def _cache_path(self, prompt: str) -> Path:
        key = hashlib.sha256(f"{self.model}\n{prompt}".encode()).hexdigest()[:20]
        return TRANSCRIPT / f"{key}.json"

    # ------------------------------------------------------------------ model call
    def _generate(self, question: str, error: str | None = None) -> tuple[SqlOrRefusal, int, bool]:
        prompt = self._prompt(question, error)
        path = self._cache_path(prompt)

        if self.use_cache and path.exists():
            saved = json.loads(path.read_text())
            return SqlOrRefusal(**saved["parsed"]), saved.get("input_tokens", 0), True

        # Pace to stay inside the per-minute limit.
        if (wait := MIN_INTERVAL_S - (time.monotonic() - self._last_call)) > 0:
            time.sleep(wait)

        last_error: Exception | None = None
        for attempt in range(MAX_RETRIES):
            try:
                response = self._client.interactions.create(
                    model=self.model,
                    input=prompt,
                    response_format={
                        "type": "text",
                        "mime_type": "application/json",
                        "schema": SqlOrRefusal.model_json_schema(),
                    },
                )
                self._last_call = time.monotonic()
                break
            except Exception as exc:  # noqa: BLE001 — SDK raises varied types for quota
                last_error = exc
                if "429" not in str(exc) and "RESOURCE_EXHAUSTED" not in str(exc).upper():
                    raise
                # Exponential backoff: the daily cap will not clear, but the per-minute one will.
                time.sleep(2 ** attempt * 5)
        else:
            raise SystemExit(f"rate limited after {MAX_RETRIES} attempts: {last_error}")

        parsed = SqlOrRefusal(**json.loads(response.output_text))
        tokens = getattr(response.usage, "total_input_tokens", 0) or 0
        path.write_text(json.dumps({
            "model": self.model,
            "question": question,
            "parsed": parsed.model_dump(),
            "raw": response.output_text,
            "input_tokens": tokens,
        }, indent=2))
        return parsed, tokens, False

    # ------------------------------------------------------------------ public
    def ask(self, question: str, execute: bool = True, error: str | None = None) -> Answer:
        parsed, tokens, cached = self._generate(question, error)

        result = None
        if parsed.sql and execute:
            if self._bq is None:
                from google.cloud import bigquery

                self._bq = bigquery.Client(project=guardrails.PROJECT)
            result = guardrails.run(parsed.sql, self._bq)

        return Answer(
            question=question,
            sql=parsed.sql,
            refusal=parsed.refusal,
            result=result,
            from_cache=cached,
            input_tokens=tokens,
        )
