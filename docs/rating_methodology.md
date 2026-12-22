# Player rating methodology

Every player's rating comes from a **projection model** that predicts how many FPL points he will score in each of the next five gameweeks. The model lives in [`projections/model.py`](../projections/model.py), runs after `dbt build` (`python projections/run.py`), and writes four tables:

| Table | Grain | What's in it |
|---|---|---|
| `analytics.player_projection` | player × upcoming fixture | expected minutes, open-play xG, xA, expected penalties, clean-sheet chance and expected points by category |
| `analytics.player_rating` | player | expected points next gameweek and over the horizon, split by category; the 0–10 star rating |
| `analytics.team_rating` | team | attack, defence and defensive-actions-allowed multipliers |
| `analytics.player_gameweek_expected` | player × started gameweek | what the model expected from him in that gameweek, predicted only from earlier data (no availability flags) — shown next to actual points on My Team |

## From a score to a prediction

An earlier version combined four 0–10 scores (quality, team strength, fixtures, defensive actions) with hand-picked weights. That produced a sensible-looking ranking. But its output was a score, not a quantity: nothing in the real world corresponds to "7.2", so there was no way to check it or to learn whether the weights were right.

This model predicts a number that is later observed: **FPL points in a specific fixture**. That changes three things:

1. **It can be tested.** After every gameweek, predicted and actual points can be compared (see [Backtest](#backtest)). Settings can then be tuned against real outcomes instead of guessed.
2. **Parts combine in the right way.** Minutes multiply everything, doubles add a second fixture, and a blank adds nothing. These fall out of the arithmetic instead of needing special rules.
3. **It's comparable across positions.** A 5-point defender and a 5-point forward are equally good picks, which a within-position score can't say.

## How a fixture's expected points are built

```
expected points = appearance + goals + assists + penalties + clean sheet
                + goals conceded + saves + defensive contribution + bonus + cards
```

Three sub-models feed every term, and penalties are handled separately (see [Penalties](#4-penalties)).

### 1. Team ratings

Each team gets an **attack** and a **defence** multiplier (1.0 = league average), fitted so that for every past match:

```
xG for ≈ league average × attack[team] × defence[opponent] × venue
```

- **Fitting method:** iterative proportional fitting. Each team's rating is adjusted for who it has played, so a side that has faced the top three isn't marked down for it.
- **Venue:** the home side's xG × 1.12 and the away side's ÷ 1.12 (`home_advantage`).
- **Recency:** matches are weighted by recency (`team_decay = 0.93` per gameweek).
- **Shrinkage:** each team gets `team_prior_matches = 4` matches of prior performance added. Five early-season games therefore can't make a side look like the best or worst in the league. Because older matches are weighted down, a team's own results make up at most about 78% of its rating, even late in the season.
- **What the prior is:** not plain average, but what the squad's **start-of-season prices** say (see [Prices as a prior](#prices-as-a-prior)). The attack prior is the average price of the team's six most expensive midfielders and forwards relative to the league's; the defence prior is the same for its five most expensive goalkeepers and defenders, inverted (an expensive defence is expected to concede less).

### 2. Player rates

For every player, recency-weighted (`form_decay = 0.90`) per-90 rates of xG, xA, defensive actions, saves, **base BPS** (see [Bonus](#5-bonus)) and yellow cards:

- **Opponent adjustment.** xG and xA are divided by how leaky that gameweek's opponent was at that venue. Saves are divided by how dangerous the opponent's attack was. Defensive actions are divided by how many that opponent gives away (below). A hat-trick of chances against the worst defence counts for less.
- **Defensive actions allowed.** Some teams make their opponents defend more than others. Each team gets a multiplier for how many defensive actions opposing defenders and midfielders make against it, fitted the same way as the team ratings (so it allows for who each side has played) and shrunk towards 1.0 by `defcon_prior_matches = 4` matches of average. After five gameweeks they range from about 0.93 (Brighton) to 1.11 (Brentford). City and Arsenal are close to average. Home and away sides make about the same number, so there's no venue term.
- **Shrinkage.** Each rate is blended with a prior using a small number of 90s' worth of it (`rate_prior_90s`: 2 for xG and xA, 1 for defensive actions). A substitute with one lucky 20-minute cameo can't top the table, while a regular's own numbers dominate quickly. For defensive actions, saves and cards the prior is the position average. For xG, xA and base BPS it is the position average × his start-of-season price ÷ the position's average price, so a £12m midfielder is pulled towards what a £12m midfielder usually produces, not towards a squad player's output.

#### Prices as a prior

FPL sets prices before the season from everything known about players and teams: previous seasons, transfers, role. Five games of this season can't match that, so the model uses **start-of-season prices** (current price − `cost_change_start`, so nothing learned from this season's games leaks in) as the prior for player xG, xA and base BPS (`price_prior_power = 1`) and for team attack and defence (`team_price_prior_power = 1`).

This fixed a systematic problem. Without it, the model shrank everyone towards the average, so the best players were under-predicted: in the gameweek 2–5 backtest, the most expensive 10% in each position scored about 1 point per game more than predicted, while everyone else was predicted almost exactly. With the price priors that gap falls from about 1.0 to 0.6 points per game, and every backtest measure improves (see [Backtest](#backtest)). A power of 1.5 scored slightly better overall, but it gave Haaland a prior of about 2 open-play xG per 90, far more than any striker sustains. At a power of 1 his prior is about 1.2, and the most expensive forwards are predicted almost exactly (0.1 points per game too low). The gap that's left is mostly goalkeepers and defenders of the top teams, whose clean sheets are still under-predicted.

#### Previous seasons as a prior

Once a season, the pipeline loads every player's previous Premier League seasons from FPL's `element-summary` history ([`player_past_seasons`](../transformation/models/analytics/player_past_seasons.sql)). Where a player has enough Premier League minutes, his own past rates are a much more direct guide than his price.

- **What's used:** per-90 open-play xG, xA, base BPS, defensive actions, saves and yellow cards from last season (`history_season_weights`). Adding the season before at half weight was tested and did slightly worse (see [Backtest](#backtest)).
  - **Penalties** are taken out of past xG the same way as this season's. Penalty goals come from the previous seasons' Premier League goal events, which are also loaded once.
  - **Defensive actions** are counted the way his *current* position counts them: defenders count clearances, blocks, interceptions and tackles; midfielders and forwards also count recoveries.
- **How much it's trusted:** trust = past 90s ÷ (past 90s + 15) (`history_confidence_90s`), so a full season of 30 games is trusted about two-thirds. The prior becomes trust × his past rate + (1 − trust) × the price-based prior. Players new to the league have no history and keep the price prior.
- **How much weight it gets:** the prior counts as up to `history_prior_90s = 8` extra 90s × trust. That fades by 5% per gameweek played this season (`history_fade = 0.95`), because last season gets less relevant as this one builds up.
- **Summer signings** (joined their club within about four months before the first deadline) have their past 90s counted at half (`history_mover_weight`). `history_past` doesn't say which club the numbers came from, and output at one club doesn't fully carry over to another.

**Breakouts.** A player who was poor last season and is flying now is pulled back towards last season early on, and this season's numbers take over as they build. For a regular starter with a full previous season, his own games this season make up about:

| Point in the season | Share of his xG rate from this season |
|---|---|
| Gameweek 6 | ~40% |
| Gameweek 12 | ~55% |
| Gameweek 20 | ~65% |
| Gameweek 30 | ~75% |

That's deliberate: most five-game hot streaks don't last, but a genuine breakout wins through within a couple of months. The settings above are starting values. Run `python projections/backtest.py --compare-priors` once the history is loaded to compare them with weaker and stronger versions (and with no history at all), then tune `ModelConfig`.

### 3. Minutes and availability

The minutes model answers two separate questions: **will he be available**, and **if he is, will he start?** FPL's injury flags answer the first. The player's own selection record answers the second, but only once absences are taken out of it. Otherwise a regular who misses three games with a hamstring looks like a player who was dropped three times, and stays marked down after he's fit again.

#### Team sheets: absent or dropped?

FPL's data says a player played 0 minutes, but not why. The Premier League's match API publishes every team sheet (the starting eleven and the named substitutes), loaded into [`player_matchday_squads`](../transformation/models/analytics/player_matchday_squads.sql). Each player's match is then one of:

| Team sheet | What it says |
|---|---|
| Started | Picked |
| Named on the bench | Fit, but not picked: a selection decision |
| Not in the squad | For a regular: injured, ill or suspended. For a squad player: possibly just left out |

A game a player missed while **out of the squad** counts as an absence, not a selection decision, if he was established by then: at least half of the matches he'd been named for were starts, weighted towards recent ones (`squad_established_share`). Absences are dropped from his record, as games missed through a red-card ban already were. A squad player who's left out still counts as not picked.

Why it matters, from this season's team sheets: a regular who keeps his place starts 84% of the next match. One who is out of the squad stays out 68% of the time, because absences are mostly injuries that last. Counting those games as "not picked" was the main reason a fit regular could show 50 expected minutes.

#### His chance of starting when available

From his team's matches since he arrived, absences taken out:

- **Short and long memory, blended.** 60% from recent matches (`minutes_decay = 0.5`, so the last game matters most) and 40% from the whole season (`minutes_long_decay = 0.9`). A benching is real information (established starters who were benched started only about half of their next matches), so one game on the bench still moves a season-long regular from 95% to about 65%. The long memory stops a spell of rotation from wiping out a season as a regular, while a genuine loss of place still shows within two or three games through the short one. Tested on fit players (named in the squad), the blend predicts who starts better than either memory alone.
- **Capped at 95%**, because even ever-presents get rested.
- A player added to FPL mid-season is judged from his debut, so weeks spent registering or getting fit as a new signing don't count as being dropped.
- His typical minutes when starting or coming on, the chance of a **substitute appearance**, and the chance a start lasts **60+ minutes** come from the same record.

#### Coming back from an absence

A player back from injury is often eased in from the bench. From the team sheets, established starters coming back started 63% of their first match after missing one game, about 30–50% after missing two or three, and rarely after a long layoff. In the second match back they started 76%. So in his first match back his usual chance of starting is multiplied by `return_start_factor` (0.75 after one missed match, 0.5 after two or three, 0.25 after four or more), and in his second, 60% of that gap has closed (`second_match_recovery`).

When FPL gives a return date or a chance of playing, the model works out how likely each gameweek is to be his first or second match back and applies the discount in proportion.

#### Fixture congestion

With fewer than four days since his team's previous match, regulars started 84% of matches this season, against about 90% with a normal week's rest. Squad players started slightly more (25% against 22%). So for a congested fixture, everyone's chance of starting moves 13% of the way towards 45% (`congestion_shift`, `congestion_target`). A 95% regular becomes 89%; a 10% squad player becomes 15%. This matters most over Christmas and New Year, when matches come every three days.

#### Next man up

A team starts about as many players in each position as it has recently: one goalkeeper, about four defenders, and so on (`starters_per_match`). When a regular is injured, suspended or being eased back, his expected starts would otherwise vanish. Instead, the position's shortfall goes to his fit teammates in that position, mostly to whoever already gets minutes (weighted by their starts and substitute appearances and their room below the cap). When a first-choice goalkeeper is out, his backup is now projected to start rather than left at the ~0% his own record says. Squad players whose teammate in the same position was absent started 20% of the time this season, against 14% otherwise.

#### Availability

FPL's availability flags give the chance he's available:

| Status | Effect |
|---|---|
| Left the club or ineligible (u, n) | 0 for every fixture |
| Flagged (d, i, s), next gameweek | FPL's chance-of-playing % (no % given = 50%) |
| Flagged, later gameweeks | 0 until a return date in the news ("Expected back 18 Oct", "Suspended until 4 Nov"); with no date, he's back for each match with the rate for how long he has been out (below) |

**How quickly absences end.** From this season's team sheets, a regular who has missed one match is back for the next 44% of the time; after two to five, about 30%; after six, 15%; after seven or more, under 10%. So an injury with no return date clears quickly if it's a fresh knock and slowly if he's been out for months (`return_rate_by_absence`). A flat "the gap halves every week" rule had a player out since August back within a fortnight.

His chance of starting each fixture is then **available × starts-when-available** (after the return, congestion and next-man-up adjustments). Expected minutes = P(start) × minutes when starting + P(sub) × minutes from the bench.

#### Further ahead

Everything above describes a player's situation **now**. The further ahead a fixture is, the more will have happened that nothing knows about yet: new injuries and suspensions, players losing or winning their place, a new manager. Replayed from each gameweek from the 4th to the 12th, players the model gave a 94% chance of starting started 87% of the next gameweek's matches (partly injuries the backtest can't see), 82% two weeks on, 78% five weeks on and 68% ten weeks on. Most of the drop comes in the first couple of weeks; after that it builds slowly. A flat projection over-counted nailed players' starts and points in every multi-week ranking, and under-counted the players who inherit their starts.

So from the second gameweek ahead:

- **His chance of starting when fit moves towards 25%** (`lead_start_target`): it keeps 80% of the gap in the second gameweek (`lead_start_step`) and 95% more of it each gameweek after that (`lead_start_keep`). A 94% regular is about 80% two weeks out, 72% five weeks out and 62% ten weeks out, before availability.
- **A regular who loses his place is often still on the bench.** 40% of the starts this takes away become substitute appearances (`lead_sub_share`); the team sheets show about 35–45% of a regular's missed starts are. A squad player's extra starts come partly out of his appearances from the bench.
- **His availability falls by 1% a week** (`lead_attrition_keep = 0.99`): injuries and suspensions that haven't happened yet.
- **Goalkeepers are left out** (`lead_positions`): a first-choice keeper started 96% of matches however far ahead, as keepers are rarely rotated and rarely replaced. Drifting them too had Alisson and Pickford's starts falling by a quarter over ten weeks.
- **His chance of starting when fit, `start_prob_if_fit`** (the Rankings page's "if starting" threshold), leaves the drift out: it describes his role now, so squad players don't pass the threshold just because a fixture is far ahead.
- **Next man up** then hands the starts lost by regulars to team-mates in the same position, so each team still starts about eleven.

The next gameweek is unchanged, so the one-week backtest below is too. Replaying predictions up to ten gameweeks ahead from gameweeks 4–12:

| | Start prediction (Brier) | Points (squared error per player-gameweek) | Points bias |
|---|---|---|---|
| 2–5 gameweeks ahead, before (flat) | 0.2168 | 7.538 | +0.11 |
| **2–5 gameweeks ahead, now** | **0.1943** | **7.315** | −0.03 |
| 6–10 gameweeks ahead, before (flat) | 0.2581 | 8.216 | +0.15 |
| **6–10 gameweeks ahead, now** | **0.2135** | **7.751** | −0.09 |

Players' total points over ten gameweeks are predicted with an RMSE of 12.95 instead of 14.06, and their rank correlation with what happened rises from 0.550 to 0.564. Every gain is well outside the noise (paired, clustered by player: 4–9 standard errors). A plain weekly decay tuned on two to five weeks ahead did about as well there, but by ten weeks it had nailed players starting 53% when they started 68%; a step and then a slow drift fits both. Settings chosen on origins 4–7 alone also won on origins 8–12, which they hadn't seen.

#### How the dashboard shows it

Expected minutes are an average of two very different outcomes: a regular who should start three of the next five and play 90 in each has 54 expected minutes, which reads as "plays about half a game". So the dashboard shows the two numbers it's made of: his **chance of starting** next gameweek, **expected starts** over the next five, and **minutes when he starts**.

#### How much better it is

Backtest of the start predictions, gameweeks 4–15:

| | Fit players (named in the squad): Brier / log loss | All players: Brier / log loss | Minutes RMSE (all) |
|---|---|---|---|
| Before (selection record only, steep decay) | 0.1353 / 0.477 | 0.1453 / 0.511 | 28.1 |
| **Now** | **0.1291 / 0.437** | **0.1389 / 0.465** | **27.5** |

The first column is the fair comparison for live use: FPL's flags tell the model who's injured, so what remains is predicting who starts among the fit. The backtest has no historical flags; there, a player out of the squad for his team's last match is treated as back for each next match with the return rates above.

### 4. Penalties

Penalties are valuable to whoever takes them, but taking one says nothing about how well a player creates chances. FPL's xG counts every penalty as about 0.79 xG. Two penalties in five games can therefore make a midfielder look like an elite attacker: this season, Le Fée's xG per 90 was 0.37 including his two penalties and 0.06 without them. So the model treats penalties as a **role**, not as chance creation.

1. **Take penalties out of the history.** Penalties taken per player per gameweek come from [`player_penalties`](../transformation/models/analytics/player_penalties.sql). Scored penalties come from the Premier League's own match API, whose goal events are typed "Goal" / "Penalty" / "Own"; missed ones come from FPL. For each penalty, 0.79 xG is removed from that player-gameweek before anything is learned from xG. The team ratings and player rates above are therefore **open play only**.
2. **Project penalties forward as a role.**
   - **Team penalties:** each fixture's expected penalties for a team are the league penalty rate × the team's attack × the fixture's attacking context. Better attacks in easier fixtures win more.
   - **League rate:** the rate is this season's penalties per team per match, shrunk towards the long-run Premier League rate of about 0.14 by 100 matches' worth of it.
   - **Who takes them:** they go to the takers in FPL's penalty order. The first-choice taker takes one if he's on the pitch (expected minutes ÷ 90); otherwise it falls to the second choice, and so on.
   - **Points:** each expected penalty is worth 78% × the position's goal points, minus 22% × 2 for a miss.
3. **Put the penalty threat back for defences.** The opponent's expected penalty xG is added to expected goals conceded, so clean-sheet chances still account for penalties.

The result: a player who happened to take penalties recently but isn't the designated taker loses that boost. A new first-choice taker gets the boost straight away.

If the Premier League data isn't available, the model falls back to raw xG, which includes penalties, and doesn't project penalties separately, so nothing is double-counted.

Player and team IDs in the Premier League API are the same Opta codes FPL exposes as `code`, so the two sources join without any name matching.

### 5. Bonus

Bonus points go to the three highest Bonus Points System (BPS) scores in each match (3, 2, 1). The model projects BPS rather than past bonus points. Past bonus is lumpy: a player can score 27 BPS every week and get nothing because someone else scored 30.

1. **Base BPS.** Every past BPS score is split into the part from goals, assists, clean sheets, goals conceded, saves and missed penalties (using the BPS values: goal 12/12/18/24 for GK/DEF/MID/FWD, assist 9, clean sheet 12, goal conceded −4, save 2, missed penalty −6). The remainder is his **base BPS**: passes, tackles, recoveries, minutes and so on. The model learns a base-BPS-per-90 rate like any other rate. Penalty goals come out with the goals, so a spot kick doesn't inflate it.
2. **This fixture's BPS.** Conditional on starting, his BPS in a match is his base BPS plus whatever he does in *that* fixture. Goals come from open-play xG plus expected penalty goals, assists from xA, a clean sheet or goals conceded from the opponent's expected goals, and saves from the save rate. So bonus rises in easier fixtures, like the returns that drive it.
3. **Scenarios, not averages.** Bonus is a threshold (almost nothing below ~25 BPS, about one point near 29, nearly three from ~45), so the average BPS isn't enough. The model works through the likely outcomes: 0–3 goals, 0–2 assists, a clean sheet or not, and a spread of good and bad base-BPS days (standard deviation learned from the data, about 5). Each outcome's BPS is converted to expected bonus with a **BPS → bonus curve learned from this season's matches**, forced to be non-decreasing, with a sensible default before there's enough data.
4. **Zero-sum.** Each match hands out about 6.3 bonus points (3+2+1, plus ties). Each fixture's projected bonus is scaled so its players share that total. The scenarios decide *who* is likely to get it; the known total fixes *how much* there is.

### Goals and assists from xG and xA

xG and xA are Opta's measures. FPL's goals and assists aren't the same thing:

- **FPL gives about 1.4 assists per xA**, and forwards over 2 per xA: 2.3 last season, 2.8 this. A shot that's saved and turned in, a deflection, a rebound and a penalty won can all earn an assist, and none of them is in xA. Counting assists at one per xA under-predicted forwards' assist points by more than half and midfielders' by a quarter.
- **Defenders score fewer goals per xG**: 0.77 last season, 0.87 the season before and 0.65 so far this season, against about 1.0 for midfielders and forwards.

So each position gets its own goals per xG and FPL assists per xA: last season's rate (by players' current positions), updated with this season's using 150 xG / 50 xA of weight. At gameweek 16 that's goals per xG of 0.81 (DEF), 0.95 (MID), 0.95 (FWD), and assists per xA of 1.24 (DEF), 1.30 (MID), 2.04 (FWD). Team-level expected goals (for clean sheets) still use the league-wide goals per xG.

### Putting a fixture together

For a player in one fixture (`xmins` = expected minutes):

- **Opponent context.** Attacking context = opponent's defence × venue factor. Defensive context = opponent's attack ÷ venue factor.
- **Goals / assists:** open-play xG per 90 × xmins/90 × attacking context × goals per xG for his position, times the position's goal points (GK 10, DEF 6, MID 5, FWD 4). Assists are the same with xA × FPL assists per xA for his position, at 3 points each (see [Goals and assists from xG and xA](#goals-and-assists-from-xg-and-xa)).
- **Penalties:** expected penalties taken (see above) × (78% × goal points − 22% × 2).
- **Expected goals conceded:** league average × opponent attack × own defence × venue, plus the opponent's expected penalty xG. This is then scaled by how many goals xG has actually turned into this season, shrunk towards 1:1 by 150 xG's worth of prior (0.94 as of gameweek 6). Player expected goals get the same scaling.
- **Clean sheet:** P(60+ minutes) × P(team concedes 0). Goals conceded follow a **negative binomial**, not a Poisson (`goals_dispersion = 6`): P(0) = (1 + expected conceded ÷ 6)^−6. The expected goals for a match are only an estimate, and that uncertainty makes 0-0s more likely than a plain Poisson with the same average says. Checked against gameweeks 2–5: the plain Poisson predicted clean sheets in 22% of team-matches when 30% happened; with this change it predicts 26%, and the backtest's error on points (RMSE) improves.
- **Goals conceded / saves:** exact expectations of −1 per 2 goals conceded (GK/DEF, same negative binomial) and +1 per 3 saves (GK).
- **Defensive contribution:** 2 × P(start) × P(defensive actions ≥ 10 for defenders, 12 for midfielders/forwards). Expected actions = defensive actions per 90 × minutes if he starts ÷ 90 × the opponent's defensive-actions-allowed multiplier. The count in a match follows a **negative binomial** (`defcon_dispersion = 15`): a Poisson whose rate is itself uncertain, for the same reason as goals conceded. Checked on gameweeks 3–5 (381 defender and midfielder games): the Poisson predicted the threshold being reached 23% of the time when 25% happened; with the opponent multiplier and the negative binomial it predicts 24%, and the probability scores (Brier, log loss) improve by 2–3%. Players' own game-to-game consistency was also tested: a player whose counts swing a lot in some games doesn't keep doing so in others (correlation 0.14 between alternate games), so it isn't modelled.
- **Appearance / cards:** P(appear) + P(60+); yellow-card rate × xmins/90.
- **Bonus:** from projected BPS in the fixture (see above).

A gameweek's expected points is the sum over the player's fixtures in it: zero for a blank, two fixtures' worth for a double.

**If starting.** Each fixture is also scored as if the player starts whenever he's fit: P(start) = availability, no appearances off the bench, everything else the same (his bonus keeps the fixture's scaling, as only he changes). This is the Rankings page's "if starting" view. It is shown only for players whose chance of starting when available, `start_prob_if_fit` (expected starts ÷ availability, including extra starts when team-mates are out), is at least a threshold. Per-90 rates from a handful of cameo minutes aren't shrunk enough to stand in for a starter's, so without it the top of the list is squad players. With it, the view asks: who scores most if he gets the starts he realistically could?

**Ten gameweeks ahead.** `player_gameweek_projection` holds the next ten gameweeks per player. Nothing in a fixture's projection depends on how many fixtures come after it, so its first five gameweeks are exactly the ratings' "next 5". Further out, starts drift towards the middle and availability falls a little each week (see [Further ahead](#further-ahead)), because injuries, lost places and team news that haven't happened yet make today's selection record less certain.

## The star rating

The star rating is **relative to the week**. It is built from expected points per gameweek over the next five gameweeks (a blank gameweek counts as zero):

```
typical = median expected points per gameweek among regular starters
          (players expected to average 60+ minutes a gameweek)
best    = the highest projection this week

star = 5 + 5 × (expected − typical) ÷ (best − typical)      (clamped to 0–10)
```

So a typical regular starter is a 5, the best projection is a 10, and the same line continues below 5 down to 0. The scale is the same for every position.

Expected points are averages, so they sit in a narrow band: roughly 3–6 a gameweek for anyone worth picking, while the best players' actual points per game run higher because they include hauls. An absolute scale starting at 0 points squeezed every realistic option into the top half of the stars. Anchoring the scale to this week's pool spreads them out.

The catch is that a player's stars can move slightly from week to week even if his own projection doesn't, and there is always a 10. The expected points themselves are shown next to the stars everywhere, so the absolute number is never lost. Price is not an input; the Rankings page shows expected points per £m separately.

## Backtest

[`projections/backtest.py`](../projections/backtest.py) replays the season. For each finished gameweek *T* it fits the model on gameweeks before *T* only, predicts *T*, and compares with what happened. There are two simple baselines, points per team match over the last four gameweeks ("form") and over the season. Players are included if they played in *T* or in either of the two gameweeks before it.

**Results to gameweek 15** (gameweeks 2–15, 5,283 player-gameweeks), before and after the December changes (team sheets in the minutes model, congestion, next man up, goals and assists by position):

| Method | MAE | RMSE | Rank correlation | Avg. points of top 20 picks | Bias |
|---|---|---|---|---|---|
| **Projection model, now** | 1.951 | **2.735** | **0.428** | 4.84 | **+0.02** |
| Projection model, before | **1.929** | 2.745 | 0.417 | **4.94** | −0.08 |
| Season points per match | 2.064 | 3.005 | 0.357 | 3.90 | −0.09 |
| Form (last 4 GWs) | 2.125 | 3.087 | 0.342 | 3.87 | −0.04 |

Points in a single gameweek are mostly noise, so these headline numbers move only a little; differences in RMSE this size are within a standard error. The changes were tested on what each part predicts instead, which is far less noisy: who starts, minutes, and each scoring category against its own outcome (see [Minutes](#3-minutes-and-availability) and [Goals and assists](#goals-and-assists-from-xg-and-xa)). The model is no longer biased low, ranks players better, and its category totals now match what happened by position. MAE rises because it rewards predicting the typical (often low) score rather than the average. The top-20 figure fell by 0.10 points, within its standard error of about 0.1; the top 50 and top 100 rose slightly.

Earlier results, results for 2026-27 gameweeks 2–5 (1,504 player-gameweeks):

| Method | MAE | RMSE | Rank correlation | Avg. points of top 20 picks | Bias |
|---|---|---|---|---|---|
| **Projection model** (prices + last season's history) | **1.92** | **2.74** | **0.45** | **5.25** | −0.14 |
| Without history (price priors only) | 1.92 | 2.75 | 0.45 | 5.00 | −0.13 |
| Without history or price priors | 1.93 | 2.78 | 0.44 | 4.88 | −0.16 |
| First version (bonus from past bonus points, no penalty split) | 1.92 | 2.79 | 0.43 | 4.47 | −0.23 |
| Form (last 4 GWs) | 2.22 | 3.30 | 0.35 | 4.22 | −0.03 |
| Season points per match | 2.22 | 3.30 | 0.35 | 4.22 | −0.03 |

The model's errors are about 13% smaller and it orders players noticeably better. It runs slightly low: it predicts about 0.2–0.25 points per player-gameweek under the actual average.

The penalty split and the BPS-based bonus barely move the headline numbers so far. Only nine penalties had been taken, and bonus is a small share of total points. They are there for the reasons given above: they stop lucky spot kicks and lucky bonus from being read as ability, and they make both respond to the fixture. Their effect on who is ranked where is much larger than their effect on the average error.

Caveats:

- Four gameweeks is a very small sample; with only five played, the "form" and "season" windows are identical.
- The backtest runs without FPL's availability flags, because past flags aren't stored.
- It uses today's penalty order for every past gameweek, because past orders aren't stored either.
- The price priors use start-of-season prices, which were fixed before any of the games being predicted. (The figures above were produced from a data snapshot without start prices, using current prices instead. Re-running on 0.5m price bands, which removes nearly all in-season price movement, gave the same improvement.)

Re-run it as the season goes on with `python projections/backtest.py` to see whether the gap holds and to tune the settings in `ModelConfig`.

**Prior settings** (`python projections/backtest.py --compare-priors`, gameweeks 2–5):

| Setting | MAE | RMSE | Rank correlation | Top 20 picks | Bias |
|---|---|---|---|---|---|
| **Last season, 8 × 90s (chosen)** | 1.917 | **2.739** | **0.451** | **5.25** | −0.14 |
| Last two seasons (older at half), 8 × 90s | **1.909** | 2.742 | 0.449 | 5.01 | −0.18 |
| … weaker (4 × 90s) | 1.909 | 2.744 | 0.449 | 4.88 | −0.18 |
| … stronger (16 × 90s) | 1.909 | 2.741 | 0.449 | 5.18 | −0.19 |
| … stronger (32 × 90s) | 1.910 | 2.742 | 0.449 | 4.99 | −0.19 |
| … no fade | 1.909 | 2.742 | 0.449 | 5.10 | −0.18 |
| No history (price priors only) | 1.918 | 2.748 | 0.449 | 5.00 | −0.13 |
| No history, no prices | 1.933 | 2.780 | 0.437 | 4.88 | −0.16 |

Prices were the big step. History adds a little more, and how heavily it's weighted barely matters yet. Last season alone won on RMSE, ranking and top-20 picks, and was the least biased of the history options, so it's the default. Adding the season before improved MAE only. MAE rewards predicting the typical (often low) score rather than the average, so it's the less relevant measure for expected points. Differences this small are within the noise of four gameweeks; re-run the comparison mid-season.

## Known limitations and next steps

- **Pre-season information comes only from prices.** Start-of-season prices stand in for last season's data. They're a good summary but a blunt one: they don't know about a player's new role, and they're capped and rounded by FPL.
- **Top teams' clean sheets** are still under-predicted: in the backtest, the most expensive goalkeepers scored about 1.6 points per game more than predicted.
- **Double gameweeks in history.** The live endpoint gives one combined row per player per gameweek, so a past double gameweek's xG is split evenly across its two matches.
- **Other set pieces.** Corner and free-kick takers aren't modelled separately. Their extra chances come from a stable role, so they are already reflected in their xA and xG.
- **Penalty saves** aren't modelled for goalkeepers.
- **Bonus** treats goals, assists and clean sheets as independent within a match, and it doesn't model how other players' BPS in the same match moves the threshold beyond scaling each match to its usual total.
- **Minutes.** FPL's injury flags aren't stored historically, so the backtest can't measure how well they're used; the team sheets stand in for them there. Snapshotting the flags each day would allow it. European and cup fixtures aren't in the data, so congestion only counts Premier League matches.
