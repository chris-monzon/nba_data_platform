# dbt/ — silver → gold transformations

**Platform layer — all in-warehouse business logic, orchestrated by dbt-core on BigQuery.**

This replaces the hand-written `transform/*.sql` from MSDS 683. Same SQL logic, same physical
layout, same outputs (verified byte-for-byte) — but now with lineage, tests, and docs.

## The seam

```
ingestion/ (Python)          GCS Parquet            dbt (this dir)
──────────────────           ───────────            ──────────────
parse tracking JSON    ──►   bronze/ silver/  ──►   sources (external tables)
locate shots from ball                                  │
fetch play-by-play                                      ├─► stg_pbp (ephemeral)
                                                        ├─► silver: event, event_participant,
                                                        │           dim_*, player_team_season
                                                        └─► gold:   events_with_location ──► Streamlit
```

dbt's world is SQL-in-warehouse, so the **Python parse step stays upstream**. The boundary is the
external table: Python writes Parquet to GCS, dbt stages it as a `source` and owns everything after.

## Layout

| Path | What |
|---|---|
| `models/sources.yml` | The 8 external Parquet-over-GCS tables (managed by `dbt-external-tables`) |
| `models/staging/stg_pbp.sql` | **Ephemeral** — shared PBP prep (canonical `game_id`, derived season) |
| `models/silver/` | Conformed event model + dimensions (native tables) |
| `models/gold/` | `events_with_location` — the serving mart the dashboard reads |
| `tests/` | Singular tests (unmapped event codes; 3PT geometry vs PBP ground truth) |
| `macros/generate_schema_name.sql` | Uses `+schema` verbatim so models land in `nba_silver` / `nba_gold` |

## Setup

```bash
uv sync                                   # installs dbt-core + dbt-bigquery
gcloud auth application-default login     # dbt uses OAuth/ADC — no keyfile, no secret
```

Create `~/.dbt/profiles.yml` (it is **not** committed — see `.gitignore`):

```yaml
nba_lakehouse:
  target: dev
  outputs:
    dev:
      type: bigquery
      method: oauth
      project: nba-data-architecture
      dataset: nba_silver          # fallback only; every model sets +schema
      location: us-central1        # MUST match the bucket + datasets
      threads: 4
      job_execution_timeout_seconds: 300
```

## Running

All commands run from this directory.

```bash
uv run dbt deps                                   # install packages (first time)
uv run dbt debug                                  # verify the BigQuery connection

uv run dbt run-operation stage_external_sources   # create/refresh the 8 external tables from GCS
uv run dbt build                                  # build all models + run all tests

uv run dbt docs generate && uv run dbt docs serve # lineage graph + column-level docs
```

Those two middle commands rebuild the entire warehouse from the Parquet in GCS — nothing is
created by hand. Add `--vars 'ext_full_refresh: true'` to force-recreate external tables that
already exist (otherwise they are skipped).

## Design notes

- **Materialization is `table` everywhere.** The data is a static, 10-year-old, 2-game subset, so
  full refresh is both faithful to the original `CREATE OR REPLACE` and simpler than incremental.
  The incremental/MERGE upgrade path is documented in `event.sql` and `player_team_season.sql`.
- **`stg_pbp` is ephemeral** — it inlines as a CTE rather than creating a table, exactly matching
  the duplicated CTE it was factored out of.
- **Partitioning/clustering is ported verbatim** into `config()`: integer-range partitioning on
  `season_start_year` (BigQuery can't partition by a STRING), clustered on `game_id`
  (gold: `game_id, period`). The gold clustering is the subject of the performance benchmark.
- **Dims are not partitioned** — they're small conformed reference data, clustered by natural key only.

## Tests

29 tests run on every `dbt build`, ported from the hand-run validation queries in the old SQL:

- **Composite PKs** — `(game_id, event_id)` on `event` and the gold mart; `(game_id, event_id, player_id)`
  on the participant bridge.
- **Referential integrity** — every `player_id` / `team_id` resolves to its dimension. This is the
  cross-source conformance that was previously validated by hand.
- **`accepted_values`** on `event_type` — catches a new `EVENTMSGTYPE` appearing in the source.
- **Singular:** no unmapped event codes; 3PT geometry agrees with PBP description text
  (**warn-only** — it's a heuristic cross-check, not an invariant, so drift signals but never
  breaks the build).

Exact row counts (936 events, 27 players) are documented in the model descriptions rather than
tested, so adding a game doesn't break the build.
