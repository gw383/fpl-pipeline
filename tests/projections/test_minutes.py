"""Tests for the minutes model's use of team sheets, players returning from
an absence, fixture congestion, next man up, and position conversion."""

from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from league import league
from model import (
    ModelConfig,
    minutes_model,
    next_man_up,
    position_conversion,
    project,
    rest_days,
    return_factor,
    squad_absences,
    starters_per_match,
)

# ---------------------------------------------------------------------------
# Team sheets: absent, not dropped
# ---------------------------------------------------------------------------


def _squads(inputs, out: dict[int, list[int]] | None = None, bench: dict[int, list[int]] | None = None):
    """Team sheets for every played gameweek: everyone who played started,
    except players listed in ``out`` (not in the squad those gameweeks) or
    ``bench`` (named but didn't start)."""
    out, bench = out or {}, bench or {}
    rows = []
    for p_id, gw, minutes in inputs.stats[["pg_id", "pg_gameweek", "pg_minutes"]].itertuples(index=False):
        if gw in out.get(p_id, []):
            continue
        started = 0 if gw in bench.get(p_id, []) else int(minutes > 0)
        rows.append((p_id, gw, 1, started))
    return pd.DataFrame(rows, columns=["p_id", "gw_id", "matches_in_squad", "matches_started"])


def _injured_regular(inputs, player: int = 4, missed=(3, 4)):
    stats = inputs.stats.copy()
    stats.loc[(stats["pg_id"] == player) & stats["pg_gameweek"].isin(missed), ["pg_minutes", "pg_starts"]] = 0
    return replace(inputs, stats=stats)


def test_a_regular_out_of_the_squad_was_absent_not_dropped():
    inputs = _injured_regular(league())
    without_sheets = minutes_model(inputs, 5, ModelConfig()).set_index("p_id").loc[4]
    with_sheets = replace(inputs, squads=_squads(inputs, out={4: [3, 4]}))
    minutes = minutes_model(with_sheets, 5, ModelConfig()).set_index("p_id").loc[4]

    assert without_sheets["p_start"] < 0.5  # read as dropped
    assert minutes["p_start"] == pytest.approx(ModelConfig().start_prob_cap)  # still first choice when fit
    assert minutes["absent_run"] == 2


def test_on_the_bench_is_still_a_selection_decision():
    inputs = _injured_regular(league())
    benched = replace(inputs, squads=_squads(inputs, bench={4: [3, 4]}))
    minutes = minutes_model(benched, 5, ModelConfig()).set_index("p_id").loc[4]
    assert minutes["p_start"] < 0.5
    assert minutes["absent_run"] == 0


def test_a_squad_player_left_out_was_not_picked():
    grid = pd.DataFrame({"p_id": 9, "p_team": 1, "gw": [1, 2, 3, 4], "n_matches": 1, "pg_minutes": [0, 0, 0, 0]})
    # Named on the bench for GW1-2 without starting, then left out: not established.
    squads = pd.DataFrame({"p_id": 9, "gw_id": [1, 2], "matches_in_squad": 1, "matches_started": 0})
    # Another player of the same team is in the sheets every week, so they're loaded.
    squads = pd.concat(
        [squads, pd.DataFrame({"p_id": 8, "gw_id": [1, 2, 3, 4], "matches_in_squad": 1, "matches_started": 1})]
    )
    grid = pd.concat([grid, grid.assign(p_id=8, pg_minutes=90)], ignore_index=True)
    absent = squad_absences(grid, squads, ModelConfig())
    assert not absent.any()


def test_no_sheets_for_a_gameweek_means_no_absence_read_into_it():
    grid = pd.DataFrame({"p_id": 9, "p_team": 1, "gw": [1, 2], "n_matches": 1, "pg_minutes": [90, 0]})
    squads = pd.DataFrame({"p_id": 9, "gw_id": [1], "matches_in_squad": 1, "matches_started": 1})
    assert not squad_absences(grid, squads, ModelConfig()).any()  # GW2's sheets aren't loaded


def test_the_backtest_without_flags_keeps_an_absent_player_doubtful():
    inputs = _injured_regular(league())
    inputs = replace(inputs, squads=_squads(inputs, out={4: [3, 4]}))
    cfg = ModelConfig(use_availability=False, horizon=3)
    rows = project(inputs, 5, cfg).fixtures
    rows = rows[rows["p_id"] == 4].sort_values("gw")
    assert (rows["availability"] < 1).all()
    assert rows["availability"].is_monotonic_increasing  # the longer ahead, the likelier he's back


# ---------------------------------------------------------------------------
# Coming back from an absence
# ---------------------------------------------------------------------------


def test_first_match_back_is_discounted_then_recovers():
    cfg = ModelConfig()
    run = pd.Series([2, 2, 2])
    # Available every week: first match back, second match back, settled.
    factor = return_factor(run, pd.Series([1.0, 1.0, 1.0]), pd.Series([0.0, 1.0, 1.0]), pd.Series([0.0, 0.0, 1.0]), cfg)
    first = cfg.return_start_factor[1]
    assert factor.tolist() == pytest.approx([first, 1 - (1 - first) * (1 - cfg.second_match_recovery), 1.0])


def test_longer_absences_mean_a_slower_return():
    cfg = ModelConfig()
    ones, zeros = pd.Series([1.0, 1.0, 1.0]), pd.Series([0.0, 0.0, 0.0])
    factor = return_factor(pd.Series([1, 3, 9]), ones, zeros, zeros, cfg)
    assert factor.is_monotonic_decreasing
    assert factor.iloc[2] == pytest.approx(cfg.return_start_factor[-1])


def test_no_absence_no_discount():
    one = pd.Series([1.0])
    assert return_factor(pd.Series([0]), one, pd.Series([0.0]), pd.Series([0.0]), ModelConfig()).iloc[0] == 1.0


# ---------------------------------------------------------------------------
# Congestion and next man up
# ---------------------------------------------------------------------------


def test_rest_days_between_a_teams_matches():
    fixtures = pd.DataFrame(
        {
            "f_id": [1, 2, 3],
            "f_home_team": [1, 2, 1],
            "f_away_team": [2, 3, 3],
            "f_kickoff_time": ["2026-12-26T15:00:00Z", "2026-12-28T15:00:00Z", "2026-12-29T20:00:00Z"],
        }
    )
    rest = rest_days(fixtures).set_index(["f_id", "team_id"])["rest_days"]
    assert np.isnan(rest[(1, 1)])
    assert rest[(3, 1)] == pytest.approx(3 + 5 / 24)
    assert rest[(3, 3)] == pytest.approx(1 + 5 / 24)
    assert rest_days(fixtures.drop(columns="f_kickoff_time")).empty


def test_a_congested_fixture_rotates_regulars_and_squad_players():
    inputs = league()
    fixtures = inputs.fixtures.copy()
    kickoff = pd.Timestamp("2026-08-15", tz="UTC") + pd.to_timedelta((fixtures["f_gameweek"] - 1) * 7, unit="D")
    rested = fixtures.assign(f_kickoff_time=kickoff.dt.strftime("%Y-%m-%dT%H:%M:%SZ"))
    # Squeeze GW6 to two days after GW5.
    squeezed = rested.copy()
    gw6 = squeezed["f_gameweek"] == 6
    squeezed.loc[gw6, "f_kickoff_time"] = (kickoff[gw6] - pd.Timedelta(days=5)).dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    cfg = ModelConfig(horizon=2, use_next_man_up=False)
    normal = project(replace(inputs, fixtures=rested), 5, cfg).fixtures.set_index(["p_id", "gw"])["p_start"]
    busy = project(replace(inputs, fixtures=squeezed), 5, cfg).fixtures.set_index(["p_id", "gw"])["p_start"]
    assert busy[(1, 6)] < normal[(1, 6)]  # a regular is rested more often
    assert busy[(1, 5)] == pytest.approx(normal[(1, 5)])


def test_an_injured_regulars_starts_go_to_his_understudy():
    f = pd.DataFrame(
        {
            "f_id": 1,
            "team_id": 1,
            "p_position": 1,
            "p_start": [0.0, 0.02, 0.0],  # the regular is out; a backup who rarely plays; a third choice
            "p_sub": [0.0, 0.05, 0.0],
            "availability": [0.0, 1.0, 1.0],
        }
    )
    starters = pd.DataFrame({"team_id": [1], "p_position": [1], "starters": [1.0]})
    p_start = next_man_up(f, starters, ModelConfig())
    assert p_start.iloc[0] == 0.0  # still out
    assert p_start.iloc[1] > 0.6 > p_start.iloc[2]  # the usual backup gets most of it
    assert p_start.sum() == pytest.approx(1.0, abs=0.05)


def test_no_shortfall_changes_nothing():
    f = pd.DataFrame(
        {"f_id": 1, "team_id": 1, "p_position": 1, "p_start": [0.95, 0.05], "p_sub": [0.0, 0.0], "availability": 1.0}
    )
    starters = pd.DataFrame({"team_id": [1], "p_position": [1], "starters": [1.0]})
    assert next_man_up(f, starters, ModelConfig()).tolist() == pytest.approx([0.95, 0.05])


def test_starters_per_match_by_position():
    starters = starters_per_match(league(), 5, ModelConfig()).set_index(["team_id", "p_position"])["starters"]
    assert starters.loc[(1, 1)] == pytest.approx(1.0)
    assert len(starters) == 16  # four teams x four positions


# ---------------------------------------------------------------------------
# Goals per xG and assists per xA by position
# ---------------------------------------------------------------------------


def test_position_conversion_moves_towards_this_seasons_rates():
    inputs = league()
    stats = inputs.stats.copy()
    position = stats["pg_id"].map(inputs.players.set_index("p_id")["p_position"])
    # Forwards get twice as many FPL assists as xA; defenders' xG never goes in.
    stats["pg_assists"] = np.where(position == 4, 2 * stats["pg_xa"], stats["pg_xa"])
    stats["pg_goals"] = np.where(position == 2, 0.0, stats["pg_xg"])
    goals, assists = position_conversion(replace(inputs, stats=stats), 5, ModelConfig())
    assert assists[4] > assists[3]
    assert goals[2] < goals[3] == pytest.approx(1.0)

    off = ModelConfig(use_position_conversion=False)
    goals, assists = position_conversion(replace(inputs, stats=stats), 5, off)
    assert (goals == 1).all() and (assists == 1).all()


def test_projection_reports_starts_and_minutes_when_starting():
    players = project(league(), 5, ModelConfig()).players.set_index("p_id")
    regular = players.loc[1]
    assert 0 < regular["start_prob_next_gw"] <= ModelConfig().start_prob_cap
    assert regular["xstarts_horizon"] == pytest.approx(
        regular["start_prob_next_gw"] * regular["fixtures_in_horizon"], rel=0.05
    )
    assert regular["minutes_if_start"] == pytest.approx(90)
