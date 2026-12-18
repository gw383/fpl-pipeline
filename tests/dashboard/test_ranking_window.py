"""Tests for dashboard/ranking_window.py."""

import pandas as pd

from ranking_window import POINT_COMPONENTS, gameweeks_available, window_totals


def _gameweeks() -> pd.DataFrame:
    rows = []
    players = {
        # p_id: (points a week, if starting, start chance when fit)
        1: (5.0, 5.5, 0.9),  # regular
        2: (1.0, 8.0, 0.05),  # cameo merchant: great per 90, never starts
        3: (3.0, 6.0, 0.5),  # rotation option
    }
    for p, (xpts, if_start, fit) in players.items():
        for gw_index in range(10):
            row = {
                "p_id": p,
                "gw": 16 + gw_index,
                "gw_index": gw_index,
                "player": f"Player {p}",
                "web_name": f"P{p}",
                "p_position": 3,
                "team_short_name": "AAA",
                "price": 5.0,
                "rating": 5.0,
                "p_status": "a",
                "p_news": "",
                "xpts": xpts,
                "xpts_if_start": if_start,
                "xstarts": fit,
                "fixtures": 1,
                "start_prob": fit,
                "start_prob_if_fit": fit,
                "availability": 1.0,
            }
            for c in POINT_COMPONENTS:
                row[c] = xpts / len(POINT_COMPONENTS)
                row[f"{c}_if_start"] = if_start / len(POINT_COMPONENTS)
            rows.append(row)
    return pd.DataFrame(rows)


def test_window_sums_the_chosen_gameweeks():
    gameweeks = _gameweeks()
    assert gameweeks_available(gameweeks) == 10
    three = window_totals(gameweeks, 3).set_index("p_id")
    assert three.loc[1, "xpts"] == 15.0
    assert three.loc[1, "xpts_next_gw"] == 5.0
    assert three.loc[1, "pts_goals"] * len(POINT_COMPONENTS) == 15.0
    assert window_totals(gameweeks, 10).set_index("p_id").loc[1, "xpts"] == 50.0
    assert list(window_totals(gameweeks, 3)["window_rank"]) == [1, 2, 3]


def test_if_starting_keeps_out_players_who_dont_start():
    gameweeks = _gameweeks()
    ranked = window_totals(gameweeks, 5, if_starting=True, min_start_if_fit=0.35)
    assert list(ranked["p_id"]) == [3, 1]  # the rotation option starting beats the regular; no cameo merchant
    assert ranked.iloc[0]["xpts"] == 30.0
    everyone = window_totals(gameweeks, 5, if_starting=True, min_start_if_fit=0.0)
    assert everyone.iloc[0]["p_id"] == 2
