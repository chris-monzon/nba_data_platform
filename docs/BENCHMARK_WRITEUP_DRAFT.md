# Gap 2 write-up — DRAFT SCAFFOLD

**Status: structure + raw material only.** Prose gets written in Christopher's voice later, when the
blog post is drafted. Nothing here is meant to survive as-is — the bullets are the *content to hit*
and the numbers to quote, not sentences.

**Two consumers, one source:**
- **Gap 2 deliverable** — methodology write-up. Detailed; §1–§9 below.
- **Gap 4 blog** — 1000–1600 words for the *whole project*, so the benchmark gets roughly
  **250–350 words + the chart**. Sections marked ⭐ are the ones that survive compression; everything
  else is cut or reduced to a clause.

Numbers below are all measured and live in `benchmark/results.csv`, `ingestion/parse_report.csv`, and
the RESULTS section of `LAKEHOUSE_PLAN.md`. Chart: `benchmark/benchmark_delta.png`.

---

## §1 ⭐ What was optimized, and why that subject

*Purpose: establish that the target was chosen by measurement, not convenience.*

- Optimization = **physical table arrangement** (partitioning + clustering). Not a query rewrite, not
  a format change.
- Original plan targeted the gold serving mart. **Killed it after measuring**: gold is event-grain —
  468 events/game, 148 bytes/row. One full season ≈ 85 MB; *all* 636 available tracking games ≈ 40 MB.
- BigQuery block pruning doesn't meaningfully engage below ~1 GB ⇒ a gold benchmark is a
  **guaranteed null at any scale this project can reach**.
- Volume lives only in the 25 Hz tracking layer: `player_location`, 737K rows/game, ~43 MB/game.
  43 games ⇒ **33.7 M rows / 2.29 GB**. Subject moved there.

**Line to land:** the first real finding was that the *originally planned benchmark could not have
produced a result*. Worth saying plainly — it's the difference between measuring and performing
measurement.

**Rejected alternative worth one sentence:** backfilling 15 seasons of play-by-play to inflate gold.
Rejected — incoherent dataset (15 seasons of PBP against 1 season of tracking) and real era schema
drift. Everything stayed in 2015-16.

---

## §2 ⭐ The counterfactual — what "before" means

*Purpose: pre-empt "you built a strawman to beat."*

- The "before" (variant A) is **the layout actually in production**: clustered by `game_id`,
  unpartitioned. That's what the shipped dashboard needs — one game at a time.
- The intended future workload is coach-style questions: *any player, any team, any opponent, across
  games.* Different filter shape ⇒ different optimal arrangement.
- **The benchmark is that mismatch.** Not "bad config vs good config" — "yesterday's correct config
  against tomorrow's access pattern."

---

## §3 The workload

*Purpose: justify three queries as discriminating rather than arbitrary.*

| | shape | why it's in the set |
|---|---|---|
| Q1 | player + one specific game | point lookup; the pattern the app uses today |
| Q2 | player, across all games | broad scan; the new pattern |
| Q3 | team, across all games | broad scan on a *different* key — this is what separates specialists from generalists |

- Subject: **Porzingis (id 204001), 9 of 43 games**; NYK (1610612752); game `0021500424` (2015-12-23).
- Chosen for **span, not effect** — a player in 2 games makes Q2 indistinguishable from Q1. This is
  precisely what the coverage-weighted sampling rule exists to produce. Say so.
- **Q1 filters on both `game_id` and `game_date`.** Defend this explicitly: a "this specific game"
  question genuinely carries both facts, and giving each arrangement the predicate it can use is what
  keeps it fair — the unpartitioned baseline prunes on its clustering, the partitioned variants on
  date. Withholding either would rig the outcome.

---

## §4 The seven variants

*Purpose: show that each claim is attributed to one changed thing.*

| | partition | cluster | isolates |
|---|---|---|---|
| A | none | game | the "before" |
| B | date | game | partitioning alone |
| C | date | player | player-first specialist |
| D | date | team | team-first specialist |
| E | date | player, team | 2nd column carrying **no new info** (team is determined by player) |
| F | date | team, player | 2nd column that **genuinely refines** |
| G | date | player, opponent | 2nd column with new info, but below block granularity? |

- All 7 carry **identical rows and identical columns** — 33,658,257 rows, 2.29 GB each. Only the
  arrangement differs. Stress this: if the columns differed, bytes-scanned wouldn't be comparable and
  the benchmark would be measuring schema instead.
- Three variants would cover a bare before/after. The extra four exist to convert **asserted** claims
  about cluster ordering into **measured** ones.
- Partition key = `game_date`. Cardinality check: date **33**, team **30**, player **372** — so date
  is low-cardinality (partition) and player is high (cluster). Date only *feels* high-cardinality.
  No doubleheaders in basketball ⇒ date is 1:1 with game for a given team.

---

## §5 ⭐ Pre-registration

*Purpose: this is what makes it a benchmark rather than an anecdote. Probably the single most
defensible methodological choice in the project — give it real estate.*

- Full prediction matrix was written down and **committed before any measurement** (git history proves
  the ordering — cite the commit).
- Headline prediction: **F wins on total** ("composite key beats the specialist because real workloads
  are mixed"), with E and G expected flat against C.
- Decision rule fixed in advance: minimize total bytes across the three queries, **assuming equal
  weighting** between player and team questions. State the assumption — measurement gives you the
  *cost* of a trade-off, never the *choice*; picking a side needs domain knowledge no benchmark
  supplies.
- Sampling rule also fixed in advance and not revised after seeing results.

---

## §6 ⭐ Metric choice

*Purpose: the reasoning here is more interesting than the numbers.*

- **Bytes scanned = headline.** Deterministic, it's what Google bills, and it's a property of the
  arrangement itself — reproducible on any hardware.
- **Latency = secondary.** Median of 10 runs with spread, because it reflects the arrangement *plus*
  whatever else the warehouse is doing.
- **Result cache OFF** on every timed run, or the latency number is fabricated. Bytes is immune either
  way.

---

## §7 ⭐ Results

*Purpose: the payload. Lead with the chart.*

| variant | Q1 | Q2 | Q3 | **total GB** |
|---|---|---|---|---|
| A none / game *(before)* | 0.0331 | 0.6526 | 0.4732 | **1.1589** |
| B date / game | 0.0331 | 0.6526 | 0.4732 | **1.1589** |
| C date / player | 0.0168 | **0.1780** | 0.5293 | 0.7241 |
| D date / team | 0.0166 | 0.4884 | **0.0896** | **0.5946** ← best |
| E date / player,team | 0.0143 | 0.1816 | 0.5257 | 0.7216 |
| F date / team,player | **0.0052** | 0.3619 | 0.2351 | 0.6022 |
| G date / player,opp | 0.0056 | 0.1883 | 0.5275 | 0.7214 |

- **1.95× fewer bytes** on the workload total; **5.3×** on Q3 alone (A→D); **6.4×** on Q1 (A→F).
- Read the chart's left panel as composition: **the winner isn't best at any single query** — D loses
  Q2 to C by a wide margin. It wins because it has **no catastrophic column**. C, E and G each collapse
  on Q3. That's the actual lesson about mixed workloads, and it's visible rather than asserted.

---

## §8 ⭐ Where the predictions were wrong

*Purpose: this is the strongest section in the whole write-up. Two hits, two misses — and the misses
taught more. Don't bury it.*

**Hit — the leading cluster column does nearly all the work.** E (0.7216) and G (0.7214) land within
**0.4%** of C (0.7241). The second column barely mattered whether it was redundant (E) or genuinely new
(G). Clean confirmation.

**Miss — D beat F, not the reverse** (0.5946 vs 0.6022). Margin is **1.3%**, so the honest reading is
*a tie with the specialist nosing ahead*, not the clean "composite beats specialist" story predicted.
Why D survives the player question it should have lost: **player → team is a functional dependency**,
so clustering by team partially clusters by player *for free*. E's redundancy (predicted) and D's free
partial ordering (unpredicted) turn out to be the same fact viewed from opposite ends. Worth saying
that out loud — it's the kind of thing you only notice when the prediction fails.

**Miss — A ≡ B, to four decimal places, on all three queries.** Date partitioning bought **literally
nothing**. Cause: `game_id` runs sequentially through the season, so it is **monotonic in game date**
(verified across all 43 games, zero violations). The shipped table's existing `game_id` clustering
*already encoded date order* and pruned as well as a date partition could.

> **The angle for this one:** an accidental correlation was doing the work of a deliberate design
> choice. The "before" was much stronger than it looked, and the benchmark had to win on cluster key
> rather than on partitioning. This was flagged as a risk *in advance* (disclosed limitation #4) and
> then happened exactly as feared — which is a better outcome than if it had never come up.

---

## §9 ⭐ Two traps that would each have produced a confident null

*Purpose: the most transferable content — a reader can hit both of these on their own warehouse. In
the blog this may be worth more than the result itself.*

**Trap 1 — `dry_run` cannot measure clustering.** The plan specified collecting bytes via dry run
because dry runs are free. The first run returned a **perfect null**: every variant identical on Q2/Q3,
which reads exactly like "clustering does nothing."

- It was the instrument, not the finding. A dry run is a *planning-time* estimate, and BigQuery can't
  know which clustered blocks it will skip until it executes — so it returns the **unpruned upper
  bound**.
- Same query, same predicate: dry run says **0.5385 GB** for both A and C. Actual scan: **0.4351 GB**
  vs **0.1187 GB** — **3.7× apart**.
- What makes the trap convincing: **partition** pruning *does* show up in a dry run. The estimate
  looks trustworthy right up until clustering is the thing being tested.
- Fix: headline bytes come from the completed job (`total_bytes_processed`); dry-run figure retained
  per cell as evidence of the gap (`gb_dry_run` column).

**Trap 2 — latency measured nothing.** Every cell: **0.55–0.78s median**, against bytes ratios up to
**5.3×**. BigQuery's ~1s fixed per-query overhead swamps the difference at 2 GB.

- The two metrics disagree because they measure different things: bytes is what the arrangement
  *causes* and what Google bills; latency at this scale is mostly the cost of asking.
- **A latency-only benchmark here would have reported "no improvement" with a straight face.**

---

## §10 The four disclosed limitations

*Purpose: graded on methodology clarity, not on the size of the number. State these before anyone asks.*

1. **Date density flatters the result.** Sample is **1.30 games/date** (43 games over 33 dates) vs
   **7.48** upstream (636 over 85 dates). A date partition here holds ~1 game where real density holds
   ~7, so partition pruning looks better than it should. Add a back-of-envelope projection, not a
   computation. *(Also note: upstream tracking only covers 2015-10-27 → 2016-01-23, the first ~3
   months — loading all 636 would remove this limitation rather than disclose it. Deferred: ~55 GB of
   bronze against 22 GB free local disk.)*
2. **Equal weighting assumed** between player-shaped and team-shaped questions. Change the weights and
   the winner can change — D and F are 1.3% apart.
3. **~1s fixed per-query overhead** damps the latency ratio. Explain *why* bytes and latency disagree
   rather than reporting only the flattering one.
4. **`game_id` correlates with date** — see §8. Predicted in advance, then confirmed.

---

## §11 What it means for the platform (short)

- Nothing was adopted. The variants live in a **scratch dataset**; silver, gold, the dbt models and the
  app were never touched, and the dataset drops without a trace.
- Adopting a winning arrangement is a separate, optional decision — and it's an **arrangement change,
  not a schema change**, so it stays cheap.
- Honest closing position: at 43 games the workload total falls ~2×, but the absolute numbers are small
  enough that **nobody would notice in the app**. The result is a statement about how the platform
  scales, not a fix for a problem users currently have. Say this rather than overselling.

---

## Notes for the blog compression pass

- Keep: §1 (one line — "the first benchmark I designed couldn't have produced a result"), §2, §7 chart,
  §8 third bullet (A ≡ B), §9 trap 1.
- Cut or reduce to a clause: §3 table, §4 table, §6, §10 items 2–3.
- The single most quotable finding is probably **§9 trap 1** — it's the one a reader can act on
  tomorrow. Consider opening the benchmark section with it rather than with the 1.95×.
