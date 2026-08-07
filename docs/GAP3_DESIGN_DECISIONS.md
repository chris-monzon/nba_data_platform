# Gap 3 — Text-to-SQL agent: design decisions

Decision record for the MSDS 681 deep dive (`docs/LAKEHOUSE_PLAN.md` §Gap 3). Grilled and locked
**2026-08-06**, before any code was written. Same format as [`schema/CHANGES.md`](../schema/CHANGES.md):
what was decided, what was rejected, and why.

## Method

Every decision below was made against a measurement, not an assumption — the repeated lesson from
the two prior gaps (see *Bugs found while designing*). Where a claim could be checked against the
warehouse, it was checked first, and two of those checks reversed a decision that had already been
made. Decisions are prefixed `TS` to avoid colliding with the benchmark's Q1–Q3 query shapes.

---

## Decisions

1. **`TS1` — Allow-list is 6 tables, not gold alone.** `nba_gold.events_with_location` plus
   `dim_game`, `dim_team`, `dim_player`, `player_team_season`, and `event_participant`.
   *Rejected: gold only.* Gold is not self-sufficient — it carries `event_player_name` (so players
   are askable by name) but only `event_team_id`, a raw integer like `1610612752`, and it has **no
   `game_date`**, no home/away, and no opponent. Gold alone therefore cannot answer *"how many shots
   did the Knicks take"*, *"what happened in December"*, or *"how did he do against Golden State"* —
   not because the model is weak but because the columns do not exist. Two of the three benchmark
   question shapes die on gold alone. `app/queries.py` already joins out to `dim_game` and `dim_team`
   for exactly this reason. *Rejected: adding `nba_silver.event`* — it is a near-duplicate of gold
   (gold = `event` LEFT JOIN `shot_location`), so exposing both gives the agent two ways to answer
   one question, one of which lacks `has_shot_location`. *Rejected: `player_location`* — 33.7 M rows
   at 25 Hz; the grain (game × moment × player) is the hardest thing in the warehouse for a model to
   reason about, and it is the one table where a wrong query costs real money. It would have made the
   Gap 2 benchmark connection literal rather than by analogy; borrowing the *shapes* was judged
   enough. `nba_benchmark` is excluded outright — scratch tables, not a layer.

2. **`TS2` — Correctness is a frozen expected answer, auto-graded, across three tiers.** Reference
   SQL is hand-written and its answer frozen **before any agent run**; grading compares the *value*,
   not the result shape. Tiers: **T1** the SQL executes, **T2** the answer is correct, **T3** the
   coverage trap is handled. *Rejected: exact result-set match* — it punishes correct answers
   returned in a different shape (one scalar vs a one-row table vs a ranked list), so the effort goes
   into shape-normalisation code instead of measurement. *Rejected: human judgment per question* —
   not reproducible, not cheaply rerunnable when the prompt changes, and it means grading a system
   you built, with unconscious leniency landing exactly on the borderline cases where the interesting
   failures live. *Rejected: SQL-validity only* — that measures the guardrails, not the agent
   (`SELECT COUNT(*) FROM gold WHERE event_player_name = 'Kristaps Porzingis'` returns 247, executes
   cleanly, passes every guard, and counts rebounds and substitutions as shots). It is retained as
   the secondary T1 number, never the headline.

3. **`TS3` — Schema context is generated from `dbt/target/manifest.json`, plus a small hand-written
   glossary.** The agent's prompt is built from the same YAML that tests the warehouse, so the two
   cannot drift: change a model and its tests and the agent's context move together. This is also
   the strongest available answer to the graded question *"how did your schema design enable the
   agent?"* — mechanically, it did. *Rejected: manifest only.* It is the cleanest experiment (every
   failure traces to a documentation gap), but `"shots" = field-goal attempts` is **not** a
   documentation gap — no warehouse should encode a sport's conversational conventions, and forcing
   it into a model description to help the agent lets the agent corrupt the warehouse docs.
   *Rejected: hand-written prompt only* — a second schema definition outside the tested one, which
   rots silently the moment a model changes. *Rejected: raw `INFORMATION_SCHEMA` DDL* — it strips
   every description, including the uneven-coverage warning that is the single most important thing
   the agent needs to know. **Prerequisite:** the four dims are nearly undocumented (`dim_game` at
   54 chars, and **zero** column descriptions across `dim_game`/`dim_team`/`dim_player`/
   `player_team_season`), so the agent could not know `game_date` exists. Writing them is dbt work
   that improves Gap 1, not agent scaffolding.

4. **`TS4` — Guardrails are three code layers, enforced against BigQuery's resolved query plan.**
   Every generated query is dry-run first (free, ~200 ms): reject unless `statement_type` is
   `SELECT` and every entry in `referenced_tables` is allow-listed; then execute with
   `maximum_bytes_billed` as a ceiling and an injected row cap. **The plan, not the SQL text, is the
   thing checked** — a text scan for `DROP` is defeatable by comments, casing, or nesting, whereas
   the plan is by definition what BigQuery will actually read. Verified against the live warehouse:
   a legitimate join resolved both tables; `player_location` was caught; `DROP TABLE` and `DELETE`
   were caught by statement type; and a denied table buried **two CTEs deep** was still reported.
   *Rejected: prompt-level instructions* — a request, not a control; it fails open, and you find out
   by looking at your warehouse. *Rejected: SQL parsing* — see above. *Rejected: a read-only service
   account* — genuinely stronger (destructive SQL would fail at IAM even if every Python check were
   bypassed), but it is the only option adding infrastructure rather than code, and the app runs
   locally under the developer's own ADC. If the app is ever deployed somewhere reachable, this
   should be revisited — via impersonation, not a downloaded key, to preserve the no-committed-secrets
   posture established for the dbt profile.

5. **`TS5` — Eval is 18 questions in 6 fixed strata, including a deliberately unanswerable one.**
   Strata: player + one game, player across games, team across games (the Gap 2 Q1–Q3 shapes),
   non-shot events, the coverage trap, and **unanswerable**. Two headline numbers: accuracy on the 15
   answerable, and refusal rate on the 3 unanswerable, where *correct* means declining. The course
   text specifies only "a test set of representative business questions" — 18 is our choice, argued
   on granularity rather than compliance: at 8 questions each one moves the headline by 12.5%, so a
   single ambiguous item swings the result more than any real capability difference.
   *Rejected: answerable questions only* — it measures the happy path and leaves the graded
   11-point reflection with nothing planned to reflect on; the empty-column trap (`TS12`) is the best
   finding available in this warehouse and that option excludes it by construction.
   *Rejected: adversarial-heavy* — the headline stops describing real use and reads as a set built
   to fail. *Rejected: a second model drafting the questions* — it attacks author bias, which is a
   real concern, but a model seeing only the schema writes schema-shaped questions rather than the
   coach-shaped ones the project is about, and curation reintroduces the bias anyway.

6. **`TS6` — Both attempt modes are measured and reported.** Score every question single-shot, then
   allow exactly one retry with the error text fed back, and score again. This is not extra work —
   it is a second experiment inside the harness already being run, and it partitions failures for
   free. Retry is good at *mechanical* errors (hallucinated column, bad cast) because the error
   message names the problem, and useless against *semantic* ones, where the SQL runs perfectly and
   returns the wrong thing — those come back with no error at all. The failures that survive retry
   are the reflection. *Rejected: single-shot only* — every real product retries, and "it was
   simpler" is weak when the loop is ten lines. *Rejected: reporting the post-retry number alone* —
   it conflates how good the model is with how good the retry scaffolding is.

7. **`TS7` — The `description` coalesce bug is fixed in dbt before the eval freezes.** See *Bugs
   found* below. Sequencing matters: freezing expected answers against a column known to be lossy
   would bake the defect into the benchmark.

8. **`TS8` — `event_participant.role` is decoded in dbt, not stated in the agent's glossary.** All
   three relationships verify exactly (see *Bugs found*), so the decode is a `CASE` with three
   verified branches and an honest `NULL` for everything else. Putting them in the glossary instead
   was the initial decision and was reversed: `TS3` establishes that schema facts belong in the
   warehouse, where dbt can test them and the manifest carries them to the agent for free, while the
   glossary stays reserved for conversational convention. This also closes the "decode deferred"
   debt recorded in `silver.yml`. `FOUL` slot 2 stays `NULL` — its semantics are genuinely unknown,
   and a NULL the agent can refuse on is better than a guess it can't distinguish from a fact.

9. **`TS9` — Chart rendering is decided by the result set's columns, not by the model.** If
   `shooter_x` and `shooter_y` come back, the rows go to the existing `court.plot_shots(df, ax)`;
   otherwise a table or a scalar. `court.py` is already pure matplotlib with no Streamlit and no data
   access, so this needs **zero changes to it**. *Rejected: asking the model to choose a
   visualisation* — it adds a whole class of failure (model picks wrong viz) that the deterministic
   rule eliminates, and the rule is independently testable. Consequence: the row cap must accommodate
   a shot map (~100–2,000 rows, hence 5,000, not 100), and `TS2`'s expected answer cannot always be a
   scalar — chart-shaped questions store a digest (row count plus a checksum of the sorted rows) so
   both question shapes grade through one automated path.

10. **`TS10` — The agent is a new "Ask" tab; the 683 dashboard is untouched.** The shot map is a
    graded, merged, working deliverable and stays exactly as-is, which also gives the live demo its
    arc: the curated view built for one question shape, then the same warehouse answering questions
    no screen was designed for. *Rejected: replacing the dashboard with the agent* — it stakes a
    working artifact on a component whose measured accuracy will not be 100%, and turns filters that
    are currently instant in-memory operations into API round trips. *Rejected: a separate app* —
    cleanest separation, but it costs the side-by-side demo moment and means launching two things in
    a seven-minute presentation.

11. **`TS11` — Answer first, SQL in a collapsed expander, refusals in plain English.** Non-technical
    by default, inspectable on demand. The blog audience is explicitly a DE one and the deep dive is
    *about* the SQL generation, so hiding the SQL hides the deliverable — but an always-expanded
    query makes the page read as a developer tool and undercuts the course's non-technical-consumer
    requirement. Refusals get first-class UI treatment: an agent that says *"conference isn't
    recorded for any team in this dataset"* is more trustworthy on stage than one that always
    answers, and the refusal path doubles as the T1 view.

12. **`TS12` — Two distinct failure modes are scored separately, because one is far worse.** Asking
    for assists when `event_participant` is out of scope yields **no column to grab**, so a
    well-built agent refuses — clean, visible, correct behaviour. Asking *"which conference shoots
    more threes"* finds a column literally named `conference`, writes flawless SQL, hits no
    guardrail, throws no error, and returns an empty or all-`NULL` result. Nothing anywhere signals
    the answer is meaningless. **Measured: `dim_team.conference` is NULL for 30 of 30 teams and
    `dim_game.arena` for 43 of 43 games** — columns that exist but are empty. *No column → refuse*
    versus *empty column → silently wrong* is the sharpest distinction the reflection has, and it is
    a property of the schema, not the model.

13. **`TS13` — Gemini free tier, structured output, key from a gitignored `.env`.** Chosen over a
    paid API on two grounds: zero cost for a class project, and coherence — GCS, BigQuery, dbt, and
    now the agent all sit in Google's ecosystem, so "one cloud end to end" is a cleaner architecture
    story than adding a second vendor to the diagram. The free tier trains on submitted prompts,
    which for public NBA play-by-play and our own schema descriptions is a non-issue. Everything in
    `TS1`–`TS12` is provider-agnostic; the switch touches roughly twenty lines. **Verified against
    current docs rather than recalled** (and recall was wrong on all three points): the package is
    **`google-genai`** (`from google import genai`), not `google-generativeai`; the surface is
    `client.interactions.create(input=, response_format=)`, not `generate_content` with a
    `GenerateContentConfig`; and the model lineup is at 3.x. Structured output is supported —
    `response_format={"type": "text", "mime_type": "application/json", "schema": Model.model_json_schema()}`
    — so the agent returns a typed *SQL-or-refusal* object rather than prose to be parsed, which
    removes a failure class (regexing SQL out of markdown fences) and makes refusal a typed outcome
    instead of a string match. Free-tier rate limits are no longer published as a table (they are
    account-specific and shown in AI Studio), so the eval harness carries a delay and a 429 retry.
    Key is `GEMINI_API_KEY` from a gitignored `.env`: `.env` and `*.env` are already covered by
    `.gitignore` (with `!.env.example` allowed) while `.streamlit/secrets.toml` is **not**, and the
    eval harness runs headless outside Streamlit so it needs an environment variable regardless.

---

## Bugs found while designing the agent

Both are the same species as the jump-ball primary key found when scaling to 43 games: **an
assumption written as a comment, true on the small sample, never tested.**

> **Both fixed 2026-08-06** on branch `gap3-dbt-fixes` (`TS7`, `TS8`), before the eval set freezes.
> `dbt build` → **PASS=40, ERROR=0, WARN=0** (8 models + 32 tests, up from 29). Verification:
> `event` held at 19,791 rows with zero null descriptions, and the fingerprint of **every column
> except `description`** was byte-identical before and after
> (`BIT_XOR(FARM_FINGERPRINT(TO_JSON_STRING(struct except description)))` = `-2442200814063996906`
> both times), so nothing but the intended column moved. Exactly **1,051** rows now carry a joined
> description — the predicted count. Blocks visible in the text went **192 → 392** and steals
> **345 → 659** (all of them). `role` decoded to PRIMARY 18,037 / ASSIST 1,888 / BLOCK 392 /
> STEAL 659 / NULL 3,776, summing to 24,752 — the unchanged row count, and the three decoded counts
> matching the verification table below exactly. Gold's schema is unchanged (same 23 columns, same
> order), so the app needed no edit. The 3PT ground-truth check moved 0.8220 → 0.8222: two blocked
> three-pointers whose *shooter's* description was the half being discarded are now visible to it.

1. **`dbt/models/silver/event.sql:66-67` silently drops 5.3% of description content.** The comment
   reads *"Exactly one of the three descriptions is populated (0 all-null rows in our data)"* — two
   claims, only one verified. "Never all null" is true; "exactly one" is not. **1,051 of 19,791
   events populate both `HOMEDESCRIPTION` and `VISITORDESCRIPTION`**, and `coalesce` discards the
   second on every one. The bug hides itself on cross-team events specifically: an assist is credited
   to a teammate, so the shot and the assist land in the *same* team's description string, while a
   block or steal is credited to the opponent and lands in the field that gets thrown away. Blast
   radius is only the `description` string — event counts, `event_type`, players, teams, and shot
   geometry are unaffected, so the benchmark and the shot map are untouched, and the app selects
   `description` but never renders it. Fix: concatenate the populated fields, keep the column name so
   gold stays schema-compatible, and add a test asserting no event loses a populated description.

2. **`event_participant` slot semantics are exact, and were briefly dismissed on bad evidence.**
   Verified against the **raw** PBP, reading both description fields:

   | relationship | slot rows | agreement |
   |---|---|---|
   | `MADE_SHOT` slot 2 = assister | 1,888 | **1,888 / 1,888** |
   | `MISSED_SHOT` slot 3 = blocker | 392 | **392 / 392** |
   | `TURNOVER` slot 2 = stealer | 659 | **659 / 659** |

   An earlier pass measured the same relationships against gold's `description` and concluded that
   blocks and steals were "overcounted 2×", which nearly excluded the table from the allow-list. That
   was the instrument, not the data: `description` is the lossy column from bug 1, and it is lossy on
   *precisely* the cross-team events being counted. The lesson is the one the benchmark already
   taught in a different key — **validate the measuring instrument before trusting a null result.**
   `FOUL` slot 2 (1,780 rows) remains undecoded and stays `NULL`.

---

## Measured facts the decisions rest on

- **Gold is the full event spine, not shots.** 14 event types across 19,791 rows — REBOUND 4,496,
  MISSED_SHOT 3,982, MADE_SHOT 3,254, FREE_THROW 2,010, SUBSTITUTION 1,875, FOUL 1,849, TURNOVER
  1,207, TIMEOUT 542, and 6 more. Only the *location* is shot-only, so the question space is far
  wider than the dashboard suggests.
- **"How many shots did Porzingis take" has four defensible answers**: 101 field-goal attempts, 135
  including free throws, 95 located, 45 made. An eval question whose expected answer depends on an
  unstated convention grades the model on mind-reading rather than SQL — which is precisely what the
  glossary in `TS3` exists to remove.
- **Manifest description coverage is lopsided**: `events_with_location` carries 1,350 characters
  including the uneven-coverage warning added in PR #12, while the four dims range from 54 to 275
  characters with no column descriptions at all.
- **`dry_run` returns `statement_type` and `referenced_tables` from the resolved plan** — verified to
  catch a denied table nested two CTEs deep. Worth a line in the write-up: the same tool that
  *fabricated a null* in Gap 2 (blind to clustering, so it returned the unpruned upper bound) is the
  right instrument here. Different question, same tool, opposite verdict.

## Deferred

- Read-only service account (`TS4`) — revisit if the app is ever deployed beyond localhost.
- `player_location` in the allow-list (`TS1`) — would make the Gap 2 connection literal.
- `FOUL` participant-role decode (`TS8`) — needs description parsing; a semantic modelling project,
  not an afternoon.
- Incremental / MERGE materialisation — unchanged from the dbt migration; still documented, not built.
