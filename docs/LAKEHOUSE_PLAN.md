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

#### LOCKED SPEC (grilled + decided 2026-08-06)

**Subject: the tracking table, not gold.** The optimization is **physical table arrangement**
(partitioning + clustering). Measured on `nba_silver.player_location` — 737K rows/game, ~43 MB/game
native, **~50 games ≈ 2.2 GB**.

*Why not gold* (the original candidate): `events_with_location` is event-grain — 468 events/game,
148 bytes/row. One full season caps at ~85 MB; even all 636 available tracking games reach only
~40 MB. That is far under the ~1 GB where BigQuery block pruning becomes significant, so a gold
benchmark is a **guaranteed null at any reachable scale**. The volume only exists in the 25 Hz
tracking layer. *Multi-season PBP backfill was considered to inflate gold and REJECTED* — 15 seasons
of PBP against 1 season of tracking is an incoherent dataset, and era schema drift is real ingestion
risk. Staying entirely within 2015-16.

**Workload — the access pattern shift.** Today everything is arranged around *one game at a time*
(the shipped dashboard's pattern). The intended future is coach-style questions: any player, any
team, any opponent, across games. Different filter ⇒ different arrangement. That mismatch **is** the
benchmark: the "before" is not a strawman, it is the layout actually in production.

Three discriminating queries:
- **Q1** — player + one specific game (point lookup)
- **Q2** — player, across games (broad scan)
- **Q3** — team, across games (broad scan)

**Partition key = `game_date`.** Cardinality rule: partition low/moderate, cluster high. Distinct
values here — team ~30, **game_date ~50**, player ~300. Date only *feels* high-cardinality; it is the
same order as team. Basketball has no doubleheaders, so date is 1:1 with game *for a given team* —
one column serves both game-level and time-range questions. `game_date` already exists as a `DATE` in
`dim_game` (also `home_team_id`/`away_team_id`, so **opponent is derivable**); joins on `game_id`.
**No new ingestion or parsing needed.**

**Variants — 7 tables.** One axis varied (cluster key) at fixed partitioning, plus the pre-partition
baseline. All variants carry **identical columns** (incl. `opponent_team_id`) — only the physical
arrangement differs, or the bytes-scanned numbers aren't comparable.

| # | Partition | Cluster | Role |
|---|---|---|---|
| A | none | game | **the "before"** — shipped today |
| B | date | game | isolates partitioning alone |
| C | date | player | player-first, single |
| D | date | team | team-first, single |
| E | date | (player, team) | 2nd column: **no new info** (team determined by player) |
| F | date | (team, player) | 2nd column: **genuinely refines** |
| G | date | (player, opponent) | 2nd column: new info, but below block granularity? |

Attribution: A→B = value of partitioning. B→C = value of switching cluster key. C/D/E/F/G = cluster
order + second-column contribution. Three variants (A, B, and one more) would suffice for the bare
before/after; the extra tables are cheap and convert asserted claims into measured ones.

**PRE-REGISTERED PREDICTIONS** (recorded *before* measuring — this is what makes it a benchmark and
not an anecdote):

| | Q1 player+game | Q2 player, all games | Q3 team, all games |
|---|---|---|---|
| A | poor | poor | poor |
| B | good | poor | poor |
| C | **best** | **best** | poor |
| D | poor | poor | **best** |
| E | ≈ C | ≈ C | ≈ C (poor) |
| F | good | good | **best** |
| G | ≈ C | ≈ C | poor |

Expected thesis: **F wins on total** — C is the specialist that collapses on team questions, F gives
up a little and keeps both. *The composite key beats the specialist because real workloads are mixed.*
E and G expected flat vs C, supporting the practical takeaway: **the leading cluster column does
nearly all the work.**

**Decision rule:** minimize total bytes across query types, **assuming equal weighting** between
player and team questions (stated assumption — measurement gives the *cost* of the trade-off, not the
*choice*; picking a side needs domain knowledge no benchmark supplies).

**Metric.** **Bytes scanned is the headline** — deterministic, what BigQuery bills, and a property of
the arrangement itself. Latency is secondary: median of ~10 runs with spread, because it reflects the
arrangement *plus* whatever else the cluster is doing. **Result cache OFF** (`--nouse_cache`) or the
latency number is fabricated; bytes is immune either way.

**Sample:** ~50 games **spread across the league** (not one team), **weighted** so a few teams have
~8 games each — otherwise a player's team appears in ~2 of 50 games and the cross-game queries have
nothing to span. Sampling rule fixed in advance and not touched after seeing results.

**Disclosed limitations** (blog is graded on methodology clarity, not the number):
1. ~1 game/date in our sample vs ~7 at full season scale — date pruning will look **flattering**.
   Include a rough back-of-envelope projection to full scale, not a computation.
2. Equal weighting assumed between player and team questions.
3. ~1s fixed BigQuery per-query overhead (noted in `app/queries.py`) damps the latency ratio — expect
   bytes to improve far more than latency, and explain *why* the two disagree.
4. `game_id` runs sequentially through the season, so it **correlates with date**. Variant A may prune
   Q1 better than "no partitioning" implies. If so, call it out — an existing key doing hidden work.

**Blast radius: additive only.** Variants are new tables in a **scratch dataset**, built by reading
from silver. `player_location`, `dim_game`, gold, the dbt models, and the app are all **untouched**;
the scratch dataset drops without a trace. (Adopting a winning arrangement into a real table is a
separate, optional post-benchmark decision — and an arrangement change, not a schema change.)

#### Build checklist

- ☑ Choose the optimization + metric and define the counterfactual (locked above)
- ☐ **Write a manifest generator** — `games.csv` is hand-maintained today (the 2 existing rows were
  typed in); there is no builder script. Tracking filenames carry date + teams but **no game_id**
  (`01.01.2016.CHA.at.TOR.7z`), so game_id must come from joining the PBP season data on date + teams.
  636 archives are listed in the upstream repo's `/data`. **Gotcha:** team abbreviations differ between
  sources (`PHX`/`PHO`, `BKN`/`BRK`, `CHA`/`CHO`) — needs an alias map or games silently drop. Verify
  the join matches the expected count before trusting it.
- ☐ Select ~50 games. **SAMPLING RULE (fixed 2026-08-06, coverage-based — NOT revised after seeing
  results):**
  1. Rank all 30 teams by number of `.7z` archives available upstream (tracking coverage).
  2. Take the **top 5 by coverage**, forcing **GSW and CLE** into that set (already in the manifest;
     2016 Finals matchup, so shot maps are recognizable in the demo).
  3. **~8 games from each** of those 5 teams ⇒ ~40 games.
  4. **~10 more scattered** across the remaining teams to keep the league spread.

  Rationale to state in the write-up: coverage-based selection is mechanical and stated in one
  sentence — it does not look like teams were picked to flatter the result. The weighting exists so a
  player's team appears in ~8 of 50 games rather than ~2, which is what makes the cross-game queries
  (Q2/Q3) have anything to span.
- ☐ Resilient runner — per-game failures logged and skipped, not fatal (see tracking-QC note below)
- ☐ Download + parse tracking for the sample (local, ~1–2 hrs background).
  **Footprint: ~87 MiB/game bronze raw JSON, ~15 MiB/game silver parquet** ⇒ ~50 games ≈ 4.3 GB bronze,
  ~750 MB silver parquet, ~2.2 GB as a native BQ table.
- ☐ Build the 7 variants in a scratch dataset (identical columns, arrangement-only differences)
- ☐ Measure: 3 queries × 7 variants, bytes via dry-run + latency median-of-10, cache off
- ☐ Compare results against the pre-registered prediction table — including where it was wrong
- ☐ Produce a clean chart/table of the delta (for blog + deck)
- ☐ Write up methodology + the four disclosed limitations

**Tracking-QC note (surfaced while planning the load):** game `0021500622` was dropped manually last
term for misaligned clocks (37% of events missing moments). At ~50 games that doesn't scale — replace
the manual drop with **per-game QC metrics** (event coverage %, located-shot rate) stored as a model,
with gold carrying a quality flag instead of games being silently excluded. Note that
`parse_tracking.py` is **PBP-independent**, so the alignment problem does **not** affect
`player_location` — the benchmark is immune to it; only gold's shot locations are degraded.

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
