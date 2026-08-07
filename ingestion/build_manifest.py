"""Select a sample of tracking games and generate the ingestion manifest.

`games.csv` was hand-typed for the original 2-game run. The benchmark needs ~50
games, so this builds it mechanically:

  1. List the `.7z` tracking archives published upstream (636 for 2015-16).
     Filenames carry date + teams (`01.01.2016.CHA.at.TOR.7z`) but NOT game_id.
  2. Apply the pre-registered coverage-based sampling rule (docs/LAKEHOUSE_PLAN.md
     Gap 2) -- fixed before any measurement, so the sample can't flatter the result.
  3. Read `gameid` / `gamedate` out of each selected archive's JSON header. The
     tracking file is authoritative about its own identity, so no fuzzy join
     against PBP on date + teams is needed (that join is ambiguous whenever a
     matchup recurs and only some meetings were published).
  4. Write games.csv, landing the extracted JSON in bronze while we have it --
     `download_tracking.py` then skips these games as already present.

Selection is deterministic: no RNG, no seed. Re-running picks the same games.

    python -m ingestion.build_manifest [--dry-run] [--output-root PATH]
"""
from __future__ import annotations

import argparse
import csv
import json
import tempfile
from dataclasses import dataclass
from pathlib import Path

import requests

from ingestion.common import (
    MANIFEST_PATH, Game, bronze_path, exists, load_manifest, write_bytes,
)
from ingestion.download_tracking import _download, _extract_json_bytes

ARCHIVE_LIST_URL = "https://api.github.com/repos/sealneaward/nba-movement-data/contents/data"
TRACKING_URL = "https://github.com/sealneaward/nba-movement-data/raw/master/data/{filename}"

# --- Sampling rule (LOCKED 2026-08-06, see docs/LAKEHOUSE_PLAN.md). Do not tune to results. ---
TOP_TEAMS = 5            # teams with the most published archives...
FORCED_TEAMS = ("GSW", "CLE")   # ...with these forced in (2016 Finals -> recognizable demo)
GAMES_PER_TOP_TEAM = 8   # so a player's team spans ~8 of the sample, not ~2
SCATTER_GAMES = 10       # spread over the remaining teams to keep league coverage


@dataclass(frozen=True)
class Archive:
    """One published tracking archive, as described by its filename alone."""
    filename: str
    game_date: str        # ISO, e.g. "2016-01-01"
    away: str
    home: str

    @property
    def season(self) -> str:
        """NBA seasons span the new year: Oct-Dec belong to the season that starts then."""
        y = int(self.game_date[:4])
        start = y if int(self.game_date[5:7]) >= 10 else y - 1
        return f"{start}-{str(start + 1)[2:]}"

    @property
    def teams(self) -> tuple[str, str]:
        return (self.away, self.home)


def list_archives() -> list[Archive]:
    """Every `.7z` upstream, parsed from `MM.DD.YYYY.AWAY.at.HOME.7z`."""
    r = requests.get(ARCHIVE_LIST_URL, timeout=60)
    r.raise_for_status()
    out = []
    for entry in r.json():
        name = entry["name"]
        if not name.endswith(".7z"):
            continue
        mm, dd, yyyy, away, _at, home = name[: -len(".7z")].split(".")
        out.append(Archive(name, f"{yyyy}-{mm}-{dd}", away, home))
    return sorted(out, key=lambda a: (a.game_date, a.filename))


def _evenly_spaced(items: list, n: int) -> list:
    """n items spread across the list, endpoints included. Spans the season
    instead of clustering in whatever month happens to be listed first."""
    if n >= len(items):
        return list(items)
    step = (len(items) - 1) / (n - 1) if n > 1 else 0
    return [items[round(i * step)] for i in range(n)]


def select_games(archives: list[Archive], keep: set[str] = frozenset()) -> list[Archive]:
    """Apply the locked coverage-based sampling rule.

    `keep` is any game already in the manifest: those are ingested and live in
    BigQuery, so dropping them would orphan loaded data. Forced in up front.
    """
    coverage: dict[str, list[Archive]] = {}
    for a in archives:
        for t in a.teams:
            coverage.setdefault(t, []).append(a)

    ranked = sorted(coverage, key=lambda t: (-len(coverage[t]), t))
    top = list(FORCED_TEAMS) + [t for t in ranked if t not in FORCED_TEAMS]
    top = top[:TOP_TEAMS]

    selected: dict[str, Archive] = {a.filename: a for a in archives if a.filename in keep}
    for team in sorted(top, key=lambda t: -len(coverage[t])):
        have = [a for a in selected.values() if team in a.teams]
        need = GAMES_PER_TOP_TEAM - len(have)  # a head-to-head counts for both teams
        if need <= 0:
            continue
        pool = [a for a in coverage[team] if a.filename not in selected]
        for a in _evenly_spaced(pool, need):
            selected[a.filename] = a

    # Scatter: split the rest of the season into equal date-ordered chunks and take
    # one game from each, always the game whose teams are least represented so far.
    # Chunking spreads the picks over the calendar; the tie-break pulls in teams the
    # top-5 phase missed, so the league stays covered without clustering in October.
    counts: dict[str, int] = {}
    for a in selected.values():
        for t in a.teams:
            counts[t] = counts.get(t, 0) + 1

    rest = [a for a in archives if a.filename not in selected]
    size = len(rest) / SCATTER_GAMES
    for i in range(SCATTER_GAMES):
        chunk = rest[round(i * size):round((i + 1) * size)]
        if not chunk:
            continue
        pick = min(chunk, key=lambda a: (min(counts.get(t, 0) for t in a.teams),
                                         sum(counts.get(t, 0) for t in a.teams),
                                         a.game_date))
        selected[pick.filename] = pick
        for t in pick.teams:
            counts[t] = counts.get(t, 0) + 1

    return sorted(selected.values(), key=lambda a: (a.game_date, a.filename))


def resolve(archive: Archive, output_root: str, known: dict[str, Game]) -> Game:
    """Download the archive and read its own game_id/date; land the JSON in bronze.

    Games already in the manifest are trusted as-is (their bronze exists), so a
    rerun doesn't re-download what we already have.
    """
    if archive.filename in known:
        game = known[archive.filename]
        print(f"  {game.game_id}: already in manifest ({archive.filename})")
        return game

    url = TRACKING_URL.format(filename=archive.filename)
    with tempfile.TemporaryDirectory() as tmp:
        tmpdir = Path(tmp)
        path = tmpdir / archive.filename
        _download(url, path)
        data = _extract_json_bytes(path, tmpdir / "extracted")

    header = json.loads(data)
    game_id, game_date = header["gameid"], header["gamedate"]
    if game_date != archive.game_date:
        raise RuntimeError(
            f"{archive.filename}: header date {game_date} != filename date {archive.game_date}"
        )

    game = Game(game_id, archive.filename, game_date, archive.away, archive.home, archive.season)
    dest = bronze_path(output_root, "tracking", game, f"{game_id}.json")
    if exists(dest):
        print(f"  {game_id}: bronze exists ({archive.filename})")
    else:
        write_bytes(dest, data)
        print(f"  {game_id}: {len(data) / 1e6:.0f} MB -> {dest}")
    return game


def write_manifest(games: list[Game]) -> None:
    with open(MANIFEST_PATH, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["game_id", "tracking_filename", "game_date", "away", "home", "season"])
        for g in sorted(games, key=lambda g: g.game_date):
            w.writerow([g.game_id, g.tracking_filename, g.game_date, g.away, g.home, g.season])
    print(f"wrote {len(games)} game(s) -> {MANIFEST_PATH}")


def main() -> None:
    p = argparse.ArgumentParser(description="Build games.csv from the upstream tracking archives.")
    p.add_argument("--dry-run", action="store_true", help="show the selection; download nothing")
    p.add_argument("--output-root", default="./data", help="local dir or gs:// root")
    args = p.parse_args()

    archives = list_archives()
    print(f"upstream: {len(archives)} archive(s), "
          f"{archives[0].game_date} .. {archives[-1].game_date}")
    known = {g.tracking_filename: g for g in load_manifest()}
    picked = select_games(archives, keep=set(known))

    teams: dict[str, int] = {}
    for a in picked:
        for t in a.teams:
            teams[t] = teams.get(t, 0) + 1
    print(f"selected: {len(picked)} game(s), {len(teams)} team(s), "
          f"{picked[0].game_date} .. {picked[-1].game_date}")
    print("  per-team: " + ", ".join(
        f"{t}={n}" for t, n in sorted(teams.items(), key=lambda kv: (-kv[1], kv[0]))))

    if args.dry_run:
        for a in picked:
            print(f"  {a.game_date}  {a.away} @ {a.home}  {a.filename}")
        return

    games = [resolve(a, args.output_root, known) for a in picked]
    write_manifest(games)


if __name__ == "__main__":
    main()
