-- shot_type must be a clean shot descriptor, present on every field-goal attempt.
--
-- Guards a bug this test was written for. The first implementation stripped the player name by
-- matching the "Name 24' " lead-in, which silently failed on dunks and alley-oops -- they carry no
-- distance -- leaving values like "Williams  Dunk" and "Rush  3PT Jump Shot". The extraction now
-- anchors forward from the shot vocabulary instead, but the failure mode is easy to reintroduce,
-- and it degrades quietly: a polluted value still groups and filters, it just fragments the
-- vocabulary into one bucket per player.
--
-- Asserts properties rather than an enumerated list of ~50 phrases, so a genuinely new shot
-- descriptor does not fail the build while contamination still does:
--   * present for every field goal (the extraction matched something)
--   * no digits          -> a distance or a "(12 PTS)" annotation leaked through
--   * no apostrophe      -> the "24'" distance marker leaked through
--   * no "MISS"          -> the miss prefix leaked through
--   * not absurdly long  -> the longest legitimate phrase is
--                           "Turnaround Fadeaway Bank Jump Shot" at 34 chars
--
-- Returns offending rows; empty result = pass.

select
    game_id,
    event_id,
    event_type,
    shot_type,
    description
from {{ ref('event') }}
where event_type in ('MADE_SHOT', 'MISSED_SHOT')
  and (
        shot_type is null
     or regexp_contains(shot_type, r'\d')
     or strpos(shot_type, "'") > 0
     or strpos(shot_type, 'MISS') > 0
     or length(shot_type) > 40
  )
