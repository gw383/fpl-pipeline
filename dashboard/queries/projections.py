"""The projection model's per-gameweek output, for ranking players over
any number of gameweeks ahead and planning the next one.

``analytics.player_gameweek_projection`` (projections/run.py) has one row
per player per upcoming gameweek: expected points by scoring category, the
same if he starts whenever he's fit (``*_if_start``), and his chances of
starting and playing. Older data files don't have it yet; these return an
empty frame then.
"""

from __future__ import annotations

import pandas as pd
import streamlit as st

from database import run_query, table_exists
from settings import CACHE_TTL_SECONDS

TABLE = "player_gameweek_projection"


@st.cache_data(ttl=CACHE_TTL_SECONDS)
def has_gameweek_projection() -> bool:
    return table_exists(TABLE)


@st.cache_data(ttl=CACHE_TTL_SECONDS)
def get_gameweek_projection(position: int | None = None) -> pd.DataFrame:
    """Every player's projection for each upcoming gameweek (``position``
    1-4 restricts it to one position), with name, club and price."""
    if not has_gameweek_projection():
        return pd.DataFrame()
    return run_query(
        f"""
        select
            g.*,
            p.p_full_name as player,
            p.p_web_name as web_name,
            p.p_position,
            p.p_team as team_id,
            p.p_price as price,
            p.p_status,
            p.p_news,
            t.team_short_name,
            t.team_primary_colour,
            t.team_secondary_colour,
            pr.star as rating
        from analytics.{TABLE} g
        inner join analytics.players p on p.p_id = g.p_id
        left join analytics.teams t on t.team_id = p.p_team
        left join analytics.player_rating pr on pr.p_id = g.p_id
        where (:position is null or p.p_position = :position)
        order by g.p_id, g.gw
        """,
        {"position": position},
    )


@st.cache_data(ttl=CACHE_TTL_SECONDS)
def get_fixture_labels(gw: int) -> pd.DataFrame:
    """Each club's opponent(s) in gameweek ``gw``, e.g. "LIV (H)" or
    "ARS (A), CHE (H)" for a double. Clubs without a fixture aren't listed."""
    sides = run_query(
        """
        select f.f_home_team as team_id, t.team_short_name as opponent, 'H' as venue, f.f_kickoff_time
        from analytics.fixtures f
        join analytics.teams t on t.team_id = f.f_away_team
        where f.f_gameweek = :gw
        union all
        select f.f_away_team, t.team_short_name, 'A', f.f_kickoff_time
        from analytics.fixtures f
        join analytics.teams t on t.team_id = f.f_home_team
        where f.f_gameweek = :gw
        """,
        {"gw": gw},
    )
    if sides.empty:
        return pd.DataFrame(columns=["team_id", "fixture"])
    sides = sides.sort_values("f_kickoff_time")
    sides["label"] = sides["opponent"] + " (" + sides["venue"] + ")"
    return sides.groupby("team_id", as_index=False)["label"].agg(", ".join).rename(columns={"label": "fixture"})


@st.cache_data(ttl=CACHE_TTL_SECONDS)
def get_player_prices() -> pd.DataFrame:
    """Current and start-of-season price of every player (tenths of £1m)."""
    return run_query(
        """
        select p_id, round(p_price * 10) as now_cost, round(p_start_price * 10) as start_cost
        from analytics.players
        """
    )


@st.cache_data(ttl=CACHE_TTL_SECONDS)
def get_player_directory() -> pd.DataFrame:
    """Every player's name, position, club (with its colours) and price
    (tenths of £1m), and FPL's injury news."""
    return run_query(
        """
        select
            p.p_id,
            p.p_full_name as player,
            p.p_web_name as web_name,
            p.p_position,
            p.p_team as team_id,
            cast(round(p.p_price * 10) as integer) as price,
            cast(round(p.p_start_price * 10) as integer) as start_price,
            p.p_status,
            p.p_news,
            t.team_short_name,
            t.team_primary_colour,
            t.team_secondary_colour
        from analytics.players p
        left join analytics.teams t on t.team_id = p.p_team
        """
    )
