{{ config(severity='warn', warn_if='!=0', error_if='>1000000') }}

-- GROUND TRUTH CHECK (warn-only, by design).
--
-- Our is_three is computed from recovered court geometry; PBP independently states '3PT' in its
-- description text. They should mostly agree -- ~85% was the measured baseline. This is a
-- HEURISTIC cross-check, not an invariant: release-point detection has a known inward bias that
-- produces a small number of false-negative threes, so exact agreement is not expected and a
-- mismatch must NOT fail the build.
--
-- Severity is 'warn' so a drift shows up in `dbt build` output as a signal to investigate,
-- rather than breaking the pipeline. Fails (warns) only if agreement drops below 80%.

with agreement as (

    select
        countif(contains_substr(description, '3PT') = is_three) as n_agree,
        count(*)                                                as n_total
    from {{ ref('events_with_location') }}
    where has_shot_location
      and is_three is not null

)

select
    n_agree,
    n_total,
    round(n_agree / n_total, 4) as agreement_rate
from agreement
where n_total > 0
  and n_agree / n_total < 0.80
