"""Build the 7 physical-arrangement variants for the Gap 2 benchmark.

Each variant holds the SAME rows and the SAME columns -- only the partitioning and
clustering differ. That is the whole design: if the columns differed, the
bytes-scanned numbers would not be comparable and the benchmark would measure
schema rather than arrangement.

BLAST RADIUS: additive only. Everything lands in a scratch dataset built by reading
`nba_silver.player_location`; silver, gold, the dbt models and the app are untouched,
and dropping the dataset leaves no trace.

`game_date` and `opponent_team_id` come from a join to `dim_game` done ONCE here, at
materialization -- so they cost nothing at query time and no silver table changes.

    python -m benchmark.build_variants [--dataset nba_benchmark] [--dry-run]
"""
from __future__ import annotations

import argparse

from google.cloud import bigquery

PROJECT = "nba-data-architecture"
LOCATION = "us-central1"
SOURCE = f"{PROJECT}.nba_silver.player_location"
DIM_GAME = f"{PROJECT}.nba_silver.dim_game"

# The payload every variant carries, identical across all 7.
SELECT_SQL = f"""
SELECT
    pl.game_id,
    pl.moment_id,
    pl.team_id,
    pl.player_id,
    pl.player_x,
    pl.player_y,
    g.game_date,
    IF(g.home_team_id = pl.team_id, g.away_team_id, g.home_team_id) AS opponent_team_id
FROM `{SOURCE}` pl
JOIN `{DIM_GAME}` g USING (game_id)
"""

# name -> (partition column or None, cluster columns, what it isolates)
VARIANTS: dict[str, tuple[str | None, list[str], str]] = {
    "a_nopart_game":          (None,        ["game_id"],                    "the 'before' -- shipped today"),
    "b_date_game":            ("game_date", ["game_id"],                    "isolates partitioning alone"),
    "c_date_player":          ("game_date", ["player_id"],                  "player-first, single"),
    "d_date_team":            ("game_date", ["team_id"],                    "team-first, single"),
    "e_date_player_team":     ("game_date", ["player_id", "team_id"],       "2nd col: no new info"),
    "f_date_team_player":     ("game_date", ["team_id", "player_id"],       "2nd col: genuinely refines"),
    "g_date_player_opponent": ("game_date", ["player_id", "opponent_team_id"], "2nd col: new info"),
}


def ddl(dataset: str, name: str, partition: str | None, cluster: list[str]) -> str:
    clauses = []
    if partition:
        clauses.append(f"PARTITION BY {partition}")
    clauses.append(f"CLUSTER BY {', '.join(cluster)}")
    return (f"CREATE OR REPLACE TABLE `{PROJECT}.{dataset}.{name}`\n"
            + "\n".join(clauses) + f"\nAS{SELECT_SQL}")


def main() -> None:
    p = argparse.ArgumentParser(description="Build the benchmark arrangement variants.")
    p.add_argument("--dataset", default="nba_benchmark", help="scratch dataset (created if absent)")
    p.add_argument("--dry-run", action="store_true", help="print the DDL, build nothing")
    args = p.parse_args()

    if args.dry_run:
        for name, (part, cluster, _) in VARIANTS.items():
            print(ddl(args.dataset, name, part, cluster), "\n")
        return

    client = bigquery.Client(project=PROJECT)
    ds = bigquery.Dataset(f"{PROJECT}.{args.dataset}")
    ds.location = LOCATION
    ds.description = "Scratch: Gap 2 arrangement benchmark. Safe to drop."
    client.create_dataset(ds, exists_ok=True)
    print(f"dataset ready: {PROJECT}.{args.dataset} ({LOCATION})\n")

    for name, (part, cluster, role) in VARIANTS.items():
        job = client.query(ddl(args.dataset, name, part, cluster))
        job.result()
        t = client.get_table(f"{PROJECT}.{args.dataset}.{name}")
        print(f"  {name:24s} part={str(part):10s} cluster={','.join(cluster):28s} "
              f"{t.num_rows:,} rows  {t.num_bytes / 1e9:.2f} GB   ({role})")


if __name__ == "__main__":
    main()
