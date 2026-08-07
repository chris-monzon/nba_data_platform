"""Everything between "the model produced some SQL" and "we ran it".

Design: docs/GAP3_DESIGN_DECISIONS.md TS4. Three layers, all code, no infrastructure:

  1. PLAN GATE   a free dry run. Reject unless the statement is a SELECT and every table it
                 resolves to is allow-listed.
  2. BYTE CAP    reject if the dry run's estimate exceeds the budget, then pass the same budget
                 to BigQuery as maximum_bytes_billed so it is enforced server-side too.
  3. ROW CAP     truncate the result client-side so a bad join cannot freeze the UI.

The gate checks BigQuery's RESOLVED QUERY PLAN, not the SQL text. Text matching is defeatable by
comments, casing, aliasing or nesting; `referenced_tables` is by definition what BigQuery is about
to read. A denied table buried two CTEs deep is still reported (see tests).

Rejections are typed rather than raised as bare errors: the reason is shown to the user in plain
English, and it is also the failure taxonomy the eval reports against.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from google.api_core.exceptions import GoogleAPIError
from google.cloud import bigquery

PROJECT = "nba-data-architecture"

# TS1. Fully qualified, dataset-scoped: `dim_team` alone would also match a `dim_team` someone
# later creates in the scratch dataset.
ALLOWED_TABLES = frozenset({
    "nba_gold.events_with_location",
    "nba_silver.dim_game",
    "nba_silver.dim_team",
    "nba_silver.dim_player",
    "nba_silver.player_team_season",
    "nba_silver.event_participant",
})

# Gold is ~3 MB and the dims are trivial, so a legitimate query over the whole allow-list is
# single-digit MB. 100 MB is far above anything honest and far below anything alarming.
MAX_BYTES = 100 * 1024 * 1024

# Sized for a shot map (a heavy game is ~200 located shots), not for a scalar answer. The cap is
# not about cost -- at this scale nothing is expensive -- it is about a missing join condition
# returning 8.2M rows into a Streamlit process mid-demo.
MAX_ROWS = 5_000


class Rejection(str, Enum):
    NOT_SELECT = "not_select"
    TABLE_NOT_ALLOWED = "table_not_allowed"
    TOO_MANY_BYTES = "too_many_bytes"
    INVALID_SQL = "invalid_sql"
    EXECUTION_FAILED = "execution_failed"


@dataclass
class Result:
    ok: bool
    rows: list[dict] = field(default_factory=list)
    columns: list[str] = field(default_factory=list)
    truncated: bool = False
    bytes_processed: int = 0
    rejection: Rejection | None = None
    message: str = ""


def _fqn(ref) -> str:
    return f"{ref.dataset_id}.{ref.table_id}"


def run(sql: str, client: bigquery.Client | None = None) -> Result:
    """Validate `sql` against the guardrails and execute it if it passes."""
    client = client or bigquery.Client(project=PROJECT)

    # --- 1. plan gate (free) -------------------------------------------------------------
    try:
        plan = client.query(
            sql, job_config=bigquery.QueryJobConfig(dry_run=True, use_query_cache=False)
        )
    except GoogleAPIError as exc:
        # Covers syntax errors, unknown columns, and references to tables that do not exist at
        # all -- the model hallucinating `nba_silver.players` lands here, not in the allow-list
        # branch, because BigQuery cannot resolve it to report it.
        return Result(False, rejection=Rejection.INVALID_SQL, message=_first_line(exc))

    if plan.statement_type != "SELECT":
        return Result(
            False,
            rejection=Rejection.NOT_SELECT,
            message=f"Only read-only SELECT queries are allowed; this was a {plan.statement_type}.",
        )

    referenced = {_fqn(t) for t in (plan.referenced_tables or [])}
    if denied := sorted(referenced - ALLOWED_TABLES):
        return Result(
            False,
            rejection=Rejection.TABLE_NOT_ALLOWED,
            message=f"Query references table(s) outside the allowed set: {', '.join(denied)}.",
        )

    estimate = plan.total_bytes_processed or 0
    if estimate > MAX_BYTES:
        return Result(
            False,
            bytes_processed=estimate,
            rejection=Rejection.TOO_MANY_BYTES,
            message=f"Query would scan {estimate / 1e6:.1f} MB, over the {MAX_BYTES / 1e6:.0f} MB budget.",
        )

    # --- 2 & 3. execute, capped ----------------------------------------------------------
    try:
        job = client.query(sql, job_config=bigquery.QueryJobConfig(maximum_bytes_billed=MAX_BYTES))
        iterator = job.result()
        columns = [f.name for f in iterator.schema]
        rows: list[dict] = []
        for i, row in enumerate(iterator):
            if i >= MAX_ROWS:
                return Result(
                    True, rows, columns, truncated=True,
                    bytes_processed=job.total_bytes_processed or 0,
                )
            rows.append(dict(row))
    except GoogleAPIError as exc:
        # The dry run passed, so this is a runtime failure: division by zero, a value that
        # overflows a cast, or maximum_bytes_billed firing because the real scan exceeded the
        # planner's estimate.
        return Result(False, rejection=Rejection.EXECUTION_FAILED, message=_first_line(exc))

    return Result(True, rows, columns, bytes_processed=job.total_bytes_processed or 0)


def _first_line(exc: Exception) -> str:
    """BigQuery errors carry a job URL and a stack of context; the first line is the useful part."""
    return str(exc).split("\n")[0].strip()
