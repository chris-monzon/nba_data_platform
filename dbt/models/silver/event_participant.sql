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

-- EVENT <-> PLAYER bridge: the PLAYER1/2/3 repeating group, normalized.
--
-- Resolves the M:M between events and their direct participants (shooter/assister, fouler/fouled,
-- etc.). `role` is event-type-dependent semantics -> left NULL now, decoded later (additive,
-- non-breaking).
--
-- PK = (game_id, event_id, participant_slot). NOT player-keyed: a player CAN fill two slots of one
-- event -- on a jump ball the winner is both the jumper (PLAYER1) and the tip recipient (PLAYER3).
-- The 2-game sample had no such event, so the original player-keyed PK looked collision-free; it
-- broke on 3 events at 43 games. The unpivot emits exactly one row per slot, so slot-keyed is unique
-- by construction.

with unpivoted as (

    -- Multi-column UNPIVOT: each PLAYERn_* triple becomes one row, tagged with participant_slot.
    -- Carry PERSONnTYPE too: PBP overloads the player slots with team ids (type 2/3) and official
    -- ids (type 0), so we filter to REAL players below -- the bridge is *direct PLAYER participants*.
    select
        season_start_year,
        game_id,
        EVENTNUM as event_id,
        participant_slot,
        player_id,
        player_name,
        player_team_id,
        person_type
    from {{ ref('stg_pbp') }}
    unpivot (
        (player_id, player_name, player_team_id, person_type)
        for participant_slot in (
            (PLAYER1_ID, PLAYER1_NAME, PLAYER1_TEAM_ID, PERSON1TYPE) as 1,
            (PLAYER2_ID, PLAYER2_NAME, PLAYER2_TEAM_ID, PERSON2TYPE) as 2,
            (PLAYER3_ID, PLAYER3_NAME, PLAYER3_TEAM_ID, PERSON3TYPE) as 3
        )
    )

)

select
    season_start_year,
    game_id,
    event_id,
    participant_slot,
    player_id,
    player_name,
    safe_cast(player_team_id as int64) as team_id,
    cast(null as string)               as role   -- semantic role decode deferred (additive later)
from unpivoted
where person_type in (4, 5)   -- real players only (4=home, 5=visitor); excludes team ids (2/3),
                              -- officials (0), and empty slots (0-id) -- keeps the FK to
                              -- dim_player clean
