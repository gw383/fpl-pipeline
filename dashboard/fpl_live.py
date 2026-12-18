"""A manager's team as FPL has it right now, for planning the next
gameweek on the My Team page: the squad they own (a Free Hit's squad is
handed back after its gameweek, so it's skipped), the bank, their gameweek
history and chips (for free transfers) and every transfer (for what each
player was bought for, and so sells for).

Fetched straight from FPL's public API (a few requests, cached for a few
minutes), so it's as fresh as FPL is, not as the last pipeline run.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "extraction"))
from common import fetch_json  # noqa: E402

REFRESH_SECONDS = 600


@dataclass(frozen=True)
class ManagerTeam:
    gameweek: int  # the gameweek whose squad this is
    squad: list[int]  # FPL player IDs, in FPL's squad order
    bank: int  # tenths of £1m
    history: list[dict]
    chips: list[dict]
    transfers: list[dict]

    @property
    def free_hit_gameweeks(self) -> list[int]:
        return [int(chip["event"]) for chip in self.chips if chip.get("name") == "freehit"]


@st.cache_data(ttl=REFRESH_SECONDS, show_spinner="Fetching the team from FPL...")
def fetch_manager_team(entry_id: int) -> ManagerTeam:
    """The squad the manager takes into the next gameweek (before any
    transfers they've made since the last deadline, which FPL keeps private).
    Raises on network/API errors."""
    history = fetch_json(f"entry/{entry_id}/history")
    rows = sorted(history.get("current", []), key=lambda row: int(row["event"]))
    if not rows:
        raise LookupError("This manager has no team yet.")
    free_hits = {int(chip["event"]) for chip in history.get("chips", []) if chip.get("name") == "freehit"}
    # After a Free Hit the squad (and bank) go back to the gameweek before.
    owned = [row for row in rows if int(row["event"]) not in free_hits] or rows
    latest = owned[-1]
    gameweek = int(latest["event"])
    picks = fetch_json(f"entry/{entry_id}/event/{gameweek}/picks")
    squad = [int(pick["element"]) for pick in sorted(picks["picks"], key=lambda pick: pick["position"])]
    return ManagerTeam(
        gameweek=gameweek,
        squad=squad,
        bank=int(latest.get("bank") or 0),
        history=rows,
        chips=list(history.get("chips", [])),
        transfers=list(fetch_json(f"entry/{entry_id}/transfers")),
    )
