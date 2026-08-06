{{ config(materialized='table', cluster_by=['player_id']) }}

-- Type-2 SCD bridge for roster membership over time: one row per (player, team, season) stint.
--
-- PoC = single season, so every stint is OPEN (valid_to NULL, is_current TRUE) -- there is no
-- prior team to close. The surrogate key is a deterministic hash of the natural stint key, so it
-- is stable across rebuilds.
--
-- At multi-season scale a team change closes the old stint and opens a new one. That load is a
-- two-step MERGE (a single MERGE cannot both expire the old row and insert the new one):
--
--   -- 1) expire stints whose player now maps to a different current team in the new batch
--   MERGE player_team_season t
--   USING (SELECT player_id, team_id, season_id, start_date AS valid_from FROM new_stints) s
--   ON  t.player_id = s.player_id AND t.is_current
--   WHEN MATCHED AND t.team_id <> s.team_id THEN
--     UPDATE SET valid_to = DATE_SUB(s.valid_from, INTERVAL 1 DAY), is_current = FALSE;
--
--   -- 2) insert the new current stints that don't already exist
--   INSERT player_team_season (...)
--   SELECT FARM_FINGERPRINT(...), player_id, team_id, season_id, start_date, NULL, TRUE
--   FROM new_stints n
--   WHERE NOT EXISTS (SELECT 1 FROM player_team_season t
--                     WHERE t.player_id = n.player_id AND t.team_id = n.team_id
--                       AND t.season_id = n.season_id);
--
-- In dbt that becomes materialized='snapshot' (or an incremental model with a merge strategy);
-- not built here because a single static season has no team changes to detect.

with stints as (

    select distinct season_id, team_id, player_id
    from {{ source('nba_silver', 'roster_raw') }}

)

select
    farm_fingerprint(format('%d|%d|%d', s.season_id, s.team_id, s.player_id)) as player_team_season_id,
    s.player_id,
    s.team_id,
    s.season_id,
    d.start_date       as valid_from,
    cast(null as date) as valid_to,     -- NULL = current stint
    true               as is_current
from stints s
join {{ ref('dim_season') }} d using (season_id)
