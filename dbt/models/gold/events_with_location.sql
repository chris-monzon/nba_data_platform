{{
    config(
        materialized='table',
        partition_by={
            'field': 'season_start_year',
            'data_type': 'int64',
            'range': {'start': 1996, 'end': 2041, 'interval': 1}
        },
        cluster_by=['game_id', 'period']
    )
}}

-- The HEADLINE serving mart for the event/shot map. The one table Streamlit reads.
--
-- GRAIN: one row per (game_id, event_id) -- the PBP event spine. For field-goal attempts the row
-- carries the shot's court location + geometry; all other events carry NULL location. (The earlier
-- event x PLAYER full-floor grain is DEFERRED -- the 10-player snapshot needs per-event tracking
-- windows, which the clock-desync finding showed can't be pinned by clock alone.)
--
-- WHY shot_location, not a fuzzy-clock join: PBP and SportVU clocks are NOT synced to the second,
-- so matching an event to the nearest-clock tracking frame lands ~9 ft off (up to 40 ft on
-- transition). ingestion/parse_shot_locations.py instead locates each shot from the ball's flight
-- (ball-at-rim -> back up to release), cutting median error to ~2 ft vs PBP's own stated distances.
-- This mart only applies the geometry to those release coordinates (schema T8: cross-source
-- geometry lives in gold).
--
-- 622 NOTE: game 0021500622's tracking is corrupt (clocks misaligned ~55s, 37% of events missing
-- moments), so it has no shot_location rows -- its PBP events remain here with NULL location.
--
-- Clustered by (game_id, period) so single-game/period dashboard reads prune to a few blocks.
-- This clustering is the subject of the performance benchmark (see docs/LAKEHOUSE_PLAN.md Gap 2).

with located as (

    select
        -- event spine
        e.season_start_year,
        e.season,
        e.game_id,
        e.event_id,
        e.period,
        e.event_clock_seconds,
        e.clock_display,
        e.event_type,
        e.event_action_type,
        e.shot_made_flag,
        e.description,
        e.event_player_id,
        e.event_player_name,
        e.event_team_id,

        -- Scoring facts from the PBP record (silver `event`). NOTE the deliberate overlap with
        -- is_three below: `is_three_pbp` is the OFFICIAL call and is never null for a field goal,
        -- while `is_three` is derived from recovered geometry and is null whenever the shot could
        -- not be located. Count threes and points with is_three_pbp; plot with is_three.
        e.is_three_pbp,
        e.points,
        e.shot_type,

        -- shot release location (NULL for non-shots and for unlocatable / 622 shots)
        sl.shot_player_id,
        sl.shooter_x,                       -- shooter's feet at release (the shot-chart location)
        sl.shooter_y,
        sl.ball_x,                          -- ball at release (official-NBA basis; exposed for later)
        sl.ball_y,
        sl.release_game_clock,
        sl.shooter_x is not null as has_shot_location,

        -- shot distance: nearest-hoop from the shooter's release position. Hoops at (5.25,25) &
        -- (88.75,25) on the 94x50 ft court; nearest-hoop is correct except >47ft heaves
        -- (self-flagging).
        case when sl.shooter_x is not null then least(
            sqrt(pow(sl.shooter_x -  5.25, 2) + pow(sl.shooter_y - 25, 2)),
            sqrt(pow(sl.shooter_x - 88.75, 2) + pow(sl.shooter_y - 25, 2))
        ) end as shot_distance

    from {{ ref('event') }} e
    left join {{ source('nba_silver', 'shot_location') }} sl
        on sl.game_id = e.game_id
       and sl.event_id = e.event_id

)

select
    *,
    -- 3pt classification: corner is a straight 22ft line (within 3ft of a sideline, |y-25|>=22),
    -- elsewhere the 23.75ft arc. NULL for rows without a shot location.
    case
        when shot_distance is null     then null
        when abs(shooter_y - 25) >= 22 then shot_distance >= 22
        else                                shot_distance >= 23.75
    end as is_three
from located
