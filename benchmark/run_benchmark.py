"""Measure the 3 benchmark queries against all 7 arrangement variants.

Method (fixed in docs/LAKEHOUSE_PLAN.md BEFORE any number was seen):

  * **Bytes scanned is the headline.** It is deterministic, it is what BigQuery
    bills, and it is a property of the arrangement itself -- rerun it on any
    hardware and you get the same answer.

    METHOD CORRECTION (found by running it): the plan said collect bytes via
    `dry_run`, because dry runs are free. **That silently cannot measure clustering.**
    A dry run is a planning-time estimate, and BigQuery does not know which clustered
    blocks it can skip until it executes -- so it returns the *unpruned upper bound*.
    Measured on the same query: `a_nopart_game` and `c_date_player` both dry-run at
    0.5385 GB, while actually scanning 0.4351 GB and 0.1187 GB (3.7x apart). Benchmark
    clustering with `--dry_run` and you get a clean null result across every variant and
    conclude, wrongly, that clustering does nothing. Headline bytes therefore come from
    the COMPLETED job (`total_bytes_processed`). The dry-run figure is still recorded
    per cell, as evidence of the gap rather than as the measurement.
  * **Latency is secondary**, reported as median + spread over N runs, because it
    reflects the arrangement *plus* whatever else the warehouse is doing. It is
    also damped by BigQuery's ~1s fixed per-query overhead, so expect bytes to
    improve far more than latency and be ready to explain why they disagree.
  * **Result cache OFF** for every timed run. Leaving it on would measure the
    cache and report fabricated speedups; bytes is immune either way.

Q1 filters on BOTH game_id and game_date. A "this specific game" question really
does carry both facts (dim_game maps one to the other), and giving each arrangement
the predicate it can actually use is what makes the comparison fair: the unpartitioned
'before' prunes on its game_id clustering, the partitioned variants prune on date.
Withholding either would rig the result.

    python -m benchmark.run_benchmark [--runs 10] [--dataset nba_benchmark]
"""
from __future__ import annotations

import argparse
import statistics
import time

import pandas as pd
from google.cloud import bigquery

PROJECT = "nba-data-architecture"

# Subject picked for span, not for effect: Porzingis appears in 9 of the 43 games,
# which is what the coverage-weighted sampling rule exists to produce. A player in
# 2 games would make Q2 indistinguishable from Q1.
PLAYER_ID = 204001            # Kristaps Porzingis
TEAM_ID = 1610612752          # New York Knicks (his team)
GAME_ID = "0021500424"        # a game he played
GAME_DATE = "2015-12-23"      # ... and its date

AGG = "SELECT COUNT(*) AS n, AVG(player_x) AS mx, AVG(player_y) AS my"

QUERIES = {
    "Q1_player_one_game": f"""{AGG} FROM `{{t}}`
        WHERE player_id = {PLAYER_ID}
          AND game_id = '{GAME_ID}' AND game_date = DATE '{GAME_DATE}'""",
    "Q2_player_all_games": f"""{AGG} FROM `{{t}}`
        WHERE player_id = {PLAYER_ID}""",
    "Q3_team_all_games": f"""{AGG} FROM `{{t}}`
        WHERE team_id = {TEAM_ID}""",
}

VARIANT_ORDER = [
    "a_nopart_game", "b_date_game", "c_date_player", "d_date_team",
    "e_date_player_team", "f_date_team_player", "g_date_player_opponent",
]


def dry_run_bytes(client: bigquery.Client, sql: str) -> int:
    cfg = bigquery.QueryJobConfig(dry_run=True, use_query_cache=False)
    return client.query(sql, job_config=cfg).total_bytes_processed


def timed_runs(client: bigquery.Client, sql: str, runs: int) -> tuple[list[float], int]:
    """Return (latencies, actual bytes scanned). Bytes come from the executed job,
    which is the only place cluster pruning shows up."""
    lat, byts = [], []
    for _ in range(runs):
        cfg = bigquery.QueryJobConfig(use_query_cache=False)  # cache OFF -- non-negotiable
        t0 = time.perf_counter()
        job = client.query(sql, job_config=cfg)
        job.result()
        lat.append(time.perf_counter() - t0)
        byts.append(job.total_bytes_processed)
    return lat, statistics.median(byts)


def main() -> None:
    p = argparse.ArgumentParser(description="Run the Gap 2 arrangement benchmark.")
    p.add_argument("--dataset", default="nba_benchmark")
    p.add_argument("--runs", type=int, default=10, help="timed runs per cell (median reported)")
    p.add_argument("--out", default="benchmark/results.csv")
    args = p.parse_args()

    client = bigquery.Client(project=PROJECT)
    rows = []
    for qname, template in QUERIES.items():
        print(f"\n== {qname} ==")
        for v in VARIANT_ORDER:
            sql = template.format(t=f"{PROJECT}.{args.dataset}.{v}")
            dry_gb = dry_run_bytes(client, sql) / 1e9
            lat, actual = timed_runs(client, sql, args.runs)
            gb = actual / 1e9
            rows.append({
                "query": qname, "variant": v,
                "gb_scanned": round(gb, 4),          # headline: actual, sees clustering
                "gb_dry_run": round(dry_gb, 4),      # the upper bound that does not
                "median_s": round(statistics.median(lat), 3),
                "min_s": round(min(lat), 3),
                "max_s": round(max(lat), 3),
                "runs": args.runs,
            })
            print(f"  {v:24s} {gb:7.3f} GB (dry {dry_gb:6.3f})  "
                  f"median {statistics.median(lat):5.2f}s [{min(lat):.2f}-{max(lat):.2f}]")

    df = pd.DataFrame(rows)
    df.to_csv(args.out, index=False)
    print(f"\nwrote {args.out}")

    print("\n== GB scanned (headline) ==")
    piv = df.pivot(index="variant", columns="query", values="gb_scanned").reindex(VARIANT_ORDER)
    piv["TOTAL"] = piv.sum(axis=1)
    print(piv.to_string())
    print(f"\nlowest total bytes: {piv['TOTAL'].idxmin()} ({piv['TOTAL'].min():.3f} GB)")


if __name__ == "__main__":
    main()
