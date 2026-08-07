"""Run every ingestion stage over the whole manifest, resiliently, and report QC.

At 2 games a stage crash was obvious and a bad game could be dropped by hand. At
43 that does not scale, so this runner is built on two rules:

  1. **Failures are per-stage, not per-game.** A game whose shot locations fail
     still keeps its tracking rows -- `parse_tracking` is PBP-independent, so
     `player_location` (the benchmark subject) is unaffected by the clock
     misalignment that degrades shot locating. Losing the whole game to a
     downstream failure would throw away good data.
  2. **Nothing is dropped silently.** Every failure and every QC number lands in
     `parse_report.csv`. Deciding to exclude a game is a later, explicit call made
     against that report -- not something the loader does on its own.

Stage order: `pbp` runs first and batched (the season CSV is ~100 MB and loading it
dominates, so it is read once, not 43 times). The three per-game JSON stages then
run in a process pool -- they are independent per game, which is what makes the
optional expansion to all 636 archives cheap (~3 hrs serial -> ~20 min on 12 cores).

    python -m ingestion.run_all [--games ID ...] [--workers N] [--force]
"""
from __future__ import annotations

import argparse
import io
import os
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from ingestion import fetch_pbp, parse_dims, parse_shot_locations, parse_tracking
from ingestion.common import Game, load_manifest, read_bytes, silver_path

REPORT_PATH = Path(__file__).resolve().parent / "parse_report.csv"

# Stages that run per game, in order. `shots` depends on `pbp` (run earlier, batched).
PER_GAME_STAGES = (
    ("tracking", parse_tracking.parse_game),
    ("dims", parse_dims.parse_game),
    ("shots", parse_shot_locations.parse_game),
)


LOCATED_PCT_FLOOR = 80.0   # below this, the tracking/PBP clocks disagree enough to distrust gold


@dataclass
class Result:
    game_id: str
    game_date: str
    errors: dict[str, str] = field(default_factory=dict)   # stage -> message
    metrics: dict[str, float] = field(default_factory=dict)
    flags: list[str] = field(default_factory=list)         # ran fine, output is suspect

    @property
    def ok(self) -> bool:
        return not self.errors

    def score(self) -> None:
        """Judge the OUTPUT, not just whether the code raised.

        A stage can succeed and still write nothing -- 0021500659's archive is a
        1 MB shell with 466 events and zero moments, so every stage 'passed' while
        producing an empty table. Silent-empty is the failure mode most likely to
        reach the warehouse unnoticed, so it gets its own flag.
        """
        if self.metrics.get("player_location_rows", 0) == 0:
            self.flags.append("EMPTY: no tracking rows — source archive has no moments")
        pct = self.metrics.get("located_pct")
        if pct is not None and pct < LOCATED_PCT_FLOOR:
            self.flags.append(f"LOW_LOCATED: {pct}% of shots located")


def _qc(game: Game, output_root: str) -> dict[str, float]:
    """Read back what was written and score it. Cheap, and keeps the parse
    scripts free of reporting concerns.

    `located_pct` is the metric that matters: it is the share of shots whose
    position was recovered from the ball trajectory. A low value means the
    tracking and PBP clocks disagree for that game -- the failure that got
    0021500622 dropped by hand last term.
    """
    m: dict[str, float] = {}
    try:
        raw = read_bytes(silver_path(output_root, "player_location", game,
                                     parse_tracking.PLAYER_LOCATION_FILE))
        m["player_location_rows"] = len(pd.read_parquet(io.BytesIO(raw)))
    except Exception:
        pass
    try:
        raw = read_bytes(silver_path(output_root, "shot_location", game,
                                     parse_shot_locations.SHOT_LOCATION_FILE))
        df = pd.read_parquet(io.BytesIO(raw))
        located = int(df["shooter_x"].notna().sum())
        m["shots"] = len(df)
        m["shots_located"] = located
        m["located_pct"] = round(100 * located / len(df), 1) if len(df) else 0.0
    except Exception:
        pass
    return m


def process_game(args: tuple[Game, str, bool]) -> Result:
    """Run the per-game stages, isolating each one's failure."""
    game, output_root, force = args
    r = Result(game.game_id, game.game_date)
    for name, fn in PER_GAME_STAGES:
        try:
            fn(game, output_root, force)
        except Exception as e:  # noqa: BLE001 -- any stage failure is data to report
            r.errors[name] = f"{type(e).__name__}: {e}"
            print(f"  FAIL {game.game_id} [{name}]: {type(e).__name__}: {e}")
    r.metrics = _qc(game, output_root)
    r.score()
    for f in r.flags:
        print(f"  FLAG {game.game_id}: {f}")
    return r


def write_report(results: list[Result], pbp_errors: dict[str, str]) -> None:
    rows = []
    for r in sorted(results, key=lambda r: r.game_date):
        errs = dict(r.errors)
        if r.game_id in pbp_errors:
            errs["pbp"] = pbp_errors[r.game_id]
        rows.append({
            "game_id": r.game_id,
            "game_date": r.game_date,
            "failed_stages": ";".join(sorted(errs)) or "",
            "error": " | ".join(f"{k}: {v}" for k, v in sorted(errs.items())),
            "flags": " | ".join(r.flags),
            **r.metrics,
        })
    pd.DataFrame(rows).to_csv(REPORT_PATH, index=False)
    print(f"\nreport -> {REPORT_PATH}")


def main() -> None:
    p = argparse.ArgumentParser(description="Run all ingestion stages over the manifest.")
    p.add_argument("--games", nargs="*", help="game_id(s) (default: all in manifest)")
    p.add_argument("--output-root", default="./data", help="local dir or gs:// root")
    p.add_argument("--cache-dir", default="./data/_cache", help="local season-CSV cache")
    p.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 2),
                   help="parallel games (default: cores - 2)")
    p.add_argument("--force", action="store_true", help="recompute even if outputs exist")
    args = p.parse_args()

    games = load_manifest(args.games)
    print(f"run_all: {len(games)} game(s), {args.workers} worker(s)\n== pbp (batched) ==")
    pbp_errors = fetch_pbp.run_many(games, args.output_root, Path(args.cache_dir), args.force)

    print(f"\n== per-game stages ==")
    payload = [(g, args.output_root, args.force) for g in games]
    if args.workers > 1:
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            results = list(pool.map(process_game, payload))
    else:
        results = [process_game(x) for x in payload]

    write_report(results, pbp_errors)

    failed = {r.game_id for r in results if not r.ok} | set(pbp_errors)
    flagged = [r for r in results if r.flags]
    print(f"\n{len(results) - len(failed)}/{len(results)} game(s) ran every stage, "
          f"{len(failed)} with a failed stage, {len(flagged)} flagged on output quality")
    for r in sorted(flagged, key=lambda r: r.metrics.get("located_pct", -1)):
        print(f"  {r.game_id} ({r.game_date}): {'; '.join(r.flags)}")
    print("Nothing was dropped; exclusions are a separate, explicit decision.")


if __name__ == "__main__":
    main()
