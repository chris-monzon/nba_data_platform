-- Every populated source description must survive into event.description.
--
-- Guards the bug this test was written for: event.sql used to `coalesce(HOME, VISITOR, NEUTRAL)`
-- on the assumption that exactly one was populated. 1,051 of 19,791 events populate BOTH home and
-- visitor -- cross-team plays are narrated from both sides -- so coalesce silently dropped the
-- second, hiding ~half of all blocks and steals from anything reading the text.
--
-- The assumption was written as a comment and never tested, which is exactly how the jump-ball
-- primary key survived to 43 games. This is the test that would have caught it: it asserts the
-- invariant (nothing populated is lost) rather than the symptom (a specific row count), so it
-- keeps working as games are added.
--
-- Returns the offending rows; empty result = pass.

with raw as (

    select
        lpad(cast(GAME_ID as string), 10, '0') as game_id,
        EVENTNUM                               as event_id,
        HOMEDESCRIPTION                        as home_desc,
        VISITORDESCRIPTION                     as visitor_desc,
        NEUTRALDESCRIPTION                     as neutral_desc
    from {{ source('nba_silver', 'pbp_raw') }}

)

select
    r.game_id,
    r.event_id,
    r.home_desc,
    r.visitor_desc,
    r.neutral_desc,
    e.description as built_description
from raw r
join {{ ref('event') }} e
  on e.game_id = r.game_id
 and e.event_id = r.event_id
-- STRPOS, not CONTAINS_SUBSTR: BigQuery requires CONTAINS_SUBSTR's second argument to be a
-- constant expression, and here the needle is a column.
where (r.home_desc     is not null and strpos(e.description, r.home_desc)    = 0)
   or (r.visitor_desc  is not null and strpos(e.description, r.visitor_desc) = 0)
   or (r.neutral_desc  is not null and strpos(e.description, r.neutral_desc) = 0)
