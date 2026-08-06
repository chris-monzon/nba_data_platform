{{ config(materialized='table', cluster_by=['player_id']) }}

-- PLAYER is BIO-ONLY: a player's team is time-varying, so it is not a player attribute.
-- Team-for-a-play comes from the facts; roster history is the player_team_season SCD2 bridge.
-- See schema/CHANGES.md (#5).
--
-- parse_dims.py writes each game's SLICE of every dimension as its own per-game Parquet, so a
-- player recurs across games. Dedup ON THE KEY (not DISTINCT *), so any cross-game attribute
-- disagreement collapses to one row instead of breaking the PK.
--
-- Dims are conformed reference data -> clustered by natural key, but NOT season-partitioned.

select
    player_id,
    first_name,
    last_name,
    position
from (
    select
        *,
        row_number() over (partition by player_id order by last_name, first_name) as rn
    from {{ source('nba_silver', 'dim_player_raw') }}
)
where rn = 1
