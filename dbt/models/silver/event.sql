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

with src as (

    -- Resolve the two forms of the PBP description text ONCE; several columns below derive from
    -- them and the expressions are not trivial.
    --
    --   description  -- every populated half, joined. The human-readable record of the play.
    --   actor_desc   -- the ACTING player's half only. On a blocked shot the opponent's half is
    --                   "Green BLOCK (2 BLK)", which is a different sentence about a different
    --                   player; deriving the shooter's attributes from it would be wrong. Picking
    --                   the half without "BLOCK" isolates the actor. For every non-blocked event
    --                   only one half is populated, so this is a no-op there.
    select
        *,
        (select string_agg(d, ' | ' order by pos)
         from unnest([HOMEDESCRIPTION, VISITORDESCRIPTION, NEUTRALDESCRIPTION]) d with offset pos
         where d is not null)                                        as description,
        (select h
         from unnest([HOMEDESCRIPTION, VISITORDESCRIPTION, NEUTRALDESCRIPTION]) h
         where h is not null and strpos(h, 'BLOCK') = 0
         limit 1)                                                    as actor_desc
    from {{ ref('stg_pbp') }}

)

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

    -- Did the attempt go in? Covers ALL scoring attempts: field goals AND free throws.
    --
    -- Free throws were previously NULL here "by design", which made points uncomputable from typed
    -- columns -- the single most basic basketball question. PBP carries no made/missed field for a
    -- free throw; the only signal is the text, and it is an exact partition: of 2,010 free throws,
    -- 514 begin with "MISS" and 1,496 do not, with zero carrying both markers and zero carrying
    -- neither. Verified before relying on it, same standard as the participant role decode.
    --
    -- Still NULL for non-attempts (rebounds, fouls, subs...) -- there is nothing to make or miss.
    case when EVENTMSGTYPE = 1 then true
         when EVENTMSGTYPE = 2 then false
         when EVENTMSGTYPE = 3 then not starts_with(actor_desc, 'MISS') end as shot_made_flag,

    -- JOIN the populated descriptions; do NOT coalesce.
    --
    -- This previously read `coalesce(HOME, VISITOR, NEUTRAL)` under the comment "exactly one of the
    -- three is populated". That was two claims and only one was verified: "never all null" is true,
    -- but "exactly one" is FALSE -- 1,051 of 19,791 events (5.3%) populate BOTH the home and the
    -- visitor description, and coalesce silently discarded the second on every one of them.
    --
    -- The bug hid itself on cross-team events specifically. An assist is credited to a TEAMMATE, so
    -- the shot and the assist land in the same team's string and survive coalesce; a block or a
    -- steal is credited to the OPPONENT and lands in the string that got thrown away. Measured
    -- against raw PBP: only 192 of 392 blocks and 345 of 659 steals were visible in the coalesced
    -- text, so anything reading this column undercounted them by ~2x.
    --
    -- Order is pinned home -> visitor -> neutral (WITH OFFSET), so the output is deterministic
    -- rather than dependent on UNNEST ordering.
    description,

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
         when PERSON1TYPE in (2, 3) then PLAYER1_ID end              as event_team_id,

    -- ---------------------------------------------------------------------------------------
    -- Scoring facts. Within-source PBP attributes, so they belong on this fact table rather than
    -- in the gold geometry mart -- schema/CHANGES.md (#4) named `points`/`shot_type` as intended
    -- for EVENT; this builds them.
    -- ---------------------------------------------------------------------------------------

    -- Was it a three, per the OFFICIAL PBP call? Distinct from gold's `is_three`, which classifies
    -- the RECOVERED RELEASE GEOMETRY and is NULL for the 943 attempts tracking could not locate.
    -- The two disagree on ~18% of locatable shots (723 text-3/geom-2, 396 text-2/geom-3) because
    -- release-point detection has a known inward bias. For anything counting threes or points, the
    -- official call is the right source; the geometric flag is for the shot chart, where it is
    -- consistent with the plotted position. Sanity check: 2,082 of 7,236 attempts = a 28.8% three
    -- rate, against the real 2015-16 league rate of ~28.4%.
    case when EVENTMSGTYPE in (1, 2) then strpos(actor_desc, '3PT') > 0 end as is_three_pbp,

    -- Points scored ON THIS EVENT. 0 for a missed attempt (so AVG over attempts is points per
    -- attempt); NULL for events that are not scoring attempts at all.
    case
        when EVENTMSGTYPE = 1 and strpos(actor_desc, '3PT') > 0 then 3
        when EVENTMSGTYPE = 1                                   then 2
        when EVENTMSGTYPE = 3 and not starts_with(actor_desc, 'MISS') then 1
        when EVENTMSGTYPE in (2, 3)                             then 0
    end                                                          as points,

    -- Shot descriptor, e.g. "Pullup Jump Shot", "Driving Reverse Layup", "Alley Oop Dunk".
    --
    -- Read off the actor's text rather than mapping EVENTMSGACTIONTYPE's 52 codes by hand: the
    -- text IS the canonical phrase for each code, so extracting it is equivalent and does not go
    -- stale when an unseen code appears.
    --
    -- Anchored on the shot VOCABULARY, not on stripping the player name. Stripping the name was
    -- tried first and is wrong: it needs the "Name 24' " lead-in, but dunks and alley-oops carry
    -- no distance, so the name survived into the value ("Williams  Dunk"). Names also range from
    -- "Rush" to "Marc Morris" to "Luc Mbah a Moute", so there is no reliable name pattern to strip.
    -- Matching forward from the first vocabulary word sidesteps the name entirely.
    --
    -- Then drops the trailing "(12 PTS) (Smith 3 AST)" annotations and the "3PT " prefix, which
    -- is_three_pbp already carries and which would otherwise split the vocabulary in two
    -- ("Jump Shot" vs "3PT Jump Shot"). "Pull-Up" is normalized to "Pullup" because action code 103
    -- hyphenates it while 79 and 81 do not, which would otherwise split a filter on pull-ups.
    case when EVENTMSGTYPE in (1, 2) then
        replace(
            regexp_replace(
                regexp_replace(
                    regexp_extract(actor_desc, r'(?:3PT )?(?:Jump|Layup|Dunk|Hook|Driving|Running|Turnaround|Fadeaway|Step Back|Pullup|Pull-Up|Floating|Alley Oop|Tip|Cutting|Putback|Reverse|Finger Roll|Bank).*$'),
                    r' ?\(\d+ (PTS|AST|BLK)\).*$', ''),
                r'^3PT ', ''),
            'Pull-Up', 'Pullup')
    end                                                          as shot_type

from src
