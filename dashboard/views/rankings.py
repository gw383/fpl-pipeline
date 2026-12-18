"""Rankings: every player in one position ranked by expected points over
the next 1, 3, 5 or 10 gameweeks, with where those points come from, as a
sortable, searchable table. "If starting" ranks the players who realistically
could start as if they start every match they're fit for."""

import streamlit as st

from queries.player_stats import get_top_rated
from queries.projections import get_gameweek_projection
from ranking_window import gameweeks_available, window_totals
from theme import page_header_html

POSITIONS = {"Goalkeepers": 1, "Defenders": 2, "Midfielders": 3, "Forwards": 4}
WINDOWS = {"Next GW": 1, "Next 3": 3, "Next 5": 5, "Next 10": 10}
DEFAULT_WINDOW = "Next 5"
DEFAULT_MIN_START = 35  # % of matches started when fit, to count as a realistic starter

st.html(
    page_header_html(
        "Player rankings",
        "Expected FPL points for every player over the gameweeks ahead, and where they come from. "
        "Click a column heading to sort.",
    )
)

col1, col2, col3 = st.columns([2, 1.6, 1.2], vertical_alignment="bottom")
with col1:
    position_label = st.segmented_control("Position", list(POSITIONS), default="Midfielders") or "Midfielders"
with col2:
    window_label = st.segmented_control("Gameweeks", list(WINDOWS), default=DEFAULT_WINDOW) or DEFAULT_WINDOW
with col3:
    search = st.text_input("Search", placeholder="Filter by player or team", label_visibility="collapsed")

opt1, opt2 = st.columns([1, 2], vertical_alignment="center")
with opt1:
    if_starting = st.toggle(
        "If starting",
        help="Rank everyone as if he starts every match he's fit for, ignoring rotation. Only players who "
        "realistically could start are shown: see the slider.",
    )
min_start = DEFAULT_MIN_START
if if_starting:
    with opt2:
        min_start = st.slider(
            "Realistic starter: starts at least this share of matches when fit",
            min_value=0,
            max_value=90,
            value=DEFAULT_MIN_START,
            step=5,
            format="%d%%",
            help="The model's chance he starts when he's available (recent team sheets, with more weight on "
            "recent matches, and extra starts when team-mates are out). Keeps out squad players whose few "
            "cameos make their per-90 numbers look like a star's.",
        )

gameweeks = get_gameweek_projection(position=POSITIONS[position_label])
n_requested = WINDOWS[window_label]
if gameweeks.empty:
    # Data from before the per-gameweek projection existed: next five only.
    if window_label != DEFAULT_WINDOW or if_starting:
        st.info(
            "Other gameweek ranges and the if-starting view need the latest model run, which hasn't reached the "
            "dashboard yet. Showing the next five gameweeks."
        )
    players = get_top_rated(position=POSITIONS[position_label]).rename(
        columns={"xpts_horizon": "xpts", "xstarts_horizon": "xstarts", "position_rank": "window_rank"}
    )
    n_gameweeks, if_starting = 5, False
else:
    n_gameweeks = min(n_requested, gameweeks_available(gameweeks))
    players = window_totals(gameweeks, n_gameweeks, if_starting, min_start / 100)
    if n_gameweeks < n_requested:
        st.caption(f"Only {n_gameweeks} gameweeks are left to project.")

if players.empty:
    st.caption("No ratings available for this position right now.")
    st.stop()

if search:
    term = search.strip().lower()
    players = players[
        players["player"].str.lower().str.contains(term, regex=False)
        | players["team_short_name"].fillna("").str.lower().str.contains(term, regex=False)
    ]

span = "next gameweek" if n_gameweeks == 1 else f"next {n_gameweeks} gameweeks"
total_label = "Next GW" if n_gameweeks == 1 else f"Next {n_gameweeks}"
# Where the expected points come from over the window: every scoring
# category that applies to the position, in FPL's own order.
COMPONENT_COLUMNS = {
    "pts_appearance": ("Mins pts", "Appearance points: 1 for playing, 2 for 60+ minutes"),
    "pts_goals": ("Goals", "Open-play goals (penalties excluded)"),
    "pts_assists": ("Assists", "Assists"),
    "pts_penalties": ("Pens", "Taking penalties: scored, minus 2 for a miss"),
    "pts_clean_sheet": ("Clean sheets", "Clean-sheet points"),
    "pts_saves": ("Saves", "1 point per 3 saves"),
    "pts_goals_conceded": ("Conceded", "-1 per 2 goals conceded"),
    "pts_defcon": ("Def. con.", "Defensive contribution: 2 points for reaching the defensive-actions threshold"),
    "pts_bonus": ("Bonus", "Bonus points, from projected BPS for each fixture"),
    "pts_cards": ("Cards", "Yellow cards"),
}
COMPONENTS_BY_POSITION = {
    1: ["pts_appearance", "pts_clean_sheet", "pts_saves", "pts_goals_conceded", "pts_bonus", "pts_cards"],
    2: [
        "pts_appearance", "pts_goals", "pts_assists", "pts_clean_sheet", "pts_goals_conceded",
        "pts_defcon", "pts_bonus", "pts_cards",
    ],
    3: [
        "pts_appearance", "pts_goals", "pts_assists", "pts_penalties", "pts_clean_sheet",
        "pts_defcon", "pts_bonus", "pts_cards",
    ],
    4: ["pts_appearance", "pts_goals", "pts_assists", "pts_penalties", "pts_defcon", "pts_bonus", "pts_cards"],
}  # fmt: skip
# The usual categories for the position, plus any other that matters for
# someone in it this week (e.g. a defender on penalties), so the columns
# always add up to the total.
usual = set(COMPONENTS_BY_POSITION[POSITIONS[position_label]])
components = [
    column for column in COMPONENT_COLUMNS if column in usual or players[column].fillna(0).abs().max() >= 0.05
]

starts_column = "start_prob_if_fit" if if_starting else "xstarts"
columns = [
    "window_rank",
    "player",
    "team_short_name",
    "price",
    "rating",
    *([] if n_gameweeks == 1 else ["xpts_next_gw"]),
    "xpts",
    "start_prob_next_gw",
    starts_column,
    *components,
    "xpts_per_million",
]
table = players[[column for column in columns if column in players.columns]]

points = dict(format="%.1f", width="small")
what = "if he starts every match he's fit for" if if_starting else "expected"
st.dataframe(
    table,
    hide_index=True,
    width="stretch",
    height=min(38 + 35 * len(table), 720),
    column_config={
        # Rank and name stay put while the rest scrolls sideways on a phone.
        "window_rank": st.column_config.NumberColumn("#", width="small", pinned=True),
        "player": st.column_config.TextColumn("Player", width=170, pinned=True),
        "team_short_name": st.column_config.TextColumn("Team", width="small"),
        "price": st.column_config.NumberColumn("Price", format="£%.1fm", width="small"),
        "rating": st.column_config.ProgressColumn(
            "Rating",
            min_value=0,
            max_value=10,
            format="%.1f",
            width=110,
            help="Expected points per gameweek over the next five, relative to this week: 5 is a typical regular "
            "starter, 10 the best projection",
        ),
        "xpts_next_gw": st.column_config.NumberColumn("Next GW", help=f"Points next gameweek, {what}", **points),
        "xpts": st.column_config.NumberColumn(total_label, help=f"Points over the {span}, {what}", **points),
        "start_prob_next_gw": st.column_config.ProgressColumn(
            "Start next",
            min_value=0,
            max_value=1,
            format="percent",
            width="small",
            help="Chance he starts next gameweek: rotation, injury flags, fixture congestion and players coming "
            "back from an absence all count",
        ),
        "xstarts": st.column_config.NumberColumn(
            "Starts",
            format="%.1f",
            width="small",
            help=f"Expected starts over the {span} (out of his fixtures in them)",
        ),
        "start_prob_if_fit": st.column_config.ProgressColumn(
            "Starts if fit",
            min_value=0,
            max_value=1,
            format="percent",
            width="small",
            help=f"Share of matches he's expected to start when available, over the {span}",
        ),
        **{
            column: st.column_config.NumberColumn(label, help=f"{help_text}, {span}", **points)
            for column, (label, help_text) in COMPONENT_COLUMNS.items()
        },
        "xpts_per_million": st.column_config.NumberColumn(
            "Pts / £m", format="%.2f", width="small", help=f"Points over the {span} per £1m"
        ),
    },
)
st.caption(
    "Expected points come from a projection model: team attack/defence ratings, each player's recent open-play "
    "xG, xA, defensive and BPS rates, penalties for designated takers, and how likely he is to start, for every "
    f"fixture ahead. The category columns add up to {total_label}. "
    + (
        "If starting: points as if he starts every match he's fit for, so rotation doesn't count but injuries and "
        "suspensions still do (a player who's out can't start). "
        if if_starting
        else ""
    )
    + "Full method in the project docs."
)
