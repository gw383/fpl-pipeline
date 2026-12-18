-- Fact: how often each player was named in his team's matchday squad per
-- FPL gameweek (only gameweeks he was named at least once). A player of a
-- team whose team sheet is loaded but who has no row here wasn't in the
-- squad: injured, ill, suspended or left out. Each PL match is mapped to
-- its FPL fixture by the two teams' codes, like player_penalties, so a
-- rearranged match lands in the gameweek FPL played it in.
--
-- Used by the projection model to tell games a player missed while out of
-- the squad apart from games he was fit for but didn't start.
with sheets as (
    select
        f.f_id,
        f.f_gameweek  as gw_id,
        l.team_code,
        l.player_code,
        l.role
    from {{ ref('stg_pl_lineups') }} l
    inner join {{ ref('teams') }} th on th.team_code = l.home_team_code
    inner join {{ ref('teams') }} ta on ta.team_code = l.away_team_code
    inner join {{ ref('fixtures') }} f
        on f.f_home_team = th.team_id
        and f.f_away_team = ta.team_id
        and f.f_finished = 1
)

select
    p.p_id,
    s.gw_id,
    count(distinct s.f_id)                                             as matches_in_squad,
    count(distinct case when s.role = 'start' then s.f_id end)        as matches_started
from sheets s
inner join {{ ref('players') }} p on p.p_code = s.player_code
group by p.p_id, s.gw_id
