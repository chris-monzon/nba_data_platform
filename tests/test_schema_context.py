"""The agent's schema context must stay in sync with the dbt descriptions it is generated from.

agent/schema_context.md is committed (dbt/target/ is gitignored, so a fresh clone has no manifest
to build it from). That convenience creates a rot risk: change a .yml description, forget to
regenerate, and the agent is quietly reasoning about a warehouse that no longer exists.

This test closes that gap by regenerating and comparing. It skips rather than fails when the dbt
artifacts are absent, so a clone without BigQuery credentials is not punished for a build it
cannot run.
"""
import pytest

from agent.build_context import OUTPUT, TARGET, render


@pytest.mark.skipif(
    not (TARGET / "manifest.json").exists() or not (TARGET / "catalog.json").exists(),
    reason="dbt artifacts absent — run `dbt docs generate` to exercise this test",
)
def test_committed_schema_context_matches_dbt():
    assert OUTPUT.exists(), "agent/schema_context.md is missing — run `python -m agent.build_context`"
    assert OUTPUT.read_text() == render(), (
        "agent/schema_context.md is stale: the dbt descriptions changed since it was generated. "
        "Run `uv run python -m agent.build_context` and commit the result."
    )


@pytest.mark.skipif(
    not (TARGET / "manifest.json").exists(),
    reason="dbt artifacts absent",
)
def test_context_covers_the_allow_list_and_nothing_else():
    """The context IS the allow-list as far as the model is concerned — a table missing here is
    invisible to it, and a table present here but denied by the guardrails is a confusing dead end."""
    text = render()
    for name in ("events_with_location", "dim_game", "dim_team", "dim_player",
                 "player_team_season", "event_participant"):
        assert f".{name}`" in text, f"{name} missing from the agent's schema context"
    # Match the QUALIFIED table form, not the bare word: `shot_location` is a substring of the
    # column `has_shot_location`, and several descriptions legitimately mention these tables in
    # prose ("the tracking-derived shot_location join"). Prose is fine — a queryable table
    # heading is not.
    for denied in ("nba_silver.player_location", "nba_silver.pbp_raw",
                   "nba_silver.shot_location", "nba_silver.moment", "nba_benchmark."):
        assert f"`{denied}" not in text, f"{denied} is not allow-listed but is offered as a table"
