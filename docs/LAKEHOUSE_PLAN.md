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
1. **Date density (now measured, and it confirms the estimate).** The sample is **1.30 games/date**
   (43 games over 33 dates) against **7.48 games/date** upstream (636 games over 85 dates). So a
   date partition here holds ~1 game where at real density it holds ~7, and date pruning will look
   **flattering** by roughly that factor. Include a rough back-of-envelope projection to full scale,
   not a computation.
   *Note on scope:* the upstream tracking data covers only **2015-10-27 → 2016-01-23** — the first
   ~3 months, not a full season. Within that window density is genuine, so **loading all 636 games
   would remove this limitation outright** rather than disclose it. Deferred: 636 games is ~55 GB of
   bronze JSON against 22 GB free local disk, so it needs bronze streamed straight to GCS or deleted
   per-game after parse, plus ~10–20 hrs of parsing. Optional expansion once the 43-game numbers exist;
   rerunning is a config change (reload → dbt → rebuild the 7 variants), not a redesign.
2. Equal weighting assumed between player and team questions.
3. ~1s fixed BigQuery per-query overhead (noted in `app/queries.py`) damps the latency ratio — expect
   bytes to improve far more than latency, and explain *why* the two disagree.
4. `game_id` runs sequentially through the season, so it **correlates with date** — now **confirmed**:
   sorted by `game_id`, game_date is non-decreasing across all 43 sampled games with **zero
   violations**. So variant A's existing `game_id` clustering already encodes date order and may prune
   date-shaped queries better than "no partitioning" implies. Expect A→B (the value of partitioning) to
   understate what partitioning is worth on a table whose sort key is *not* accidentally chronological.
   Call this out — it is an existing key doing hidden work, and it makes the "before" harder to beat.

**Blast radius: additive only.** Variants are new tables in a **scratch dataset**, built by reading
from silver. `player_location`, `dim_game`, gold, the dbt models, and the app are all **untouched**;
the scratch dataset drops without a trace. (Adopting a winning arrangement into a real table is a
separate, optional post-benchmark decision — and an arrangement change, not a schema change.)

**Two latent defects the 20× data increase exposed** (both dormant at 2 games; good blog material,
since the point is that a small sample validates less than it appears to):

1. **Parquet schema drift from an all-null column.** `0021500659` locates zero shots, so pandas wrote
   `shooter_x/y`, `ball_x/y`, `release_game_clock` as Parquet type `null` rather than `double`.
   BigQuery unions the per-game external files by schema, so one such file broke the whole gold build
   (`unsupported Parquet type(INT32) for GoogleSQL type(FLOAT64)`). Fixed in the *writer* —
   `parse_shot_locations.py` now pins those columns to `float64`, so the written schema is identical
   regardless of content. A per-game-file lake layout means **any** game can poison the shared schema.
2. **A primary key that was wrong, not just untested.** `event_participant` declared
   PK = `(game_id, event_id, player_id)` with the comment "a player can't fill two slots of one event."
   False: on a jump ball the winner is both jumper (PLAYER1) and tip recipient (PLAYER3) — *"Jump Ball
   Lopez vs. Canaan: Tip to Lopez"* puts one player id in slots 1 and 3. Zero occurrences in the 2-game
   sample, **3 at 43 games**. Grain corrected to `(game_id, event_id, participant_slot)`, which the
   unpivot makes unique by construction. No columns changed — `participant_slot` already existed.

#### RESULTS (measured 2026-08-06, `benchmark/results.csv`)

All 7 variants: 33,658,257 rows / 2.29 GB each — identical payload, arrangement-only differences.
Subject: Porzingis (9 of 43 games) / NYK. **GB actually scanned**, cache off, 10 runs per cell:

| variant | Q1 player+game | Q2 player, all games | Q3 team, all games | **TOTAL** |
|---|---|---|---|---|
| A none / game *(before)* | 0.0331 | 0.6526 | 0.4732 | **1.1589** |
| B date / game | 0.0331 | 0.6526 | 0.4732 | **1.1589** |
| C date / player | 0.0168 | **0.1780** | 0.5293 | 0.7241 |
| D date / team | 0.0166 | 0.4884 | **0.0896** | **0.5946** ← best |
| E date / (player, team) | 0.0143 | 0.1816 | 0.5257 | 0.7216 |
| F date / (team, player) | **0.0052** | 0.3619 | 0.2351 | 0.6022 |
| G date / (player, opponent) | 0.0056 | 0.1883 | 0.5275 | 0.7214 |

**Best arrangement cuts total bytes 1.95× vs the shipped layout** (1.1589 → 0.5946 GB); per-query the
gap reaches **5.3×** (Q3, A→D) and **6.4×** (Q1, A→F).

**Scorecard against the pre-registered predictions** — two hits, two misses, and the misses are the
interesting part:

- ✅ **C best on Q2, D best on Q3.** The specialist beats everything on its own question.
- ✅ **E ≈ C and G ≈ C** (0.7216 / 0.7214 vs 0.7241 — inside 0.4%). Confirms the practical takeaway:
  **the leading cluster column does nearly all the work.** Adding a second column changed almost
  nothing whether it was redundant (E, team determined by player) or genuinely new (G, opponent).
- ❌ **"F wins on total" — WRONG, D did** (0.5946 vs 0.6022). The composite key came second, and the
  margin is only 1.3%, so the honest reading is *tie, with the specialist nosing ahead* — not the
  clean "composite beats specialist" story that was predicted. Why D holds up on the player question
  it should have lost: player → team is a functional dependency, so clustering by team **partially
  clusters by player for free**. E's redundancy (predicted, found) and D's free partial ordering
  (unpredicted) are the same fact seen from two directions.
- ❌ **"A → B shows the value of partitioning" — WRONG, A ≡ B exactly**, to four decimals, on all
  three queries. Partitioning by date bought **literally zero**. This is *disclosed limitation #4
  landing exactly as feared*: `game_id` is monotonic in date (verified, zero violations across 43
  games), so the shipped table's existing `game_id` clustering **already encodes date order** and
  prunes as well as a date partition can. The "before" was stronger than it looked, and the benchmark
  had to beat it on cluster key rather than on partitioning. An accidental correlation was doing the
  work of a deliberate design choice.

**Latency: no movement, as predicted.** Every cell landed at 0.55–0.78s median regardless of
arrangement, against bytes ratios up to 5.3×. Disclosed limitation #3 confirmed — BigQuery's ~1s fixed
per-query overhead swamps the difference at this scale. The two metrics disagree because they measure
different things: bytes is what the arrangement *causes* and what Google bills; latency at 2 GB is
mostly the cost of asking. **Reporting only latency here would have produced a confident null.**

**Methodology correction worth its own paragraph.** The plan specified collecting bytes via `dry_run`
because dry runs are free. That **cannot measure clustering**: a dry run is a planning-time estimate,
and BigQuery does not know which clustered blocks it can skip until it executes, so it returns the
unpruned upper bound. The first run produced a perfect null — every variant identical on Q2/Q3 — which
reads exactly like "clustering does nothing." It was the instrument, not the finding: the same query
dry-runs at 0.5385 GB on both A and C while actually scanning 0.4351 vs 0.1187 GB. Headline bytes now
come from the completed job; the dry-run figure is kept per cell as evidence of the gap (`gb_dry_run`
in results.csv). *Partition* pruning does show up in a dry run, which is what makes the trap
convincing — the estimate looks right until clustering is the thing being tested.

#### Build checklist

- ☑ Choose the optimization + metric and define the counterfactual (locked above)
- ☑ **Manifest generator** (`ingestion/build_manifest.py`) — `games.csv` was hand-typed for the
  original 2-game run; this builds it mechanically. Two planning assumptions were **wrong** and are
  corrected here:
  - *Assumed:* game_id must come from joining PBP on date + teams, since filenames
    (`01.01.2016.CHA.at.TOR.7z`) carry no game_id. *Actual:* the tracking JSON header carries
    **`gameid` and `gamedate` directly** — `parse_dims.py` already reads `gamedate` from it. The
    generator reads identity off the file, so **no PBP join at all**. This also removes a real
    correctness risk: that join is ambiguous whenever a matchup recurs and only some meetings were
    published, and it would mis-pair silently.
  - *Assumed:* team abbreviations differ across sources (`PHX`/`PHO`, `BKN`/`BRK`, `CHA`/`CHO`) and
    need an alias map. *Actual:* **both sources use the identical 30 abbreviations** — verified by
    set comparison. No alias map needed.
- ☑ Select ~50 games — **yielded 43**. **SAMPLING RULE (fixed 2026-08-06, coverage-based — NOT
  revised after seeing results):**
  1. Rank all 30 teams by number of `.7z` archives available upstream (tracking coverage).
  2. Take the **top 5 by coverage**, forcing **GSW and CLE** into that set (already in the manifest;
     2016 Finals matchup, so shot maps are recognizable in the demo).
  3. **~8 games from each** of those 5 teams ⇒ ~40 games.
  4. **~10 more scattered** across the remaining teams to keep the league spread.

  Rationale to state in the write-up: coverage-based selection is mechanical and stated in one
  sentence — it does not look like teams were picked to flatter the result. The weighting exists so a
  player's team appears in ~8 of 43 games rather than ~2, which is what makes the cross-game queries
  (Q2/Q3) have anything to span.

  **Why 43 and not 50:** head-to-head games between two top-5 teams count toward both teams' quotas,
  so 5 × 8 = 40 slots collapse to 33 unique games; + 10 scatter = 43. The rule was left as written
  rather than tuned to hit a round number. Result: all 30 teams present, top 5 at 8 games each,
  ~1.9 GB — still well clear of the ~1 GB threshold the benchmark needs. Games already in the manifest
  are force-included (they are ingested and in BigQuery; dropping them would orphan loaded data).
- ☑ Resilient runner (`ingestion/run_all.py`) — failures are **per-stage, not per-game**: a game whose
  shot locating fails keeps its tracking rows, because `parse_tracking` is PBP-independent and
  `player_location` (the benchmark subject) is unaffected by clock misalignment. Nothing is dropped
  silently; every failure and QC number lands in `ingestion/parse_report.csv`, and excluding a game is
  a later explicit decision made against that report. `fetch_pbp` no longer raises on a game with no
  PBP rows — it records and continues, so one bad game can't cost the other 42.
- ☑ Download + parse tracking for the sample. **Cloud execution was considered and rejected**: measured
  cost is ~17s/game (tracking 7.5s, dims 4.5s, shots 4.8s) plus a one-time ~8s season-CSV load, so 43
  games is **~12 min serial** — less than it would take to finish the stub `ingestion/Dockerfile` and
  stand up Cloud Run. The runner parallelizes per game anyway (`--workers`), which is what would make
  the optional all-636 expansion cheap (~3 hrs serial → ~20 min on 12 cores).
  **Footprint (measured): 3.9 GB bronze JSON for 43 games** (~90 MiB/game), ~15 MiB/game silver parquet,
  ~1.9 GB as a native BQ table.
- ☑ Build the 7 variants in a scratch dataset (`benchmark/build_variants.py` → `nba_benchmark`;
  identical columns, arrangement-only differences; 2.29 GB each). Additive — silver/gold/app untouched.
- ☑ Measure: 3 queries × 7 variants (`benchmark/run_benchmark.py`), **actual** bytes + latency
  median-of-10, cache off. Dry-run bytes retained per cell but NOT the headline (see correction above).
- ☑ Compare results against the pre-registered prediction table — 2 hits, 2 misses, both recorded
- ☑ Produce a clean chart/table of the delta — `benchmark/plot_results.py` →
  `benchmark/benchmark_delta.png`. Two panels: stacked total bytes by query (composition shows the
  winner is the variant with no catastrophic column, not the best-at-one-question specialist), and
  bytes-vs-latency relative to the shipped layout (the reason bytes had to be the headline).
- ◐ Write up methodology + the four disclosed limitations — **draft scaffold done**
  (`docs/BENCHMARK_WRITEUP_DRAFT.md`): structure, must-hit points and every measured number,
  deliberately NOT prose. Final wording gets written in Christopher's own voice during the Gap 4
  blog pass. Sections are marked for which survive compression into the ~250-350 blog words.
- ☐ **DROP the `nba_benchmark` scratch dataset — after the blog post is submitted (due Fri 2026-08-14).**
  It holds 7 × 2.29 GB ≈ **16 GB** of BigQuery storage and accrues cost until removed. Everything the
  write-up needs is already captured in `benchmark/results.csv` and `benchmark/benchmark_delta.png`,
  and `benchmark/build_variants.py` rebuilds it from silver in one command, so nothing is lost:
  `bq rm -r -f -d nba-data-architecture:nba_benchmark`

**Tracking QC — measured across all 43 games** (`ingestion/parse_report.csv`). The manual drop of
`0021500622` last term is replaced by per-game metrics; nothing is excluded silently.

*Result: **43/43 games ran every stage with zero failures**, producing **33.7 M `player_location` rows**
(683 MB silver Parquet, 552 MB of it `player_location`).* Shot locating: **median 90.9%, mean 87.0%**
(6,293 of 7,236 shots located), 22 of 43 games at ≥90%.

Two distinct failure modes, not one:
- **Clock misalignment** (the known one) — 8 games below the 80% floor, worst `0021500622` at 46.9%.
  So the problem is **real but not widespread**: it materially degrades ~19% of games and cripples one.
- **Empty source archive** (new) — `0021500659` is a **1 MB shell**: 466 events, **zero moments**, so it
  contributes **0 rows**. Every stage "succeeded" while writing nothing. Silent-empty is the failure most
  likely to reach the warehouse unnoticed, so `run_all.py` now scores *output* rather than just exit
  status and flags it separately from low-located. 1 of 43 archives (2.3%) is a shell — budget for a
  similar rate if the load is ever expanded to all 636.

**This does not affect the benchmark.** `parse_tracking.py` is PBP-independent, so clock misalignment
cannot touch `player_location` — only gold's shot locations degrade. The one game that *does* matter is
`0021500659`, because 0 rows means it adds nothing to the benchmark table; it is a candidate for
exclusion on data-absence grounds, not quality grounds. Still an explicit decision, not an automatic drop.

### Gap 3 — Deep Dive: Text-to-SQL agent (Option 2)

Natural-language → SQL over the curated gold layer. Rendered through the existing shot-map app as
the surface.

**Design grilled + locked 2026-08-06 — see [`GAP3_DESIGN_DECISIONS.md`](GAP3_DESIGN_DECISIONS.md)**
for the 13 decisions (`TS1`–`TS13`), the alternatives rejected and why, and the two dbt bugs the
design work uncovered. Summary: Gemini free tier; 6-table allow-list (gold + 4 dims +
`event_participant`); schema context generated from the dbt manifest + a conventions glossary;
guardrails enforced against BigQuery's resolved query plan; 18-question eval frozen before build,
graded on 3 tiers, scored single-shot *and* with one retry; new "Ask" tab beside the untouched
dashboard.

Graded deliverables (from the plan):
- ☑ The agent: NL question → validated SQL → result over `nba_gold.events_with_location`.
  Gemini 3.5 Flash Lite, structured `{sql, refusal}` output, surfaced as an "Ask" tab beside the
  untouched shot map (`agent/sql_agent.py`, `app/ask.py`).
- ☑ **Guardrails** — dry-run plan gate (statement type + allow-list checked against BigQuery's
  *resolved query plan*, not the SQL text), byte ceiling, row cap. 17 adversarial tests
  (`agent/guardrails.py`, `tests/test_guardrails.py`).
- ☑ **Empirical eval** — 19 questions frozen *before* any agent code existed; **9/15 answerable
  single-shot, 11/15 with one retry; 12→14 executing; 3/3 refusals**; q19 partial
  (`agent/eval_set.yaml`, `agent/eval_expected.json`, `agent/eval_results.json`).
- ◐ Write-up: how schema design **enabled/constrained** the agent — scaffold + all numbers in
  [`GAP3_WRITEUP_DRAFT.md`](GAP3_WRITEUP_DRAFT.md); prose written during the Gap 4 blog pass.
- ◐ **Reflection** — four failures categorized with evidence; same scaffold, §7.

**Deferred, and disclosed rather than hidden** (`GAP3_WRITEUP_DRAFT.md` §9): single eval run so no
variance estimate; T3 coverage-awareness assessed by reading, not automated; one model only —
the harness is model-agnostic and the set is frozen, so a comparison run is a config change.

**Unplanned dividend:** designing the agent found three warehouse defects — a `coalesce` silently
dropping 5.3% of `description`, `role` sitting NULL when three relationships verify exactly, and
`points` being uncomputable from typed columns. All fixed; see `GAP3_DESIGN_DECISIONS.md`.

> Fallback option if this stalls: ML make-probability model (Option 3). **Not needed — Option 2 shipped.**

### Gap 4 — Blog post + Final presentation ← **ALL THAT REMAINS**

- ☐ **Blog post** (45 pts, 1000–1600 words): problem/domain, architecture + diagram, implementation
  & trade-offs, deep-dive + eval, benchmark numbers, visuals, reflection. Link public repo.
- ☐ **Final presentation** (35 pts, 7 min + 5 min Q&A): recap, architecture (call out dbt), live
  end-to-end demo, deep-dive demo, benchmark results, one key trade-off.
- ☐ Banner image for the blog.

#### START HERE — the material already exists

**Gaps 1–3 are code-complete and merged.** Nothing needs building; the work is **compression and
voice**. The two scaffolds below carry every measured number and between them far exceed 1,600
words, so the job is cutting, not researching.

| asset | what it gives you |
|---|---|
| [`BENCHMARK_WRITEUP_DRAFT.md`](BENCHMARK_WRITEUP_DRAFT.md) | Gap 2 §1–§9, ⭐-marked for compression. Budget ~250–350 words |
| [`GAP3_WRITEUP_DRAFT.md`](GAP3_WRITEUP_DRAFT.md) | Gap 3 §1–§10, same convention. Budget ~300–400 words |
| [`GAP3_DESIGN_DECISIONS.md`](GAP3_DESIGN_DECISIONS.md) | TS1–TS13 with rejected alternatives — the trade-off discussion the rubric asks for |
| [`project-dbt-migration-decisions`](../dbt/) (memory) | D1–D9 + Q&A defense prep for the dbt section |
| `docs/architecture.html`, `docs/dbt_lineage_graph.png` | architecture + lineage visuals |
| `benchmark/benchmark_delta.png`, `benchmark/results.csv` | benchmark chart + raw numbers |
| `agent/eval_results.json` | per-question agent output, for quoting a real refusal verbatim |
| `schema/er_diagram.md`, `schema/CHANGES.md` | schema visual + numbered design changes |

**Screenshots still to capture** (`GAP3_WRITEUP_DRAFT.md` §10): the Ask tab rendering a shot map,
and — most persuasive — the Ask tab *refusing*, with the conference explanation visible.
Run: `uv run streamlit run app/streamlit_app.py`.

**The through-line worth building the post around:** every new consumer of the warehouse surfaced a
latent defect, and each one was *an assumption written as a comment that happened to hold on the
small sample*. Scaling 2→43 games found a wrong primary key; building the agent found a lossy
`coalesce` and made points computable for the first time. That single thread ties all three gaps
together and is more interesting than any individual number.

**Word budget is the binding constraint.** 1,000–1,600 total across problem/domain, architecture,
implementation, deep dive, benchmark, visuals and reflection — so the benchmark and deep dive get
roughly 600–750 words *combined*.

---

## Milestones (Google Slides deck — reuse ONE deck for all)

| Milestone | Produces | Status |
|---|---|---|
| M0 — Team & Continuation Status (5) | Team name, members, continue-vs-fresh | ☐ |
| M1 — Bronze Layer (5) | Raw cloud layer + data footprint (source/format/size/update pattern) | ☐ |
| M2 — Silver Layer & Deep-Dive Plan (5) | Refined silver + which deep-dive + why + eval plan | ☐ |
| M3 — dbt, Benchmark Plan & Deep-Dive Status (5) | dbt set up + benchmark plan + deep-dive status | ☐ |

> **Status unconfirmed, deliberately deprioritized.** These boxes were never ticked in this repo,
> but the deck lives in Google Slides outside it, so ☐ here does not mean "not submitted".
> Raised 2026-08-06 and Christopher chose to focus on the build instead. **Confirm against Canvas
> before spending time on them** — don't re-litigate from this table alone.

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
  intact in project `nba-data-architecture`. Gold sanity at the time: 936 events / 173 located / 2 games,
  matching last-term validation exactly. **Superseded 2026-08-06 by the Gap 2 scale-up — gold is now
  19,791 events / 6,293 located / 43 games** (2015-10-27 → 2016-01-23).
- ☑ **Target project = `nba-data-architecture`** (decided 2026-08-06). NOTE: a NEW empty project
  `msds681-lakehouse` exists and is the *active* gcloud project this term, but the lakehouse work STAYS in
  `nba-data-architecture` (all data there; zero migration). dbt profile pins `project: nba-data-architecture`
  explicitly, so the active-project mismatch is harmless.
- ☐ Same team + repo, or any reshuffle? (assumed same: Denver Chicken Nuggets, chris-monzon/nba_data_platform)
