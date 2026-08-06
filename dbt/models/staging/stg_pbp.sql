{{ config(materialized='ephemeral') }}

-- Shared PBP prep, factored out of what used to be a duplicated CTE in both the event and
-- event_participant DDL. Ephemeral: this inlines as a CTE into each consumer, so it costs
-- nothing and creates no table -- exactly the behavior the hand-written SQL had.
--
-- Two things happen here, both of which every PBP consumer needs:
--   1. game_id: payload GAME_ID is an int (21500438); zero-pad to the 10-char canonical key.
--      EXCEPT(GAME_ID) avoids a duplicate-name collision (BQ column names are case-insensitive).
--   2. season_start_year: PBP payload has no season column, so derive it from the game_id
--      encoding. NBA 10-char id = '00' + season_type(1) + YY(2) + game_num(5); chars 4-5 are
--      the season start year. Century guard (YY<50 => 2000s) only matters pre-2000; harmless here.

with raw as (

    select
        lpad(cast(GAME_ID as string), 10, '0') as game_id,
        * except (GAME_ID)
    from {{ source('nba_silver', 'pbp_raw') }}

)

select
    *,
    if(cast(substr(game_id, 4, 2) as int64) < 50,
       2000 + cast(substr(game_id, 4, 2) as int64),
       1900 + cast(substr(game_id, 4, 2) as int64)) as season_start_year
from raw
