"""Ingest team sheets from the Premier League's own match API.

FPL's live data says how many minutes a player played, but not why he played
none: on the bench unused (fit, not picked) looks the same as out injured.
The Premier League's match API publishes every team sheet -- the starting
eleven and the named substitutes -- so the two can be told apart. The
projection model uses it so that games a regular starter missed because he
wasn't in the squad at all (injured, ill, suspended) don't count as him
being dropped.

Player and team IDs are the same Opta codes FPL exposes as ``code``, as for
the goal events (pl_events.py), and matchweeks are loaded incrementally the
same way.
"""

from __future__ import annotations

import logging
from typing import Any

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Engine

from common import RAW_SCHEMA, determine_gameweeks_to_fetch, fetch_url_json, replace_partition, table_exists, utc_now
from config import CURRENT_SEASON
from pl_events import PL_API_BASE_URL, PL_COMPETITION_ID, PL_HEADERS, pl_season_id

logger = logging.getLogger(__name__)

TABLE_NAME = "raw_pl_lineups"
TABLE_DDL = """
    match_id NVARCHAR(20), event_id BIGINT, home_team_code BIGINT, away_team_code BIGINT,
    team_code BIGINT, player_code BIGINT, role NVARCHAR(10), season NVARCHAR(20),
    load_timestamp NVARCHAR(64)
"""

Row = dict[str, Any]

MATCHES_PER_MATCHWEEK = 10


def _code(value: Any) -> int | None:
    return int(value) if value not in (None, "") else None


def parse_lineups(match_id: Any, lineups: dict[str, Any], matchweek: int) -> list[Row]:
    """One row per player named in a match's team sheets: ``role`` is
    "start" for the starting eleven and "bench" for a named substitute.

    The API's ``formation.lineup`` lists the eleven by line and
    ``formation.subs`` the bench, both as player codes.
    """
    home, away = lineups.get("home_team") or {}, lineups.get("away_team") or {}
    home_code, away_code = _code(home.get("teamId")), _code(away.get("teamId"))
    rows = []
    for team in (home, away):
        formation = team.get("formation") or {}
        named = [(code, "start") for line in formation.get("lineup") or [] for code in line]
        named += [(code, "bench") for code in formation.get("subs") or []]
        for code, role in named:
            rows.append(
                {
                    "match_id": str(match_id),
                    "event_id": matchweek,
                    "home_team_code": home_code,
                    "away_team_code": away_code,
                    "team_code": _code(team.get("teamId")),
                    "player_code": _code(code),
                    "role": role,
                }
            )
    return rows


def fetch_matchweek_lineups(matchweek: int, season_id: int) -> list[Row]:
    """Team sheets for a matchweek's finished matches."""
    matches = fetch_url_json(
        f"{PL_API_BASE_URL}/v1/competitions/{PL_COMPETITION_ID}/seasons/{season_id}/matchweeks/{matchweek}/matches?_limit=40",
        PL_HEADERS,
    ).get("data", [])
    rows: list[Row] = []
    for match in matches:
        if match.get("period") != "FullTime":
            continue
        lineups = fetch_url_json(f"{PL_API_BASE_URL}/v3/matches/{match['matchId']}/lineups", PL_HEADERS)
        rows.extend(parse_lineups(match["matchId"], lineups, matchweek))
    return rows


def ensure_lineups_table(engine: Engine) -> None:
    """Create the (empty) raw table so dbt can build on it before the first load."""
    with engine.begin() as conn:
        if not table_exists(conn, TABLE_NAME):
            conn.execute(text(f"CREATE TABLE {RAW_SCHEMA}.{TABLE_NAME} ({TABLE_DDL})"))


def incomplete_matchweeks(engine: Engine, gameweeks: list[int], season: str) -> list[int]:
    """Matchweeks among ``gameweeks`` with fewer than all ten matches' team
    sheets loaded -- e.g. one match was postponed and is played weeks later
    under its original matchweek number, after that matchweek has settled."""
    with engine.connect() as conn:
        if not table_exists(conn, TABLE_NAME):
            return list(gameweeks)
        counts = dict(
            conn.execute(
                text(
                    f"SELECT event_id, COUNT(DISTINCT match_id) FROM {RAW_SCHEMA}.{TABLE_NAME} "
                    "WHERE season = :season GROUP BY event_id"
                ),
                {"season": season},
            ).fetchall()
        )
    return [gw for gw in gameweeks if counts.get(gw, 0) < MATCHES_PER_MATCHWEEK]


def ingest_pl_lineups(engine: Engine, gameweeks: list[int], refetch_all: bool = False) -> None:
    """Load team sheets for whichever matchweeks still need it (dbt maps
    each match to its FPL fixture by the two teams, so a rearranged match
    lands in the gameweek FPL played it in)."""
    ensure_lineups_table(engine)
    if refetch_all:
        to_fetch = list(gameweeks)
    else:
        unsettled = set(determine_gameweeks_to_fetch(engine, gameweeks, CURRENT_SEASON, TABLE_NAME))
        incomplete = set(incomplete_matchweeks(engine, gameweeks, CURRENT_SEASON))
        to_fetch = sorted(unsettled | incomplete)
    if not to_fetch:
        logger.info("PL team sheets: every matchweek is already up to date")
        return

    season_id = pl_season_id(CURRENT_SEASON)
    logger.info("PL team sheets: fetching %s matchweek(s)", len(to_fetch))
    for matchweek in to_fetch:
        rows = fetch_matchweek_lineups(matchweek, season_id)
        if not rows:
            logger.info("PL team sheets: no finished matches in matchweek %s yet", matchweek)
            continue
        df = pd.DataFrame(rows).assign(season=CURRENT_SEASON, load_timestamp=utc_now())
        with engine.begin() as conn:
            replace_partition(conn, df, TABLE_NAME, CURRENT_SEASON, matchweek)
