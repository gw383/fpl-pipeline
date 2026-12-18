-- One row per player named in a team sheet (starting eleven or bench) in
-- the current season, from the Premier League match API. Player and team
-- codes are Opta codes, matching FPL's `code` fields.
select
    l.match_id        as match_id,
    l.event_id        as matchweek,
    l.home_team_code  as home_team_code,
    l.away_team_code  as away_team_code,
    l.team_code       as team_code,
    l.player_code     as player_code,
    l.role            as role
from {{ source('raw', 'raw_pl_lineups') }} l
{{ join_current_season('l') }}
