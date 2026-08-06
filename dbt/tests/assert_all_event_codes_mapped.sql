-- Every EVENTMSGTYPE in our data should decode to a named event_type.
-- 'OTHER' is the catch-all sentinel: if any row lands there, the source has a code we have not
-- seen before and the decode in models/silver/event.sql needs extending.
-- (Was a hand-run validation query in the old transform/silver_pbp.sql.)

select
    event_type_code,
    count(*) as n_rows
from {{ ref('event') }}
where event_type = 'OTHER'
group by event_type_code
