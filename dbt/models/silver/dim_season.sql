{{ config(materialized='table') }}

-- Static dimension -- there is no source feed for it. Dates are the official 2015-16
-- calendar (approx). Small enough that neither partitioning nor clustering applies.

select * from unnest([struct(
    2015 as season_id,
    '2015-16' as season_label,
    date '2015-10-27' as start_date,
    date '2016-06-19' as end_date
)])
