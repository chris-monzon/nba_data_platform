{{
    config(
        materialized='table',
        partition_by={
            'field': 'season_start_year',
            'data_type': 'int64',
            'range': {'start': 1996, 'end': 2041, 'interval': 1}
        },
        cluster_by=['game_id']
    )
}}

-- The conformed semantic event spine: one row per (game_id, event_id) -- the real PK.
--
-- Storage: NATIVE (materialized table), not a view or external, because PBP needs real compute
-- at silver. We materialize the conform ONCE rather than re-run it on every query. Tracking
-- stayed external because its Parquet was pre-conformed -- "materialize where the compute is."
--
-- Partitioning: BigQuery cannot PARTITION BY a STRING, so "partition by season" is realized as
-- integer-range partitioning on the derived season_start_year, with the human-readable season
-- label kept as a separate column.
--
-- Load envelope: full refresh (static 10-year-old season). The SELECT is written game-filterable
-- so the SAME logic becomes a MERGE source if this is ever extended to live nightly accumulation
-- -- at which point this becomes materialized='incremental' with unique_key=['game_id','event_id'].

select
    season_start_year,                                              -- INT, partition key
    concat(cast(season_start_year as string), '-',
           lpad(cast(mod(season_start_year + 1, 100) as string), 2, '0')) as season,  -- "2015-16"
    game_id,
    EVENTNUM as event_id,                                           -- PK = (game_id, event_id)
    PERIOD   as period,

    -- PCTIMESTRING "MM:SS" -> seconds remaining in the period (safe_cast guards odd formats).
    safe_cast(split(PCTIMESTRING, ':')[offset(0)] as int64) * 60
      + safe_cast(split(PCTIMESTRING, ':')[offset(1)] as int64)     as event_clock_seconds,
    PCTIMESTRING as clock_display,

    -- EVENTMSGTYPE decode -- all 14 codes confirmed against in-data descriptions
    -- (see course_materials/pbp_event_code_decode.md). Unknown codes -> 'OTHER', raw code retained.
    case EVENTMSGTYPE
        when 1  then 'MADE_SHOT'
        when 2  then 'MISSED_SHOT'
        when 3  then 'FREE_THROW'
        when 4  then 'REBOUND'
        when 5  then 'TURNOVER'
        when 6  then 'FOUL'
        when 7  then 'VIOLATION'
        when 8  then 'SUBSTITUTION'
        when 9  then 'TIMEOUT'
        when 10 then 'JUMP_BALL'
        when 11 then 'EJECTION'
        when 12 then 'PERIOD_BEGIN'
        when 13 then 'PERIOD_END'
        when 18 then 'INSTANT_REPLAY'                               -- best-effort ("Support Ruling")
        else 'OTHER'
    end as event_type,
    EVENTMSGTYPE       as event_type_code,                          -- raw code, for traceability
    EVENTMSGACTIONTYPE as event_action_type,                        -- subtype passthrough

    -- Field-goal made/miss only (types 1/2); FREE_THROW and non-shots are NULL by design.
    case when EVENTMSGTYPE = 1 then true
         when EVENTMSGTYPE = 2 then false end as shot_made_flag,

    -- Exactly one of the three descriptions is populated (0 all-null rows in our data).
    coalesce(HOMEDESCRIPTION, VISITORDESCRIPTION, NEUTRALDESCRIPTION) as description,

    -- Primary actor (PLAYER1), conformed via PERSON1TYPE. PBP OVERLOADS the PLAYER1 slot: it holds
    -- a real player only when PERSON1TYPE IN (4,5) (home/visitor player). For team-level events it
    -- holds a *team* id (2=home, 3=visitor -- e.g. team rebound/timeout/turnover), and for replay
    -- rulings an *official* id (type 0). So keep event_player_id a CLEAN FK to dim_player (real
    -- players only, else NULL), and recover the team into event_team_id for BOTH player events (the
    -- player's team) AND team events (the team id sitting in the player slot). 0 = "no player"
    -- sentinel; PLAYER1_TEAM_ID is float64(NaN) when absent.
    -- (Found via cross-source FK validation vs dim_player.)
    case when PERSON1TYPE in (4, 5) then nullif(PLAYER1_ID, 0) end   as event_player_id,
    case when PERSON1TYPE in (4, 5) then PLAYER1_NAME end            as event_player_name,
    case when PERSON1TYPE in (4, 5) then safe_cast(PLAYER1_TEAM_ID as int64)
         when PERSON1TYPE in (2, 3) then PLAYER1_ID end              as event_team_id

from {{ ref('stg_pbp') }}
