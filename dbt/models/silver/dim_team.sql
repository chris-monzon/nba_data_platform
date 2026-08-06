{{ config(materialized='table', cluster_by=['team_id']) }}

-- Deduped on team_id (per-game slices recur across games).
-- Conference is not present in our sources -> NULL (see course notes).

select
    team_id,
    abbreviation,
    full_name,
    cast(null as string) as conference
from (
    select
        *,
        row_number() over (partition by team_id order by abbreviation) as rn
    from {{ source('nba_silver', 'dim_team_raw') }}
)
where rn = 1
