"""Chart the Gap 2 benchmark delta for the blog post and the deck.

Two panels, because the benchmark has two findings and they are not the same finding:

  LEFT  -- what the arrangement is worth. Total GB scanned across the 3-query workload,
           stacked by query so the composition is visible: the winner is not the variant
           that is best at any one question, it is the one with no catastrophic column.
  RIGHT -- why the headline metric had to be bytes. Bytes and latency relative to the
           shipped layout. Bytes falls to ~0.5x; latency sits on 1.0x throughout. At this
           scale BigQuery's fixed per-query overhead swamps the difference, so a
           latency-only benchmark would have reported a confident null.

    python -m benchmark.plot_results [--out benchmark/benchmark_delta.png]
"""
from __future__ import annotations

import argparse

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

LABELS = {
    "a_nopart_game": "A  none / game",
    "b_date_game": "B  date / game",
    "c_date_player": "C  date / player",
    "d_date_team": "D  date / team",
    "e_date_player_team": "E  date / player,team",
    "f_date_team_player": "F  date / team,player",
    "g_date_player_opponent": "G  date / player,opp",
}
QLABEL = {
    "Q1_player_one_game": "Q1  player + one game",
    "Q2_player_all_games": "Q2  player, across games",
    "Q3_team_all_games": "Q3  team, across games",
}
QCOLOR = {
    "Q1_player_one_game": "#5B8FF9",
    "Q2_player_all_games": "#F6BD16",
    "Q3_team_all_games": "#E8684A",
}
BEFORE = "a_nopart_game"


def main() -> None:
    p = argparse.ArgumentParser(description="Plot the benchmark delta.")
    p.add_argument("--results", default="benchmark/results.csv")
    p.add_argument("--out", default="benchmark/benchmark_delta.png")
    args = p.parse_args()

    df = pd.read_csv(args.results)
    qs = list(QLABEL)
    gb = df.pivot(index="variant", columns="query", values="gb_scanned")[qs]
    lat = df.pivot(index="variant", columns="query", values="median_s")[qs]
    gb["TOTAL"] = gb.sum(axis=1)
    order = gb["TOTAL"].sort_values(ascending=False).index      # worst at top
    gb, lat = gb.loc[order], lat.loc[order]

    base_gb = gb.loc[BEFORE, "TOTAL"]
    best = gb["TOTAL"].idxmin()

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(15, 6.2),
                                   gridspec_kw={"width_ratios": [1.35, 1]})
    fig.suptitle("Physical table arrangement on 33.7 M tracking rows (2.29 GB, 43 games)",
                 fontsize=14, fontweight="bold", y=0.97)

    # ---- LEFT: stacked total bytes ------------------------------------------------
    y = range(len(gb))
    left = pd.Series(0.0, index=gb.index)
    for q in qs:
        ax1.barh(y, gb[q], left=left, color=QCOLOR[q], label=QLABEL[q],
                 edgecolor="white", linewidth=0.8, height=0.68)
        left += gb[q]
    for i, v in enumerate(gb.index):
        tot = gb.loc[v, "TOTAL"]
        note = f"  {tot:.3f} GB"
        if v == BEFORE:
            note += "   ← before"
        elif v == best:
            note += f"   ← best, {base_gb / tot:.2f}× less"
        elif abs(tot - base_gb) < 1e-9:          # B lands exactly on the baseline
            note += "   ≡ A — partitioning bought nothing"
        ax1.text(tot, i, note, va="center", fontsize=9.5,
                 fontweight="bold" if v in (BEFORE, best) else "normal")
    ax1.set_yticks(list(y))
    ax1.set_yticklabels([LABELS[v] for v in gb.index], fontsize=10)
    ax1.set_xlabel("GB actually scanned across the 3-query workload (cache off)")
    ax1.set_xlim(0, gb["TOTAL"].max() * 1.62)
    ax1.set_title("Total bytes scanned, by query", fontsize=11.5, pad=8)
    ax1.legend(loc="upper right", fontsize=9, frameon=False)
    ax1.spines[["top", "right"]].set_visible(False)
    ax1.grid(axis="x", alpha=0.25)

    # ---- RIGHT: bytes vs latency, relative to the shipped layout ------------------
    rel_gb = gb["TOTAL"] / gb.loc[BEFORE, "TOTAL"]
    rel_lat = lat.sum(axis=1) / lat.loc[BEFORE].sum()
    idx = range(len(gb))
    h = 0.36
    ax2.barh([i + h / 2 for i in idx], rel_gb, height=h, color="#2E7D32",
             label="bytes scanned", edgecolor="white")
    ax2.barh([i - h / 2 for i in idx], rel_lat, height=h, color="#B0BEC5",
             label="median latency", edgecolor="white")
    ax2.axvline(1.0, color="#37474F", lw=1.4, ls="--")
    ax2.text(1.01, -0.62, "shipped layout = 1.0", fontsize=9, color="#37474F")
    ax2.set_yticks(list(idx))
    ax2.set_yticklabels([LABELS[v].split()[0] for v in gb.index], fontsize=10)
    ax2.set_xlabel("relative to the shipped layout (lower is better)")
    ax2.set_title("Bytes moved. Latency did not.", fontsize=11.5, pad=8)
    ax2.set_xlim(0, 1.30)
    ax2.legend(loc="upper right", fontsize=9, frameon=False)
    ax2.spines[["top", "right"]].set_visible(False)
    ax2.grid(axis="x", alpha=0.25)

    fig.text(0.5, 0.015,
             "A ≡ B to four decimals: date partitioning bought nothing, because game_id is monotonic "
             "in date and already encoded it.  "
             "E ≈ G ≈ C within 0.4%: the leading cluster column does nearly all the work.",
             ha="center", fontsize=9.2, style="italic", color="#455A64")

    fig.tight_layout(rect=[0, 0.045, 1, 0.94])
    fig.savefig(args.out, dpi=200)
    print(f"wrote {args.out}")


if __name__ == "__main__":
    main()
