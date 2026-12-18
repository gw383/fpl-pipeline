-- Fact: one row per fixture (prefix f_).
select
    fixture_id        as f_id,
    gameweek          as f_gameweek,
    away_team         as f_away_team,
    home_team         as f_home_team,
    away_score        as f_away_score,
    home_score        as f_home_score,
    home_difficulty   as f_home_diff,
    away_difficulty   as f_away_diff,
    finished          as f_finished,
    kickoff_time      as f_kickoff_time
from {{ ref('stg_fixtures') }}
