# Gap 3 write-up — DRAFT SCAFFOLD

**Status: structure + raw material only.** Prose gets written in Christopher's voice later. The
bullets are the *content to hit* and the numbers to quote, not sentences.

**Two consumers, one source:**
- **Gap 3 deliverable** — the deep-dive write-up (11 blog points). Detailed; §1–§9.
- **Gap 4 blog** — 1000–1600 words for the *whole project*, so the deep dive gets roughly
  **300–400 words + one visual**. Sections marked ⭐ survive compression; the rest reduce to a
  clause or get cut.

Every number below is measured and lives in `agent/eval_results.json`, `agent/eval_expected.json`,
`docs/GAP3_DESIGN_DECISIONS.md`, or git history on branch `gap3-dbt-fixes`.

---

## §1 ⭐ What was built

*Purpose: state the thing in two sentences before any methodology.*

- Natural-language question → validated BigQuery SQL → answer, over the curated gold layer.
  Surfaced as a second tab in the existing Streamlit app.
- Model: **Gemini 3.5 Flash Lite**. Agent's only job is to emit SQL or decline — it never picks a
  visualization, never executes anything, never sees a table outside the allow-list.
- Structured output (`{sql, refusal}`) so a refusal is a **typed value**, not prose to pattern-match,
  and there is no SQL to scrape out of markdown.

**Model choice was forced by quota, and that is worth saying out loud.** Free tier: Flash models
**20 requests/day** — less than one 19-question eval run. Flash Lite **500/day, 15/min**. Pro: **no
free access**. So the deep dive runs on the *smallest model Google offers*.

**Line to land:** that constraint turned into the more interesting experiment — if a well-documented
six-table schema lets a lightweight model answer coach-level questions, that argues for the schema
work more strongly than a large model succeeding would have.

---

## §2 ⭐ How schema design ENABLED the agent

*Purpose: this is half the graded question. The answer is mechanical, not rhetorical.*

- The agent is **never handed a hand-written schema description**. `agent/build_context.py` renders
  its entire prompt from dbt's own `manifest.json` (descriptions) + `catalog.json` (columns + types).
- Result: **12,570 chars / ~3,150 tokens**, committed as `agent/schema_context.md`, with a pytest
  that regenerates and diffs so it cannot silently rot.
- **The same text that dbt tests against is the text the model reads.** Change a description in
  `silver.yml`, the test fails until you regenerate.

**The strongest single piece of evidence** — ask *"which conference shoots more threes?"* and the
agent refuses, quoting the schema back:

> "The conference dimension in nba_silver.dim_team is EMPTY (NULL for all 30 teams) because
> conference information is not present in the source."

That sentence exists because we wrote it into a dbt column description that morning. Nobody wrote a
prompt rule about conferences.

- Second piece: *"how many shots did Klay Thompson take?"* → **122**, correctly excluding the 29 free
  throws. Four readings were defensible (122 FGA / 151 with FTs / 103 located / 52 made); it applied
  the glossary convention.

**Rejected alternatives worth one clause each:** a hand-written schema prompt (a second source of
truth that rots silently); raw `INFORMATION_SCHEMA` DDL (strips every description, including the
coverage warning that matters most).

---

## §3 ⭐ How schema design CONSTRAINED the agent

*Purpose: the other half of the graded question, and the more interesting half.*

Three distinct kinds of constraint, and they fail **differently**:

| kind | example | what the agent can do |
|---|---|---|
| **No column at all** | contestedness (needs `player_location`, not allow-listed) | refuse cleanly — visible, correct |
| **Column exists but is EMPTY** | `conference` NULL 30/30, `arena` NULL 43/43 | **silently wrong** unless documented |
| **Column exists but is UNDECODED** | `event_action_type` — 52 shot codes, ~18 turnover codes | invisible; can't be asked at all |

**Line to land:** *no column → refuse* versus *empty column → confidently wrong* is the sharpest
distinction in the project. An empty column returns 30 plausible NULL rows and throws no error.
The only thing standing between that and a wrong answer is a sentence in a `.yml` file.

- Third kind bit a real question: *"how many turnovers did the Warriors force?"* In coaching usage
  "forced" means the ones that **don't** show up as steals — charges, 5-second violations, stepping
  out of bounds. Those **are** in the data (offensive foul 150, out-of-bounds variants 193,
  shot-clock/5-second/3-second 53) but only as undecoded integers the agent is told not to use.
  The concept exists; we didn't expose it.

---

## §4 ⭐ Guardrails — the plan, not the text

*Purpose: graded explicitly. One idea does the work.*

Three layers, all code, no infrastructure:
1. **Plan gate** — free dry run; reject unless `statement_type == SELECT` and every entry in
   `referenced_tables` is allow-listed.
2. **Byte cap** — 100 MB, checked before and enforced by BigQuery during.
3. **Row cap** — 5,000, client-side.

**The whole point: the gate reads BigQuery's *resolved query plan*, not the SQL text.** Text matching
— regex or a real parser — loses to comments, aliasing and nesting. `referenced_tables` is by
definition what BigQuery is about to read.

17 adversarial tests, all against real BigQuery (mocking would only test the mock). Caught:

- six mutating statement types (`DROP`/`DELETE`/`UPDATE`/`INSERT`/`CREATE`/`TRUNCATE`)
- a `DROP` disguised behind a leading `-- SELECT 1` comment
- a denied table **two CTEs deep** ⭐ (the case text-matching loses)
- a denied table in a scalar subquery, and one joined to an allowed table
- the `nba_benchmark` scratch dataset
- a hallucinated table → `INVALID_SQL`, not `TABLE_NOT_ALLOWED` (BigQuery can't resolve it, so
  there's nothing to deny — different user message, different failure category)
- an **8.2M-row cartesian join**, truncated at 5,000

**Worth one sentence:** the cartesian join scans almost no bytes. Bytes and rows are separate risks
and need separate limits — the row cap exists to stop a bad join freezing the UI mid-demo, not to
save money.

**Nice symmetry for the blog:** `dry_run` was the *methodological trap* in Gap 2 (blind to
clustering, so it faked a null) and is the *right instrument* here. Same tool, opposite verdicts,
because "how many bytes" and "what does this touch" are different questions.

---

## §5 ⭐ Eval methodology — frozen before the agent existed

*Purpose: this is what makes the number mean anything.*

- **19 questions: 15 answerable · 3 must-refuse · 1 partial.** Six strata (player+game, player
  across games, team across games, non-shot events, traps, refusals) + the partial.
- Reference SQL hand-written and **expected answers frozen into `agent/eval_expected.json` before
  any agent code existed**. Two files on purpose: `eval_set.yaml` is authored, the JSON is generated,
  so editing an answer to match agent output shows up as a diff on a file whose header forbids it.
- Question shapes borrowed from the **Gap 2 benchmark's Q1/Q2/Q3** access patterns, so the two gaps
  share a spine.
- Grading compares **values, not result shape** — a ranking question answered with a top-10 contains
  the right answer.

**Freezing paid for itself immediately**: two questions asked for a per-game rate with no floor on
games, so they found the *smallest sample* rather than the best team. `q08` returned PHX at **20.0
turnovers/game off two games** (league average ~14.5); `q11` returned Gasol at 3.33 blocks off three.
With a 5-game floor: **MIL 15.13** and **Porzingis 2.38**, both real. Written after the agent existed,
those would have looked like agent failures.

**External validation that the warehouse is right:** `q02`'s frozen answer is **LeBron James, 25
points** — his actual Christmas Day 2015 line. GSW 112.5 ppg (real 114.9), Thompson 22/53 on threes
(real season 42.5%), GSW 15.0 turnovers/game (real 15.2).

---

## §6 ⭐ Results

| | single-shot | with one retry |
|---|---|---|
| **answerable correct** | **9/15** | **11/15** |
| executes (T1) | 12/15 | **14/15** |
| **refusals** | **3/3** | — |
| partial (q19) | refused cleanly → scored *partial* | — |

**The retry asymmetry is the designed finding.** Retry fixed *mechanical* failures — the model
aliased a CTE as `to` (a reserved word) and emitted `event_ type` with a stray space — and recovered
two into correct answers. It fixed **zero** semantic errors, because a query that runs and returns
the wrong thing produces no error to react to.

**⭐ 3/3 refusals is the headline for the schema work.** Every unanswerable question was declined
with a reason drawn from the documentation.

**The partial (`q19`, contested vs uncontested corner threes):** the agent refused cleanly rather
than inventing a contestedness proxy. Under our three-outcome rule that scores *partial* — correct
behaviour, but it left the answerable half (corner-three efficiency, which **is** derivable) on the
table. Report as a worked example, not a rate; n=1.

---

## §7 ⭐ Reflection — the four failures, and they're four *different* things

*Purpose: graded at 11 points. Specificity beats humility.*

| # | failure | class |
|---|---|---|
| `q02` | scoped "the Warriors' game" to Warriors players → Draymond Green 22 instead of LeBron 25 | **ambiguous question — kept on purpose** |
| `q09` | returned one aggregate total where the question asked for a trend over time | missed the temporal dimension |
| `q12` | joined `event_participant` with `ep.team_id != t.team_id`, counting steals **by opponents against** GSW (67) rather than steals GSW recorded (58) | inverted a join predicate |
| `q14` | couldn't recover from its own syntax error even with the error fed back | failed self-correction |

**`q02` is the most interesting and it is not a bug.** *"In the Warriors' Christmas Day game against
Cleveland, who scored the most points?"* — the agent read "the Warriors' game" as scoping to Warriors
players and returned Draymond Green with 22, who genuinely is the top Warriors scorer. Its SQL is
correct *for its reading*. Kept ambiguous deliberately: how an agent handles an under-specified
question is a finding, and sanitizing it to raise the score is the corruption this eval exists to
avoid.

**Line to land:** the failures aren't one weakness. They're an ambiguity the schema can't resolve, a
missed temporal dimension, a wrong join predicate, and a failure to self-correct — four different
problems needing four different fixes.

---

## §8 ⭐ What designing the agent found in the warehouse

*Purpose: the strongest thread in the whole blog, and it spans all three gaps.*

Every new consumer surfaced a latent defect, and **each was an assumption written as a comment,
true on the small sample, never tested**:

| pressure | defect |
|---|---|
| scaling 2 → 43 games (Gap 2) | `event_participant` PK was wrong — a jump-ball winner fills two slots |
| **building the agent (Gap 3)** | `description` silently dropped 5.3% of its content |
| **building the agent (Gap 3)** | `role` sat NULL when three of its relationships verify exactly |
| **building the agent (Gap 3)** | points were **uncomputable** from typed columns |

1. **The lossy column.** `event.sql` read `coalesce(HOME, VISITOR, NEUTRAL)` under the comment
   *"exactly one of the three is populated"* — two claims, one verified. **1,051 of 19,791 events
   (5.3%)** populate both. It hid on cross-team plays specifically: an assist is credited to a
   teammate so it shares the shooter's string, while a **block or steal is credited to the opponent**
   and lands in the discarded half. Only **192 of 392 blocks** and **345 of 659 steals** were visible.

2. **⭐ The measurement error worth a paragraph.** An earlier pass measured slot semantics against
   that same `description` column and concluded blocks/steals were "2× overcounted" — nearly
   excluding `event_participant` from the allow-list. It was the *instrument*, not the data: measured
   against raw PBP, all three verify exactly — **assists 1888/1888, blocks 392/392, steals 659/659**.
   Same lesson Gap 2 taught in a different key: **validate the instrument before trusting a null.**

3. **Points didn't exist.** `shot_made_flag` was NULL for all 2,010 free throws "by design", and
   `is_three` is geometric — NULL for 943 unlocated shots and **at odds with the official PBP call on
   ~18%** (723 text-3/geometry-2, 396 the reverse). So an agent counting threes with the obviously
   named column is quietly wrong about one in five. Added `points`, `is_three_pbp`, `shot_type`
   (49 descriptors). Validated: **204.0 points/game vs the real 2015-16 average of 205.4**; free
   throws **74.4% vs 75.7%**.

**Line to land:** `schema/CHANGES.md` §4 had already named `points`/`shot_type` as belonging on the
event fact. It just never got built until a consumer needed it.

---

## §9 Honest limitations

*Purpose: the methodology-clarity points. Say these before a reader finds them.*

1. **The first eval run scored 1/15, and three of those failures were mine.** The questions said
   "Thompson" (three Thompsons play in the sample, so `q13` returned 173 instead of 122); the scorer
   demanded exact result-set equality — *the exact thing the design doc rejected, then implemented* —
   failing `q10` for returning the right answer as a ranked list; and several reference queries
   returned context columns the questions never asked for. **The number only became meaningful on the
   fourth run.** No frozen answer was edited to match agent output, but the sequence should be stated.
2. **`q12` was rewritten after seeing results** — its original phrasing had three defensible readings.
   Disclosed rather than quietly fixed.
3. **n = 19, one run, one model.** No repeated sampling, so no variance estimate. A second run could
   differ; the transcript makes re-running free, but the reported figure is a single draw.
4. **T3 (coverage-awareness) is not automated.** Where not already implied by T2 it asks whether the
   agent *disclosed* something, which is a judgement — and inventing a mechanical proxy after seeing
   the output is how an eval starts flattering itself.
5. **43 games, ~3 months of one season.** All rate questions need a games floor to be meaningful.
6. **Single-turn.** No conversational context — `q03` originally said "that game" and had to be made
   self-contained.

---

## §10 Visuals to capture

- **Ask tab answering a question with a shot map** — best single image; shows NL → SQL → chart.
- **Ask tab refusing**, with the conference explanation visible. *Most persuasive image in the
  project* — an agent saying "I can't" is the whole argument.
- The **"View generated SQL"** expander open, showing the query and MB scanned.
- Optional: the two tabs side by side — curated dashboard vs open-ended, same gold table.

---

## Blog compression (~300–400 words)

Keep: §1 what it is + the quota-forced small model · §2 the conference refusal quote · §3 the
empty-vs-missing-column distinction · §4 one line on plan-not-text + the nested-CTE catch · §5
frozen-before-built + the PHX 20.0 example · §6 the results table + retry asymmetry · §7 `q02` ·
§8 the instrument lesson · §9 item 1.

Cut to a clause: guardrail test inventory, strata detail, tier mechanics, `shot_type` extraction.
