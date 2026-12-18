"""Rank players over the next N gameweeks from the per-gameweek projection
(queries/projections.py), either as projected or as if each player starts
every match he's fit for. Pure pandas, no Streamlit."""

from __future__ import annotations

import pandas as pd

POINT_COMPONENTS = [
    "pts_appearance",
    "pts_goals",
    "pts_assists",
    "pts_penalties",
    "pts_clean_sheet",
    "pts_goals_conceded",
    "pts_saves",
    "pts_defcon",
    "pts_bonus",
    "pts_cards",
]

IDENTITY = ["p_id", "player", "web_name", "p_position", "team_short_name", "price", "rating", "p_status", "p_news"]


def window_totals(
    gameweeks: pd.DataFrame, n_gameweeks: int, if_starting: bool = False, min_start_if_fit: float = 0.0
) -> pd.DataFrame:
    """One row per player: expected points over the first ``n_gameweeks``
    upcoming gameweeks, split by scoring category, best first, with
    ``window_rank``.

    With ``if_starting`` the points are those if he starts every match he's
    fit for (injury and suspension risk still count: a player who's out
    can't start), and only players who start at least ``min_start_if_fit``
    of matches when fit are kept (on average over the window), so a squad
    player who's scored in a few cameos isn't ranked as a regular.
    """
    if gameweeks.empty:
        return pd.DataFrame()
    window = gameweeks[gameweeks["gw_index"] < n_gameweeks]
    suffix = "_if_start" if if_starting else ""
    sums = {c: (f"{c}{suffix}", "sum") for c in [*POINT_COMPONENTS, "xpts"]}
    next_gw = (
        window[window["gw_index"] == 0]
        .groupby("p_id")
        .agg(xpts_next_gw=(f"xpts{suffix}", "sum"), start_prob_next_gw=("start_prob", "mean"))
    )
    out = window.groupby("p_id").agg(
        **sums,
        xstarts=("xstarts", "sum"),
        fixtures=("fixtures", "sum"),
        start_prob_if_fit=("start_prob_if_fit", "mean"),
        availability=("availability", "mean"),
    )
    identity = window.drop_duplicates("p_id").set_index("p_id")[[c for c in IDENTITY if c != "p_id"]]
    out = identity.join(out, how="inner").join(next_gw).reset_index()
    out["xpts_next_gw"] = out["xpts_next_gw"].fillna(0.0)  # no fixture next gameweek
    if if_starting:
        out = out[out["start_prob_if_fit"] >= min_start_if_fit]
    out["xpts_per_million"] = out["xpts"] / out["price"].where(out["price"] > 0)
    out = out.sort_values(["xpts", "player"], ascending=[False, True]).reset_index(drop=True)
    out["window_rank"] = range(1, len(out) + 1)
    return out


def gameweeks_available(gameweeks: pd.DataFrame) -> int:
    """How many upcoming gameweeks the projection covers."""
    return int(gameweeks["gw_index"].max()) + 1 if not gameweeks.empty else 0
