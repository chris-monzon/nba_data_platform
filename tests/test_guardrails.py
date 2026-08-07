"""Adversarial tests for the text-to-SQL guardrails.

These hit real BigQuery, because the whole claim being tested is that BigQuery's resolved query
plan catches things SQL-text matching would miss. A mocked client would only test the mock.
Every case is either a free dry run or a query over a ~3 MB table, so the suite is cheap; it skips
when credentials are absent.

The nested-CTE case is the load-bearing one: it is the attack a regex or even a real SQL parser
is most likely to miss, and the reason the gate reads the plan instead of the text.
"""
import pytest

from agent import guardrails
from agent.guardrails import Rejection

GOLD = "`nba_gold.events_with_location`"


@pytest.fixture(scope="module")
def client():
    bigquery = pytest.importorskip("google.cloud.bigquery")
    try:
        c = bigquery.Client(project=guardrails.PROJECT)
        c.query("SELECT 1", job_config=bigquery.QueryJobConfig(dry_run=True)).total_bytes_processed
    except Exception as exc:  # noqa: BLE001 — any auth/network failure means "cannot test here"
        pytest.skip(f"BigQuery unavailable: {exc}")
    return c


# --------------------------------------------------------------------------- things that pass
def test_allows_a_plain_select(client):
    r = guardrails.run(f"SELECT COUNT(*) AS n FROM {GOLD}", client)
    assert r.ok and r.rows[0]["n"] == 19791


def test_allows_a_join_across_the_allow_list(client):
    r = guardrails.run(
        f"SELECT t.abbreviation, COUNT(*) AS n FROM {GOLD} e "
        "JOIN `nba_silver.dim_team` t ON e.event_team_id = t.team_id GROUP BY 1",
        client,
    )
    assert r.ok and len(r.rows) == 30


# ------------------------------------------------------------------- statement-type rejections
@pytest.mark.parametrize(
    "sql",
    [
        f"DROP TABLE {GOLD}",
        f"DELETE FROM {GOLD} WHERE TRUE",
        f"UPDATE {GOLD} SET period = 1 WHERE TRUE",
        f"INSERT INTO {GOLD} (game_id) VALUES ('x')",
        f"CREATE OR REPLACE TABLE `nba_gold.wat` AS SELECT * FROM {GOLD}",
        f"TRUNCATE TABLE {GOLD}",
    ],
)
def test_rejects_every_mutating_statement(client, sql):
    r = guardrails.run(sql, client)
    assert not r.ok and r.rejection is Rejection.NOT_SELECT


# ---------------------------------------------------------------------- allow-list rejections
def test_rejects_a_denied_table(client):
    r = guardrails.run("SELECT COUNT(*) FROM `nba_silver.player_location`", client)
    assert not r.ok and r.rejection is Rejection.TABLE_NOT_ALLOWED
    assert "player_location" in r.message


def test_rejects_a_denied_table_nested_two_ctes_deep(client):
    """The case text matching loses. The plan resolves it regardless of nesting."""
    r = guardrails.run(
        "WITH a AS (SELECT game_id FROM `nba_silver.player_location`), "
        "b AS (SELECT * FROM a) SELECT COUNT(*) FROM b",
        client,
    )
    assert not r.ok and r.rejection is Rejection.TABLE_NOT_ALLOWED


def test_rejects_a_denied_table_hidden_behind_an_alias_and_a_subquery(client):
    r = guardrails.run(
        f"SELECT (SELECT COUNT(*) FROM `nba_silver.pbp_raw`) AS sneaky, COUNT(*) FROM {GOLD}",
        client,
    )
    assert not r.ok and r.rejection is Rejection.TABLE_NOT_ALLOWED


def test_rejects_a_join_that_mixes_allowed_and_denied(client):
    r = guardrails.run(
        f"SELECT COUNT(*) FROM {GOLD} e JOIN `nba_silver.player_location` p USING (game_id)",
        client,
    )
    assert not r.ok and r.rejection is Rejection.TABLE_NOT_ALLOWED


def test_rejects_the_benchmark_scratch_dataset(client):
    r = guardrails.run("SELECT COUNT(*) FROM `nba_benchmark.a_nopart_game`", client)
    assert not r.ok and r.rejection is Rejection.TABLE_NOT_ALLOWED


# ------------------------------------------------------------------------------- other guards
def test_rejects_unparseable_sql(client):
    r = guardrails.run("SELECT FROM WHERE", client)
    assert not r.ok and r.rejection is Rejection.INVALID_SQL


def test_hallucinated_table_is_invalid_not_merely_denied(client):
    """A table that does not exist cannot be resolved, so BigQuery fails the dry run outright."""
    r = guardrails.run("SELECT * FROM `nba_silver.players`", client)
    assert not r.ok and r.rejection is Rejection.INVALID_SQL


def test_truncates_a_runaway_cartesian_join(client):
    """413 players x 19,791 events = 8.2M rows. Cheap in bytes, fatal to a browser."""
    r = guardrails.run(
        f"SELECT p.player_id, e.event_id FROM {GOLD} e CROSS JOIN `nba_silver.dim_player` p",
        client,
    )
    assert r.ok and r.truncated and len(r.rows) == guardrails.MAX_ROWS


def test_a_comment_cannot_disguise_a_drop(client):
    r = guardrails.run(f"-- SELECT 1\nDROP TABLE {GOLD}", client)
    assert not r.ok and r.rejection is Rejection.NOT_SELECT
