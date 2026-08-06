# MSDS 681 — Data Lakehouse Project Plan

Continuation of `nba_data_platform` (built for MSDS 683). Same domain, same repo, kept public.
Course requirements: `course_materials/lakehouse_project_plan.md`.

This is a living checklist — we tick items off as we build. Status legend: ☐ todo · ◐ in progress · ☑ done.

---

## Where we start (inherited from MSDS 683)

Already satisfied by the prior build — no new work needed, just carry forward:

- ☑ **Multi-layer cloud storage** — GCS bucket `nba-data-architecture-lake` + BigQuery `nba_silver` / `nba_gold`, clean bronze/silver/gold medallion split.
- ☑ **bronze→silver→gold pipeline running on cloud** — Python parse (Cloud Run-ready) + BigQuery SQL.
- ☑ **End product for a non-technical consumer** — Streamlit shot-map app on `nba_gold.events_with_location`.
- ☑ **Continued GitHub use** — public repo `chris-monzon/nba_data_platform`.
- ☑ **Terraform infra** — `infra/` provisions GCS + BigQuery (bonus from prior term).

---

## The four gaps this class adds

### Gap 1 — dbt (REQUIRED) — ☑ **DONE 2026-08-06**

The plan requires dbt for silver→gold transformations on structured/tabular data. The only
exemption is a project that is *entirely unstructured* — which we are not. So dbt is mandatory.

**Scope:** convert the in-warehouse SQL (`transform/*.sql`) into a dbt project.
The **Python parse step stays upstream** (ingestion layer, not dbt) — dbt's world is SQL-in-warehouse,
so the natural seam is: Python parse → Parquet in GCS → **external table = the source boundary**;
dbt owns everything downstream.

#### LOCKED SPEC (grilled + decided 2026-08-06)

**Tooling** — dbt-core (not Cloud), `dbt-bigquery` adapter, installed into the existing `uv` env.
Runs locally from the repo; free; reproducible from version control. No hosted scheduler needed
(static historical data). `dbt docs serve` gives the lineage graph locally for blog/deck.

**Source seam** — the 8 external Parquet-over-GCS tables are dbt **sources**, managed by the
**`dbt-external-tables`** package (URIs live in `sources.yml`; `dbt run-operation stage_external_sources`
(re)creates them). Result: `stage_external_sources && dbt build` rebuilds the whole warehouse from GCS
in two commands — the "pipeline runs on cloud, driven from dbt" story with no manual bootstrap.
All 8 declared as sources (incl. `moment` / `player_location`, which no model reads yet — they're
staged silver tables consumers/future work may use).

**Models & layout** (new top-level `dbt/` project dir, `nba_lakehouse` project name):
```
models/
  sources.yml            # 8 external tables (dbt-external-tables)
  staging/
    stg_pbp.sql          # EPHEMERAL — shared LPAD(game_id)+season-derive prep,
                         #   factored out of the duplicated event/event_participant CTE
  silver/
    event.sql  event_participant.sql          # ref(stg_pbp)
    dim_player.sql  dim_team.sql  dim_game.sql  dim_season.sql  player_team_season.sql
    silver.yml           # tests + docs (carry over the SQL header comments)
  gold/
    events_with_location.sql                   # ref(event) + source(shot_location)
    gold.yml
```

**Materialization** — `table` (full refresh) for ALL silver + gold. Faithful to today's
`CREATE OR REPLACE`; incremental buys nothing on static 2-game data. Incremental/MERGE upgrade path
**documented in model docs, not built** (mirrors the "game-filterable SELECT → MERGE source" notes
already in the SQL). `stg_pbp` is `ephemeral` (inlines as a CTE; no physical table — preserves
today's behavior). Partition/cluster specs ported **verbatim** into `config()`:
`partition_by` RANGE_BUCKET(season_start_year, 1996..2041 step 1); `cluster_by` game_id
(gold: game_id, period; dims: cluster-only, no partition).

**Schema targeting** — override `generate_schema_name` so custom schema is used verbatim; per-folder
`+schema`: silver→`nba_silver`, gold→`nba_gold`, staging→`nba_silver`. Lands models in the EXISTING
dataset names (so the app's `nba_gold.events_with_location` reference is untouched).

**Auth / profiles** — `method: oauth` (reuses `gcloud auth application-default login` ADC; NO keyfile,
no secret in the file). `project: nba-data-architecture`, `location: us-central1` (must match bucket +
datasets). `profiles.yml` is **gitignored / kept in `~/.dbt/`, NOT committed** (dbt convention; secret
question moot). Setup steps go in the dbt README. Belt-and-suspenders: `.gitignore` `*.json` +
keyfile patterns in the dbt dir; grep for `keyfile|secret|token|password|private_key` before any commit.

**Tests** — port the SQL `-- Validation` blocks into dbt tests:
- generic (schema.yml): `unique`+`not_null` on keys (`event` (game_id,event_id); dim PKs;
  `player_team_season_id`; gold spine); `accepted_values` on `event_type`; `relationships`
  FK `event_participant.player_id → dim_player.player_id`.
- singular: `event_type='OTHER'` count = 0; gold 3PT-vs-PBP `'3PT'` agreement at **`severity: warn`**
  (it's a heuristic, must not fail the build).
- exact row-counts (936 events, 27 players) stay as **docs, not tests** (adding a game shouldn't break build).

**Old SQL** — keep `transform/*.sql` untouched until `dbt build` **parity proven** (row counts +
key-column checksum vs current tables), then delete in the same PR (git history keeps them; the
pedagogical comments migrate into model docs / `.yml` descriptions). One source of truth.

**App** — UNCHANGED. Gold output must stay schema-compatible (`nba_gold.events_with_location`,
same columns). App-touching is an explicit non-goal of the migration.

**dbt docs** — generate; lineage DAG (sources → stg_pbp → event/dims → gold) is the architecture
diagram for blog §2 + deck.

#### Build checklist — **COMPLETE 2026-08-06** (branch `dbt-migration`, not yet committed)

- ☑ `uv add dbt-bigquery` → dbt-core 1.12.0 + bigquery adapter 1.12.0
- ☑ `packages.yml`: `dbt-external-tables` 0.12.3 + `dbt_utils` 1.4.1 (added for composite-PK tests)
- ☑ `~/.dbt/profiles.yml` (oauth, us-central1, project `nba-data-architecture`); `dbt/.gitignore`
  covers `profiles.yml`, `*.json`, `*keyfile*`, `target/`, `dbt_packages/`, `logs/`
- ☑ `generate_schema_name` override macro; per-folder `+schema` → models land in existing datasets
- ☑ `sources.yml` — all 8 external tables; `stage_external_sources --vars 'ext_full_refresh: true'`
  **recreated all 8 from GCS** (proves the rebuild-from-lake path)
- ☑ `stg_pbp.sql` (ephemeral) — shared LPAD + season derive, factored out of the duplicated CTE
- ☑ `event.sql` + `event_participant.sql` (ref stg_pbp; partition/cluster config)
- ☑ dims: `dim_player/team/game/season.sql` + `player_team_season.sql` (refs `dim_season`)
- ☑ `gold/events_with_location.sql` (ref event + source shot_location; cluster game_id, period)
- ☑ `silver.yml` / `gold.yml` + 2 singular tests → **29 tests, all passing**
- ☑ `dbt build` → **PASS=37, ERROR=0, WARN=0** (8 models + 29 tests) in ~18s
- ☑ **PARITY PROVEN** — `COUNT(*)` + `BIT_XOR`/`SUM` of `FARM_FINGERPRINT(TO_JSON_STRING(row))`
  identical on all 8 tables before vs after. Physical layout identical too:
  `PARTITION BY RANGE_BUCKET(season_start_year, GENERATE_ARRAY(1996,2041,1)) CLUSTER BY game_id, period`
- ☑ `dbt docs generate` — catalog + lineage graph built
- ☑ Deleted `transform/` (superseded; preserved in git history at `7aaf55f`); root README updated
  (structure, tech-stack table, run steps, architecture diagram); secret scan clean; app verified
  working against the rebuilt table (no app code changed)

**Deprecation note:** dbt 1.12 requires generic-test args nested under `arguments:` — done, parse is clean.

### Gap 2 — Performance benchmark (before/after)

Pick one optimization on the core pipeline and show a concrete before/after on a measurable metric.

**Leading candidate:** the shot-map query on **clustered vs unclustered** `events_with_location` —
report **bytes scanned + query latency** (BigQuery gives bytes free via `--dry_run`, latency via job
stats). The gold model's `cluster_by=['game_id','period']` is already documented in-code as the
benchmark's subject. **Alternate framing:** external Parquet source vs native BQ table (also
available cheaply now that `dbt-external-tables` manages both).

**GRILL THESE BEFORE MEASURING — they decide whether the number survives Q&A:**

1. **What exactly is the "before"?** An unclustered/unpartitioned copy of gold, or the external-Parquet
   read path? These measure different things (block pruning vs storage format) — pick one and be able
   to say why it's the honest counterfactual.
2. **Cold vs warm.** BigQuery's **result cache will hand you a fake 10× speedup**. Disable it
   (`--nouse_cache` / `use_query_cache: false`) or the latency number is meaningless. Bytes-scanned is
   immune to this, which is an argument for leading with bytes.
3. **Trial count.** A single run is not a measurement — BigQuery latency has real variance from slot
   contention. Run N trials, report median (and ideally spread), not a lucky best-case.
4. **Scale caveat to state honestly:** at 936 rows / ~140 KiB, clustering may show little or no
   bytes-scanned win — BigQuery has a minimum scan granularity, and small tables can live in one
   block. Be ready to either (a) demonstrate on a synthetically scaled-up copy and say so plainly, or
   (b) report the honest null result and explain when clustering *would* pay off. A truthful null with
   good methodology scores better than a fabricated win.

- ☐ Choose the optimization + metric (bytes scanned / latency / cost) and define the counterfactual
- ☐ Build the "before" variant and measure (cache off, N trials)
- ☐ Build the "after" variant and measure (same conditions)
- ☐ Produce a clean chart/table of the delta (for blog + deck)
- ☐ Write up methodology — the blog rubric grades *methodology clarity*, not just the number

### Gap 3 — Deep Dive: Text-to-SQL agent (Option 2)

Natural-language → SQL over the curated gold layer, backed by Claude. Rendered through the
existing shot-map app as the surface.

Graded deliverables (from the plan):
- ☐ The agent: NL question → validated SQL → result over `nba_gold.events_with_location`
- ☐ Write-up: how schema design **enabled/constrained** the agent
- ☐ **Guardrails** — read-only, allow-list of tables/columns, row limits, SQL validation/sandboxing
- ☐ **Empirical eval** — ~20 representative business questions, report accuracy / success rate
- ☐ **Reflection** — where the agent fails or is unreliable, and why

> Fallback option if this stalls: ML make-probability model (Option 3).

### Gap 4 — Blog post + Final presentation

- ☐ **Blog post** (45 pts, 1000–1600 words): problem/domain, architecture + diagram, implementation
  & trade-offs, deep-dive + eval, benchmark numbers, visuals, reflection. Link public repo.
- ☐ **Final presentation** (35 pts, 7 min + 5 min Q&A): recap, architecture (call out dbt), live
  end-to-end demo, deep-dive demo, benchmark results, one key trade-off.
- ☐ Banner image for the blog.

---

## Milestones (Google Slides deck — reuse ONE deck for all)

| Milestone | Produces | Status |
|---|---|---|
| M0 — Team & Continuation Status (5) | Team name, members, continue-vs-fresh | ☐ |
| M1 — Bronze Layer (5) | Raw cloud layer + data footprint (source/format/size/update pattern) | ☐ |
| M2 — Silver Layer & Deep-Dive Plan (5) | Refined silver + which deep-dive + why + eval plan | ☐ |
| M3 — dbt, Benchmark Plan & Deep-Dive Status (5) | dbt set up + benchmark plan + deep-dive status | ☐ |

---

## Build order (dependency-driven)

1. **dbt migration** (Gap 1) — load-bearing; the benchmark and agent both sit on it. **Grill design first.**
2. **Performance benchmark** (Gap 2) — measure on the dbt-built gold table.
3. **Text-to-SQL deep dive** (Gap 3) — reads the gold layer, renders via the app.
4. **Blog + presentation** (Gap 4) — assembled once 1–3 exist.

---

## Working agreements

- Grill/stress-test each phase's design **before** writing code.
- Christopher drives all git / GitHub; check in before git steps.
- Keep docs lean.

## Open questions to confirm

- ☑ **GCP env still live (verified 2026-08-06):** bucket `nba-data-architecture-lake` (bronze/ + silver/),
  all 8 external + native silver tables, gold `events_with_location` clustered by (game_id, period) all
  intact in project `nba-data-architecture`. Gold sanity: 936 events / 173 located / 2 games — matches
  last-term validation exactly.
- ☑ **Target project = `nba-data-architecture`** (decided 2026-08-06). NOTE: a NEW empty project
  `msds681-lakehouse` exists and is the *active* gcloud project this term, but the lakehouse work STAYS in
  `nba-data-architecture` (all data there; zero migration). dbt profile pins `project: nba-data-architecture`
  explicitly, so the active-project mismatch is harmless.
- ☐ Same team + repo, or any reshuffle? (assumed same: Denver Chicken Nuggets, chris-monzon/nba_data_platform)
