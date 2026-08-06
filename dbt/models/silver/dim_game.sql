{{ config(materialized='table', cluster_by=['game_id']) }}

-- One row per game. Arena is not present in our sources -> NULL (see course notes).

select
    game_id,
    season_id,
    home_team_id,
    away_team_id,
    game_date,
    cast(null as string) as arena
from (
    select
        *,
        row_number() over (partition by game_id order by game_date) as rn
    from {{ source('nba_silver', 'dim_game_raw') }}
)
where rn = 1
