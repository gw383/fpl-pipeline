"""The My Team page's planner for the next gameweek: start from the squad
the manager owns, try transfers, pick the eleven and captain, and see the
expected points it all comes to (planner.py does the sums)."""

from __future__ import annotations

import pandas as pd
import streamlit as st

import planner
from components.card import card
from components.metric_card import metric_row
from components.pitch import pitch_html, squad_card
from fpl_live import fetch_manager_team
from queries.projections import get_fixture_labels, get_gameweek_projection, get_player_directory
from theme import BORDER, STATUS_CRITICAL, STATUS_GOOD, TEXT_MUTED, card_title_html, section_header_html

CHIPS = {
    "None": None,
    "Wildcard": "wildcard",
    "Free Hit": "freehit",
    "Triple Captain": "3xc",
    "Bench Boost": "bboost",
}
POSITION_SHORT = {1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}


def _money(tenths: float) -> str:
    return f"£{tenths / 10:.1f}m"


def _next_gameweek_pool() -> tuple[int | None, pd.DataFrame]:
    """Every player with his projection for the next gameweek (0 for a
    blank), fixture label and price in tenths of £1m."""
    gameweeks = get_gameweek_projection()
    directory = get_player_directory()
    if gameweeks.empty or directory.empty:
        return None, pd.DataFrame()
    upcoming = gameweeks[gameweeks["gw_index"] == 0]
    next_gw = int(upcoming["gw"].iloc[0]) if not upcoming.empty else int(gameweeks["gw"].min())
    stats = upcoming[["p_id", "xpts", "xappearances", "start_prob", "xmins"]]
    pool = directory.merge(stats, on="p_id", how="left").fillna(
        {"xpts": 0.0, "xappearances": 0.0, "start_prob": 0.0, "xmins": 0.0}
    )
    pool = pool.merge(get_fixture_labels(next_gw), on="team_id", how="left")
    pool["fixture"] = pool["fixture"].fillna("No match")
    return next_gw, pool.astype({"p_id": "int64", "p_position": "int64", "team_id": "int64", "price": "int64"})


def _base_plan(entry_id: int, pool: pd.DataFrame, saved_squad: list[int], saved_bank: int):
    """The squad as FPL has it (falls back to the saved copy), selling
    prices, bank and estimated free transfers. Returns (plan, free
    transfers, note)."""
    note = ""
    try:
        team = fetch_manager_team(entry_id)
        squad_ids, bank = team.squad, team.bank
        paid = planner.purchase_prices(
            squad_ids, team.transfers, dict(zip(pool["p_id"], pool["start_price"])), team.free_hit_gameweeks
        )
        free = planner.estimate_free_transfers(team.history, team.chips)
    except Exception as exc:  # FPL down or rate-limiting: plan from the saved squad
        squad_ids, bank, paid, free = saved_squad, saved_bank, {}, 1
        note = (
            f"Couldn't reach FPL just now ({exc}), so this uses the squad saved at the last refresh, with "
            "current prices as selling prices."
        )
    squad = pool[pool["p_id"].isin(squad_ids)].copy()
    missing = set(squad_ids) - set(squad["p_id"])
    if missing:
        note += f" {len(missing)} player(s) in the squad aren't in the data yet and are left out."
    squad["sell_price"] = [
        planner.selling_price(paid.get(p, now), now) for p, now in zip(squad["p_id"], squad["price"])
    ]
    return planner.Plan(squad.reset_index(drop=True), int(bank)), free, note.strip()


def _replay(base: planner.Plan, pool: pd.DataFrame, transfers: list[tuple[int, int]]) -> tuple[planner.Plan, list]:
    """``base`` with ``transfers`` made in order; any that no longer work
    (e.g. the prices changed) are dropped and returned."""
    plan, dropped = base, []
    by_id = pool.set_index("p_id", drop=False)
    for out_id, in_id in transfers:
        try:
            plan = planner.apply_transfer(plan, out_id, by_id.loc[in_id])
        except (KeyError, ValueError):
            dropped.append((out_id, in_id))
    return plan, dropped


def _label(row: pd.Series, with_price: bool = True) -> str:
    price = f" · {_money(row['price'])}" if with_price else ""
    flag = " ⚠" if row.get("p_status") not in (None, "a") and pd.notna(row.get("p_status")) else ""
    return f"{row['web_name']} ({row['team_short_name']}){price} · {row['xpts']:.1f} xP{flag}"


def render(entry_id: int, saved_squad: list[int], saved_bank: int) -> None:
    next_gw, pool = _next_gameweek_pool()
    if next_gw is None:
        st.info("Planning needs the latest model run, which hasn't reached the dashboard yet.")
        return

    st.html(
        section_header_html(
            f"Plan gameweek {next_gw}",
            "Your squad as FPL has it after the last deadline. Try transfers, choose your team and captain, "
            "and see the points the model expects. Nothing here changes your actual team.",
        )
    )
    base, estimated_free, note = _base_plan(entry_id, pool, saved_squad, saved_bank)
    if note:
        st.caption(note)
    if len(base.squad) != 15:
        st.warning("Couldn't build the full 15-man squad, so planning isn't available for this team right now.")
        return

    key = f"plan-{entry_id}-{next_gw}"
    state = st.session_state.setdefault(key, {"transfers": []})
    plan, dropped = _replay(base, pool, state["transfers"])
    if dropped:
        state["transfers"] = [t for t in state["transfers"] if t not in dropped]
        st.warning(f"{len(dropped)} planned transfer(s) no longer work (prices may have changed) and were removed.")

    # --- Settings ---------------------------------------------------------
    s1, s2, s3 = st.columns([1, 1, 1.4], vertical_alignment="bottom")
    free = s1.number_input(
        "Free transfers",
        min_value=0,
        max_value=planner.MAX_FREE_TRANSFERS,
        value=estimated_free,
        key=f"{key}-free",
        help="Worked out from your gameweek history (FPL only shows it when you're logged in): one a week, up to "
        "five, and Wildcard/Free Hit weeks keep the ones saved. Change it if it's wrong.",
    )
    chip = CHIPS[s2.selectbox("Chip", list(CHIPS), key=f"{key}-chip")]
    manual = s3.toggle(
        "Pick my own team",
        key=f"{key}-manual",
        help="Off: the eleven, captain and vice with the most expected points.",
    )

    # --- Lineup -----------------------------------------------------------
    squad = plan.squad
    best = planner.best_lineup(squad)
    lineup = best
    if manual:
        lineup = _manual_lineup(key, squad, best)

    hits = planner.hits_for(len(plan.transfers), free, chip)
    points = planner.team_points(squad, lineup, hits, chip == "3xc", chip == "bboost")
    baseline = planner.team_points(base.squad, planner.best_lineup(base.squad))

    metric_row(
        [
            (f"GW{next_gw} expected", f"{points.total:.1f}"),
            ("vs no transfers", f"{points.total - baseline.total:+.1f}"),
            ("Transfers", f"{len(plan.transfers)}" + (f" (-{hits})" if hits else "")),
            ("Free transfers left", max(free - len(plan.transfers), 0) if chip not in planner.NO_HIT_CHIPS else "-"),
            ("In the bank", _money(plan.bank)),
            ("Squad value", _money(int(squad["sell_price"].sum()) + plan.bank)),
        ],
        key=f"{key}-metrics",
    )
    st.caption(
        f"Expected points: the eleven {points.starters:.1f}, captaincy {points.captain:+.1f}, "
        + (f"bench {points.auto_subs:+.1f}" if chip == "bboost" else f"likely auto-subs {points.auto_subs:+.1f}")
        + (f", hits -{hits}" if hits else "")
        + ". The bench counts for when a starter doesn't play; the vice-captain for when the captain doesn't."
    )
    st.html('<div style="height:12px;"></div>')

    pitch_col, transfer_col = st.columns([1.6, 1], gap="large")
    with pitch_col, card(f"{key}-pitch"):
        _pitch(squad, lineup, next_gw)
    with transfer_col, card(f"{key}-transfers"):
        _transfer_panel(key, state, base, plan, pool, free, chip)

    with card(f"{key}-table"):
        st.html(card_title_html("Squad", f"Gameweek {next_gw}, best first within each position"))
        _squad_table(squad, lineup)


def _manual_lineup(key: str, squad: pd.DataFrame, best: planner.Lineup) -> planner.Lineup:
    """The eleven ticked in the table and the captain/vice chosen; the best
    lineup when what's picked isn't legal."""
    names = dict(zip(squad["p_id"], squad["web_name"]))
    # Starting points: the best eleven, or what was picked before (for the
    # players still in the squad).
    picked_key = f"{key}-starters"
    previous = [p for p in st.session_state.get(picked_key, best.starters) if p in names]
    editor = squad.assign(start=squad["p_id"].isin(previous), pos=squad["p_position"].map(POSITION_SHORT))
    editor = editor.sort_values(["p_position", "xpts"], ascending=[True, False])
    edited = st.data_editor(
        editor[["p_id", "start", "pos", "web_name", "fixture", "xpts"]],
        hide_index=True,
        disabled=["pos", "web_name", "fixture", "xpts"],
        column_config={
            "p_id": None,
            "start": st.column_config.CheckboxColumn("Start", width="small"),
            "pos": st.column_config.TextColumn("Pos", width="small"),
            "web_name": "Player",
            "fixture": "Fixture",
            "xpts": st.column_config.NumberColumn("xP", format="%.1f"),
        },
        key=f"{key}-editor",
        width="stretch",
    )
    starters = [int(p) for p in edited.loc[edited["start"], "p_id"]]
    st.session_state[picked_key] = starters
    problem = planner.formation_problem(squad, starters)
    if problem:
        st.warning(f"{problem} Showing the best team until then.")
        return best
    ranked = sorted(starters, key=lambda p: -float(squad.loc[squad["p_id"] == p, "xpts"].iloc[0]))
    c1, c2 = st.columns(2)
    captain = c1.selectbox("Captain", ranked, format_func=names.get, key=f"{key}-captain")
    vice_options = [p for p in ranked if p != captain]
    vice = c2.selectbox("Vice-captain", vice_options, format_func=names.get, key=f"{key}-vice")
    return planner.Lineup(starters, planner.bench_order(squad, starters), int(captain), int(vice))


def _pitch(squad: pd.DataFrame, lineup: planner.Lineup, next_gw: int) -> None:
    st.html(card_title_html(f"GW{next_gw} team", "Expected points next gameweek. Captain C, vice-captain VC."))
    shown = squad.assign(
        is_captain=squad["p_id"] == lineup.captain,
        is_vice_captain=squad["p_id"] == lineup.vice,
        multiplier=1,
        xpts_next_gw=squad["xpts"],
        team_short_name=squad["fixture"],
    )
    shown.loc[shown["is_captain"], "xpts_next_gw"] *= 2
    starters = shown[shown["p_id"].isin(lineup.starters)]
    st.html(pitch_html(starters, squad_card, height=500))
    bench = shown.set_index("p_id").loc[lineup.bench].reset_index()
    bench_html = "".join(f'<div style="flex:1;min-width:0;">{squad_card(row)}</div>' for _, row in bench.iterrows())
    st.html(
        f'<div style="font-size:12px;font-weight:700;letter-spacing:0.06em;color:{TEXT_MUTED};margin:12px 0 6px 0;">'
        f'BENCH</div><div style="display:flex;gap:6px;justify-content:space-evenly;">{bench_html}</div>'
    )


def _transfer_panel(key, state, base, plan, pool, free, chip) -> None:
    st.html(card_title_html("Transfers", "Sell a player, then pick who comes in."))
    squad = plan.squad.sort_values(["p_position", "xpts"], ascending=[True, False])
    out_labels = {
        int(row["p_id"]): f"{_label(row, with_price=False)} · sells {_money(int(row['sell_price']))}"
        for _, row in squad.iterrows()
    }
    out_id = st.selectbox("Out", list(out_labels), format_func=out_labels.get, key=f"{key}-out")
    leaving = squad.set_index("p_id").loc[out_id]
    budget = plan.bank + int(leaving["sell_price"])
    options = pool[(pool["p_position"] == int(leaving["p_position"])) & ~pool["p_id"].isin(squad["p_id"])]
    allowed = options[
        options.apply(lambda row: planner.transfer_problem(plan, int(out_id), row) is None, axis=1)
    ].sort_values("xpts", ascending=False)
    st.caption(f"Up to {_money(budget)} to spend on a {POSITION_SHORT[int(leaving['p_position'])]}.")
    if allowed.empty:
        st.caption("Nobody affordable fits (budget and three-per-club limit).")
    else:
        by_id = allowed.set_index("p_id", drop=False)
        in_id = st.selectbox(
            "In", allowed["p_id"].tolist(), format_func=lambda p: _label(by_id.loc[p]), key=f"{key}-in"
        )
        gain = float(by_id.at[in_id, "xpts"]) - float(leaving["xpts"])
        st.caption(f"{gain:+.1f} xP on the swap itself, before any change to the eleven or captain.")
        if st.button("Make transfer", type="primary", key=f"{key}-make", width="stretch"):
            state["transfers"].append((int(out_id), int(in_id)))
            st.rerun()

    names = pool.set_index("p_id")["web_name"]
    if plan.transfers:
        st.html(f'<div style="font-size:12px;font-weight:700;color:{TEXT_MUTED};margin-top:10px;">PLANNED</div>')
        for i, (gone, came) in enumerate(plan.transfers):
            c1, c2 = st.columns([4, 1], vertical_alignment="center")
            c1.html(
                f'<div style="font-size:13px;"><span style="color:{STATUS_CRITICAL};">&#9660; {names[gone]}</span>'
                f' &rarr; <span style="color:{STATUS_GOOD};font-weight:700;">&#9650; {names[came]}</span></div>'
            )
            if c2.button("Undo", key=f"{key}-undo-{i}"):
                state["transfers"].pop(i)
                st.rerun()
        if st.button("Reset all transfers", key=f"{key}-reset", width="stretch"):
            state["transfers"] = []
            st.rerun()

    st.html(
        f'<div style="font-size:12px;font-weight:700;color:{TEXT_MUTED};margin-top:14px;'
        f'border-top:1px solid {BORDER};padding-top:10px;">SUGGESTED</div>'
    )
    suggestions = planner.suggest_transfers(plan, pool)
    hit_next = planner.hits_for(len(plan.transfers) + 1, free, chip) - planner.hits_for(len(plan.transfers), free, chip)
    if suggestions.empty:
        st.caption("No single transfer adds expected points next gameweek.")
    for i, row in suggestions.iterrows():
        c1, c2 = st.columns([4, 1], vertical_alignment="center")
        net = row["gain"] - hit_next
        c1.html(
            f'<div style="font-size:13px;">{names[row["out_id"]]} &rarr; <b>{names[row["in_id"]]}</b> '
            f'<span style="color:{STATUS_GOOD if net > 0 else TEXT_MUTED};">{row["gain"]:+.1f} xP'
            + (f" ({net:+.1f} after the -{hit_next} hit)" if hit_next else "")
            + "</span></div>"
        )
        if c2.button("Make", key=f"{key}-suggest-{i}"):
            state["transfers"].append((int(row["out_id"]), int(row["in_id"])))
            st.rerun()
    st.caption("Counts the best eleven and captain for next gameweek only.")


def _squad_table(squad: pd.DataFrame, lineup: planner.Lineup) -> None:
    role = {p: "Starting" for p in lineup.starters} | {p: f"Bench {i}" for i, p in enumerate(lineup.bench, start=1)}
    role[lineup.captain], role[lineup.vice] = "Captain", "Vice-captain"
    table = squad.assign(
        role=squad["p_id"].map(role),
        pos=squad["p_position"].map(POSITION_SHORT),
        sell=squad["sell_price"] / 10,
        now=squad["price"] / 10,
        news=squad["p_news"].where(squad["p_status"].fillna("a") != "a", ""),
    ).sort_values(["p_position", "xpts"], ascending=[True, False])
    st.dataframe(
        table[
            [
                "pos",
                "web_name",
                "team_short_name",
                "fixture",
                "role",
                "xpts",
                "start_prob",
                "xmins",
                "now",
                "sell",
                "news",
            ]
        ],
        hide_index=True,
        width="stretch",
        column_config={
            "pos": st.column_config.TextColumn("Pos", width="small"),
            "web_name": st.column_config.TextColumn("Player", width=140),
            "team_short_name": st.column_config.TextColumn("Team", width="small"),
            "fixture": "Fixture",
            "role": "Role",
            "xpts": st.column_config.NumberColumn("xP", format="%.1f", help="Expected points next gameweek"),
            "start_prob": st.column_config.ProgressColumn(
                "Start", min_value=0, max_value=1, format="percent", help="Chance he starts next gameweek"
            ),
            "xmins": st.column_config.NumberColumn("xMins", format="%.0f"),
            "now": st.column_config.NumberColumn("Price", format="£%.1fm"),
            "sell": st.column_config.NumberColumn(
                "Sells for", format="£%.1fm", help="Half of any rise since you bought him, rounded down"
            ),
            "news": "News",
        },
    )
