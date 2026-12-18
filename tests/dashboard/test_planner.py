"""Tests for dashboard/planner.py (next-gameweek planning)."""

import pandas as pd
import pytest

import planner


def _squad(xpts=None, absent=None) -> pd.DataFrame:
    """2 GK, 5 DEF, 5 MID, 3 FWD; p_id = position * 10 + i."""
    rows = []
    k = 0
    for position, count in planner.SQUAD_SIZE.items():
        for i in range(count):
            p = position * 10 + i
            rows.append(
                {
                    "p_id": p,
                    "web_name": f"P{p}",
                    "p_position": position,
                    "team_id": k % 5 + 1,  # three from each of five clubs
                    "price": 50,
                    "sell_price": 50,
                    "xpts": (xpts or {}).get(p, 5.0 - i * 0.5),
                    "xappearances": 1.0 - (absent or {}).get(p, 0.0),
                }
            )
            k += 1
    return pd.DataFrame(rows)


def test_selling_price_keeps_half_the_profit():
    assert planner.selling_price(50, 50) == 50
    assert planner.selling_price(50, 53) == 51  # +0.3 -> +0.1 (rounded down)
    assert planner.selling_price(50, 54) == 52
    assert planner.selling_price(50, 47) == 47  # losses in full


def test_purchase_prices_skip_free_hit_transfers():
    transfers = [
        {"element_in": 1, "element_in_cost": 60, "event": 3, "time": "2026-08-30T10:00"},
        {"element_in": 1, "element_in_cost": 64, "event": 9, "time": "2026-10-30T10:00"},  # free hit
        {"element_in": 2, "element_in_cost": 45, "event": 5, "time": "2026-09-14T10:00"},
        {"element_in": 2, "element_in_cost": 47, "event": 8, "time": "2026-10-20T10:00"},
    ]
    paid = planner.purchase_prices([1, 2, 3], transfers, {1: 55, 2: 40, 3: 80}, free_hit_gameweeks=[9])
    assert paid == {1: 60, 2: 47, 3: 80}  # 3 was in the first squad


def test_free_transfers_bank_up_to_five_and_reset_after_a_hit():
    def history(transfers):
        return [{"event": gw, "event_transfers": t} for gw, t in enumerate(transfers, start=1)]

    assert planner.estimate_free_transfers(history([0]), []) == 1  # straight after GW1
    assert planner.estimate_free_transfers(history([0, 0, 0]), []) == 3
    assert planner.estimate_free_transfers(history([0] * 10), []) == 5
    assert planner.estimate_free_transfers(history([0, 0, 0, 1]), []) == 3
    assert planner.estimate_free_transfers(history([0, 0, 3]), []) == 1  # took a hit
    # Wildcard and Free Hit weeks keep what was saved.
    chips = [{"name": "wildcard", "event": 4}]
    assert planner.estimate_free_transfers(history([0, 0, 0, 12]), chips) == 3


def test_best_lineup_is_a_legal_formation_with_the_best_captain():
    squad = _squad({40: 12.0})
    lineup = planner.best_lineup(squad)
    assert len(lineup.starters) == 11 and len(lineup.bench) == 4
    assert planner.formation_problem(squad, lineup.starters) is None
    assert lineup.captain == 40
    assert squad.set_index("p_id").at[lineup.bench[0], "p_position"] == 1  # bench keeper first


@pytest.mark.parametrize(
    ("starters", "problem"),
    [
        ([10, 20, 21, 22, 30, 31, 32, 33, 34, 40, 41], None),
        ([10, 20, 21, 30, 31, 32, 33, 34, 40, 41, 42], "defenders"),
        ([10, 11, 20, 21, 22, 30, 31, 32, 33, 40, 41], "goalkeeper"),
        ([10, 20, 21, 22], "11 starters"),
    ],
)
def test_formation_problem(starters, problem):
    found = planner.formation_problem(_squad(), starters)
    assert found is None if problem is None else problem in found


def test_team_points_count_captain_vice_and_auto_subs():
    squad = _squad()
    lineup = planner.best_lineup(squad)
    eleven = squad.set_index("p_id").loc[lineup.starters, "xpts"].sum()
    sure = planner.team_points(squad, lineup)
    assert sure.starters == pytest.approx(eleven)
    assert sure.auto_subs == pytest.approx(0.0)  # everyone plays
    assert sure.captain == pytest.approx(squad.set_index("p_id").at[lineup.captain, "xpts"])

    # Captain certain to miss out: the vice's points are doubled instead.
    doubt = planner.team_points(_squad(xpts={lineup.captain: 0.0}, absent={lineup.captain: 1.0}), lineup)
    assert doubt.captain == pytest.approx(squad.set_index("p_id").at[lineup.vice, "xpts"])
    assert doubt.auto_subs > 0
    assert planner.team_points(squad, lineup, hits=4).total == pytest.approx(sure.total - 4)
    assert planner.team_points(squad, lineup, triple_captain=True).captain == pytest.approx(2 * sure.captain)


def test_hits():
    assert planner.hits_for(1, 1) == 0
    assert planner.hits_for(3, 1) == 8
    assert planner.hits_for(3, 1, "wildcard") == 0


def test_transfers_respect_position_budget_and_club_limit():
    plan = planner.Plan(_squad(), bank=5)
    cheap = pd.Series({"p_id": 99, "web_name": "New", "p_position": 3, "team_id": 7, "price": 55, "xpts": 9.0})
    assert planner.transfer_problem(plan, 30, cheap) is None
    assert "money" in planner.transfer_problem(plan, 30, cheap.copy().replace({55: 56}))
    assert "same position" in planner.transfer_problem(plan, 20, cheap)
    crowded = plan.squad.assign(team_id=[7, 7, 7] + list(range(1, 13)))
    assert "3 players" in planner.transfer_problem(planner.Plan(crowded, 5), 30, cheap)

    after = planner.apply_transfer(plan, 30, cheap)
    assert 99 in set(after.squad["p_id"]) and 30 not in set(after.squad["p_id"])
    assert after.bank == 0 and after.transfers == [(30, 99)]


def test_suggestions_find_the_upgrade():
    plan = planner.Plan(_squad(), bank=0)
    candidates = pd.DataFrame(
        [
            {"p_id": 98, "p_position": 4, "team_id": 7, "price": 50, "xpts": 9.0},  # affordable star
            {"p_id": 99, "p_position": 4, "team_id": 7, "price": 80, "xpts": 15.0},  # too expensive
        ]
    )
    suggestions = planner.suggest_transfers(plan, candidates)
    assert set(suggestions["in_id"]) == {98}
    # Best to sell the weakest forward (42), who'd be on the bench anyway.
    assert int(suggestions.iloc[0]["out_id"]) == 42
    assert suggestions.iloc[0]["gain"] > 0
