"""Next-gameweek planning for the My Team page (pure logic, no Streamlit).

Given a manager's squad and every player's projection for the next
gameweek, this works out:

* what each player in the squad sells for (FPL's rule: half the profit,
  rounded down to £0.1m) and how much is in the bank;
* how many free transfers the manager most likely has (FPL doesn't publish
  it without logging in, so it's rebuilt from their gameweek history);
* the best starting eleven, captain and vice-captain, and the team's
  expected points including captaincy, likely auto-subs and hits;
* the single transfers that would add the most expected points.

Prices are in tenths of £1m (FPL's own units) throughout.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from itertools import product

import pandas as pd

SQUAD_SIZE = {1: 2, 2: 5, 3: 5, 4: 3}
STARTERS = {1: (1, 1), 2: (3, 5), 3: (2, 5), 4: (1, 3)}  # (min, max) in the eleven
MAX_PER_CLUB = 3
HIT_COST = 4
MAX_FREE_TRANSFERS = 5
NO_HIT_CHIPS = {"wildcard", "freehit"}  # transfers that gameweek are free

# The formations FPL allows: (defenders, midfielders, forwards), with one keeper.
FORMATIONS = [(d, m, f) for d, m, f in product(range(3, 6), range(2, 6), range(1, 4)) if d + m + f == 10]


# ---------------------------------------------------------------------------
# Money and free transfers
# ---------------------------------------------------------------------------


def selling_price(purchase: int, now: int) -> int:
    """What FPL pays for a player: half of any rise since he was bought
    (rounded down to £0.1m); any fall in full."""
    if now <= purchase:
        return now
    return purchase + (now - purchase) // 2


def purchase_prices(
    squad: Iterable[int],
    transfers: Sequence[Mapping],
    start_prices: Mapping[int, int],
    free_hit_gameweeks: Iterable[int] = (),
) -> dict[int, int]:
    """What the manager paid for each squad player: the cost of the latest
    transfer that brought him in (a Free Hit's transfers don't count: that
    squad is handed back after the gameweek), otherwise his price at the
    start of the season (he was in the first squad).

    ``transfers`` are FPL's ``entry/<id>/transfers`` rows (element_in,
    element_in_cost, event, time).
    """
    free_hits = set(free_hit_gameweeks)
    latest: dict[int, tuple[str, int]] = {}
    for transfer in transfers:
        if transfer.get("event") in free_hits:
            continue
        player, when = int(transfer["element_in"]), str(transfer.get("time") or "")
        if player not in latest or when > latest[player][0]:
            latest[player] = (when, int(transfer["element_in_cost"]))
    return {int(p): latest[int(p)][1] if int(p) in latest else int(start_prices.get(int(p), 0)) for p in squad}


def estimate_free_transfers(history: Sequence[Mapping], chips: Sequence[Mapping]) -> int:
    """Free transfers for the coming gameweek, rebuilt from the manager's
    gameweek history (FPL's ``entry/<id>/history`` ``current`` rows, with
    event and event_transfers) and chips played.

    One is added each gameweek, up to five. Transfers beyond those available
    cost a hit and leave none saved. A Wildcard or Free Hit gameweek's
    transfers are free and keep the saved ones as they were. The first
    gameweek's squad is built for free, and gives one for the next.
    """
    chip_by_gw = {int(chip["event"]): chip.get("name") for chip in chips}
    rows = sorted(history, key=lambda row: int(row["event"]))
    if not rows:
        return 1
    free = 0
    for i, row in enumerate(rows):
        gw = int(row["event"])
        if i == 0:
            free = 1  # the starting squad, then one for the next gameweek
            continue
        if chip_by_gw.get(gw) in NO_HIT_CHIPS:
            continue
        free = min(MAX_FREE_TRANSFERS, max(free - int(row.get("event_transfers") or 0), 0) + 1)
    return free


# ---------------------------------------------------------------------------
# Picking the team
# ---------------------------------------------------------------------------


@dataclass
class Lineup:
    starters: list[int]
    bench: list[int]  # keeper first, then outfielders in substitution order
    captain: int
    vice: int


def best_lineup(squad: pd.DataFrame) -> Lineup:
    """The eleven with the most expected points in a legal formation, the
    two best as captain and vice-captain, and the bench (keeper first, then
    the rest best first, the order FPL brings them on in).

    ``squad`` needs p_id, p_position and xpts (15 rows).
    """
    by_position = {
        position: group.sort_values("xpts", ascending=False)["p_id"].astype(int).tolist()
        for position, group in squad.groupby("p_position")
    }
    xpts = dict(zip(squad["p_id"].astype(int), squad["xpts"].astype(float), strict=True))
    best: tuple[float, list[int]] | None = None
    for d, m, f in FORMATIONS:
        picks = {1: 1, 2: d, 3: m, 4: f}
        if any(len(by_position.get(pos, [])) < n for pos, n in picks.items()):
            continue
        starters = [p for pos, n in picks.items() for p in by_position[pos][:n]]
        total = sum(xpts[p] for p in starters)
        if best is None or total > best[0] + 1e-12:
            best = (total, starters)
    if best is None:
        raise ValueError("The squad can't make a legal eleven")
    starters = best[1]
    return Lineup(starters, bench_order(squad, starters), *_captains(starters, xpts))


def _captains(starters: Sequence[int], xpts: Mapping[int, float]) -> tuple[int, int]:
    ranked = sorted(starters, key=lambda p: xpts[p], reverse=True)
    return ranked[0], ranked[1]


def bench_order(squad: pd.DataFrame, starters: Iterable[int]) -> list[int]:
    """The players not in ``starters``: keeper first, then best first."""
    chosen = set(starters)
    bench = squad[~squad["p_id"].astype(int).isin(chosen)]
    keepers = bench[bench["p_position"] == 1].sort_values("xpts", ascending=False)
    outfield = bench[bench["p_position"] != 1].sort_values("xpts", ascending=False)
    return [int(p) for p in keepers["p_id"]] + [int(p) for p in outfield["p_id"]]


def formation_problem(squad: pd.DataFrame, starters: Iterable[int]) -> str | None:
    """Why ``starters`` isn't a legal eleven, or None if it is."""
    chosen = squad[squad["p_id"].astype(int).isin(set(starters))]
    if len(chosen) != 11:
        return f"Pick 11 starters (you have {len(chosen)})."
    counts = chosen["p_position"].value_counts()
    names = {1: "goalkeeper", 2: "defenders", 3: "midfielders", 4: "forwards"}
    for position, (low, high) in STARTERS.items():
        n = int(counts.get(position, 0))
        if not low <= n <= high:
            need = f"exactly {low}" if low == high else f"{low}-{high}"
            return f"The eleven needs {need} {names[position]} (you have {n})."
    return None


# ---------------------------------------------------------------------------
# Expected points
# ---------------------------------------------------------------------------


def _absent(appearances: float) -> float:
    """Chance he doesn't play at all (a double gameweek's expected
    appearances can pass 1)."""
    return min(max(1.0 - float(appearances), 0.0), 1.0)


def _at_least(probabilities: Sequence[float], k: int) -> float:
    """Chance at least ``k`` of these independent events happen."""
    dist = [1.0]
    for p in probabilities:
        nxt = [0.0] * (len(dist) + 1)
        for i, q in enumerate(dist):
            nxt[i] += q * (1 - p)
            nxt[i + 1] += q * p
        dist = nxt
    return float(sum(dist[k:]))


@dataclass
class TeamPoints:
    starters: float
    captain: float  # the captain's extra (or the vice's, if he doesn't play)
    auto_subs: float
    hits: int

    @property
    def total(self) -> float:
        return self.starters + self.captain + self.auto_subs - self.hits


def team_points(
    squad: pd.DataFrame, lineup: Lineup, hits: int = 0, triple_captain: bool = False, bench_boost: bool = False
) -> TeamPoints:
    """Expected points for ``lineup``: the eleven, the captain's extra share
    (the vice-captain's when the captain doesn't play) and the bench players
    likely to come on for starters who don't play (with Bench Boost, the
    whole bench instead).

    ``squad`` needs p_id, p_position, xpts and xappearances. Auto-subs
    are counted simply: the bench keeper replaces an absent keeper, and the
    k-th outfielder on the bench comes on when at least k outfield starters
    are absent (formation limits aside).
    """
    rows = squad.set_index(squad["p_id"].astype(int))
    xpts, absent = rows["xpts"].astype(float), rows["xappearances"].map(_absent)
    starters = sum(xpts[p] for p in lineup.starters)
    extra = 2.0 if triple_captain else 1.0
    captain = extra * (xpts[lineup.captain] + absent[lineup.captain] * xpts[lineup.vice])

    if bench_boost:
        return TeamPoints(starters, captain, sum(xpts[p] for p in lineup.bench), hits)
    keeper = next(p for p in lineup.starters if rows.at[p, "p_position"] == 1)
    outfield_absent = [absent[p] for p in lineup.starters if p != keeper]
    bench_keepers = [p for p in lineup.bench if rows.at[p, "p_position"] == 1]
    bench_outfield = [p for p in lineup.bench if rows.at[p, "p_position"] != 1]
    subs = sum(absent[keeper] * xpts[p] for p in bench_keepers[:1])
    subs += sum(_at_least(outfield_absent, k) * xpts[p] for k, p in enumerate(bench_outfield, start=1))
    return TeamPoints(starters, captain, subs, hits)


def hits_for(transfers: int, free_transfers: int, chip: str | None = None) -> int:
    """Points lost to transfers beyond the free ones (none on a Wildcard or Free Hit)."""
    if chip in NO_HIT_CHIPS:
        return 0
    return HIT_COST * max(transfers - free_transfers, 0)


# ---------------------------------------------------------------------------
# Transfers
# ---------------------------------------------------------------------------


@dataclass
class Plan:
    """A squad after some transfers, with the money left."""

    squad: pd.DataFrame  # p_id, p_position, team_id, price, sell_price, xpts, xappearances, ...
    bank: int
    transfers: list[tuple[int, int]] = field(default_factory=list)  # (out, in)


def transfer_problem(plan: Plan, out_id: int, incoming: pd.Series) -> str | None:
    """Why ``incoming`` can't replace ``out_id``, or None if he can."""
    squad = plan.squad.set_index(plan.squad["p_id"].astype(int))
    if out_id not in squad.index:
        return "That player isn't in the squad."
    if int(incoming["p_id"]) in squad.index:
        return f"{incoming.get('web_name', 'He')} is already in the squad."
    leaving = squad.loc[out_id]
    if int(incoming["p_position"]) != int(leaving["p_position"]):
        return "A transfer has to swap players in the same position."
    budget = plan.bank + int(leaving["sell_price"])
    if int(incoming["price"]) > budget:
        return f"Not enough money: £{incoming['price'] / 10:.1f}m with £{budget / 10:.1f}m available."
    club = int(incoming["team_id"])
    others = squad[squad.index != out_id]
    if int((others["team_id"] == club).sum()) >= MAX_PER_CLUB:
        return f"No more than {MAX_PER_CLUB} players from one club."
    return None


def apply_transfer(plan: Plan, out_id: int, incoming: pd.Series) -> Plan:
    """``plan`` with ``out_id`` sold and ``incoming`` bought (at his current
    price, which is also what he'd sell for straight away)."""
    problem = transfer_problem(plan, out_id, incoming)
    if problem:
        raise ValueError(problem)
    squad = plan.squad
    leaving = squad[squad["p_id"].astype(int) == out_id].iloc[0]
    row = {column: incoming.get(column) for column in squad.columns}
    row["sell_price"] = int(incoming["price"])
    new_squad = pd.concat(
        [
            squad[squad["p_id"].astype(int) != out_id],
            pd.DataFrame([row]).astype(squad.dtypes.to_dict(), errors="ignore"),
        ],
        ignore_index=True,
    )
    bank = plan.bank + int(leaving["sell_price"]) - int(incoming["price"])
    return Plan(new_squad, bank, [*plan.transfers, (out_id, int(incoming["p_id"]))])


def _fast_best_total(positions: Sequence[int], xpts: Sequence[float]) -> float:
    """best_lineup's eleven total, without pandas (for scoring many squads)."""
    by_position: dict[int, list[float]] = {1: [], 2: [], 3: [], 4: []}
    for position, value in zip(positions, xpts, strict=True):
        by_position[int(position)].append(float(value))
    for values in by_position.values():
        values.sort(reverse=True)
    best = float("-inf")
    for d, m, f in FORMATIONS:
        picks = {1: 1, 2: d, 3: m, 4: f}
        if any(len(by_position[pos]) < n for pos, n in picks.items()):
            continue
        best = max(best, sum(sum(by_position[pos][:n]) for pos, n in picks.items()))
    return best


def _squad_value(positions: Sequence[int], xpts: Sequence[float]) -> float:
    """The eleven's points plus the captain's: what a transfer is judged on."""
    eleven = _fast_best_total(positions, xpts)
    return eleven + max(xpts)  # the best player is in the eleven, as captain


def suggest_transfers(plan: Plan, candidates: pd.DataFrame, limit: int = 5, per_out: int = 2) -> pd.DataFrame:
    """The single transfers that add the most expected points next gameweek
    (best eleven plus captain, before any hit), within budget and the club
    limit. ``candidates`` are the players who could come in (p_id,
    p_position, team_id, price, xpts, plus anything to show).

    Returns out_id, in_id and gain, best first, at most ``per_out``
    suggestions selling the same player.
    """
    squad = plan.squad.reset_index(drop=True)
    ids = squad["p_id"].astype(int).tolist()
    positions = squad["p_position"].astype(int).tolist()
    xpts = squad["xpts"].astype(float).tolist()
    clubs = squad["team_id"].astype(int).tolist()
    base = _squad_value(positions, xpts)
    owned = set(ids)
    pool = candidates[~candidates["p_id"].astype(int).isin(owned)]

    rows = []
    for i, out_id in enumerate(ids):
        budget = plan.bank + int(squad.at[i, "sell_price"])
        club_counts: dict[int, int] = {}
        for j, club in enumerate(clubs):
            if j != i:
                club_counts[club] = club_counts.get(club, 0) + 1
        options = pool[(pool["p_position"].astype(int) == positions[i]) & (pool["price"].astype(int) <= budget)]
        full = {club for club, n in club_counts.items() if n >= MAX_PER_CLUB}
        options = options[~options["team_id"].astype(int).isin(full)]
        found = []
        for _, incoming in options.sort_values("xpts", ascending=False).head(25).iterrows():
            trial = list(xpts)
            trial[i] = float(incoming["xpts"])
            gain = _squad_value(positions, trial) - base
            if gain > 0.05:
                found.append({"out_id": out_id, "in_id": int(incoming["p_id"]), "gain": gain})
        rows.extend(sorted(found, key=lambda r: r["gain"], reverse=True)[:per_out])
    if not rows:
        return pd.DataFrame(columns=["out_id", "in_id", "gain"])
    return pd.DataFrame(rows).sort_values("gain", ascending=False).head(limit).reset_index(drop=True)
