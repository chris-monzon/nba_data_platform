# Domain glossary

Hand-written, and deliberately small. Everything the *warehouse* knows about itself is generated
from dbt (see the schema section) — this file is only for conversational conventions that no schema
should be expected to encode. If something here could reasonably live in a dbt model description,
it belongs there instead, where dbt can test it.

- **"Shots"** means field-goal attempts: `event_type IN ('MADE_SHOT','MISSED_SHOT')`. Free throws
  are a separate event type and are **excluded** unless the question asks for them. "How many shots
  did X take" and "how many times did X shoot including free throws" are different questions.
- **"Threes"** means `is_three_pbp` — the official call. Never use `is_three` to count threes or
  compute points; it is derived from recovered geometry and disagrees with the official record on
  about 18% of shots.
- **Points** come from the `points` column. They cannot be reconstructed from other columns.
- **A team named in a question** (`"the Knicks"`, `"GSW"`) must be resolved through
  `nba_silver.dim_team`. The fact tables carry integer team ids only.
- **An opponent** is derived from `dim_game`: whichever of `home_team_id` / `away_team_id` is not
  the team in question.
- **Per-game rates need a floor on games played.** This sample covers teams and players very
  unevenly — the top 5 teams have 8 games each, most others have 1–2. Without a minimum, "most X
  per game" finds the smallest sample rather than the best team or player.
- **If a question needs something the schema does not have, say so.** Do not substitute a proxy and
  do not answer a narrower question as though it were the one asked. Answering the part that *is*
  available and naming the part that is not is the best possible response.
