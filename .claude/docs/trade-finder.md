# Trade Finder (trade_finder.py; its only UI is the offer board, Trades tab)

Leagues where `league.missing_trade_finder()` is None (capability `trade_finder`): points engine where `missing('trade_finder')`
is None (stored daily lineups, daily, points, trade deadline open), category engine where `missing('trade_finder_cats')` is
None (below, "Category leagues"). x-for-(x-1) trades (2 for 1, 3 for 2): I send x players, get x-1
back, and the roster spot that opens is rented to a streamer. Owner idea (2026-11-08): the spot is worth more than the extra player
I give up, so I can offer a partner a better-looking package and still win.

## The math

All values are expected FPTS per week from the week plan's own model (`claim_planner`), for a hypothetical roster, averaged over the
next `SAMPLE_WEEKS` (3) full seven-day weeks after the current one (a trade lands after this week is mostly played; two-week
matchups are skipped). Streamers (and their waiver clearing dates, the market rule, keep values) are the plan's.
- **My side**, `value(R)` = `claim_planner.solve` on roster R with the week's claims (`model_fpts`: that week's points, no keep
  value). The ILP caps active players at N=13 per day, so a roster of 12 uses its claims to fill the open spot.
  - `swap` = the lineup value of R' with NO claims (closed form, below) minus today's. What the trade does to the lineup alone.
  - `slot` = `value(R') - value(R) - swap` = how much more the claims are worth to a roster with an open spot.
  - `me.week` = `swap + slot`. `me.season` = per week x the schedule weeks left (assumes the market and lineups hold).
- **Their side = the room's value, not lineup math (owner 2026-11-08: "nobody gives up Wemby for breadcrumbs like CMB").** The first
  version accepted a trade when the partner's LINEUP FPTS rose; FPTS is linear and the lineup has empty slots, so it offered Rank 2 for
  Rank 103 + a mid player. In season `market_values` = max(0, FPG - 18), FPG = what the league SEES (owner 2026-12-08:
  league mates use the Yahoo app, its season numbers and the game logs, never our projections): `league_view_fpg`, season and last-10
  FPG (weights: below; the first fit used their mean). **Fitted** (2026-12-08, after a manager insta-rejected an offer that the old curve
  called +16% for them): the 8 arm's-length Courtside trades (7 from 2025-26, 2026-27's Nov 5; each player's view 2 days before the
  trade, no games yet = 0; 2026-27's earlier three came in the first two weeks, preseason-rank trades; 2025-26 teams 1+2 swapped
  the same players ~20 times, out). Agreed trades balance to 13% mean |log ratio| on FPG surplus over 18 (k 1.0; 1.25 is a coin
  flip, leave-one-out 0.18); the old 100 x exp(-(rank-1)/35) on a rank view: 0.86; power in rank: 0.36+. Discounting by games
  played (x GP share^a, the owner's "a missed-games player is unreliable", 2026-12-09) fits worse: a 0.5 -> 0.30, 1 -> 0.49 (this
  room traded for injured players at full FPG), so the curve ignores availability. A second offer rejected 2026-12-09 was +9% on
  the live board (+14 to +17% by view date): 3 healthy mid players for the partner's best player + a starter. The rejected offer was
  about even for them (+4%): an even deal is refused, so the board requires a 10% win for the partner (judgement; agreed trades
  miss balance by +-13%, so it sits inside the noise). **Packages are not sums, and last-10 counts a quarter** (owner
  2026-12-30, `package_value`, `view_fpg`): the best player counts in full, each one after it 0.4 of the one before, on both
  sides, the forced cut included; the view is 0.75 season + 0.25 last-10. Summed and half last-10, a fill-in plus a hot mid
  player for a star read +30% for them (the owner: "an instant refusal"). Set on the owner's calls, not fitted:
  the 8 trades barely move with the last-10 weight and prefer a package weight of 0.6-0.7 (mean |log ratio| 0.11; sums,
  half last-10 0.13; 0.25 / 0.4 0.15, noise at n=8). At 0.25 / 0.4 every offer he named and both refused ones are under the
  10% bar (that one -6%; refused -32% / -14% viewed Dec 7, sums +4% / +17%); at 0.6 it still reads +1%. Don't revert to
  sums. Script `package_fit.py`, same folder as the fit. `sent_share` rows from before this are on the summed scale (one
  manager's 0.15 bar comes from one; left, it errs strict). The first fit's script and data:
  `.horizon/courtside-standings-2026-12-08/trade_value_fit.py` (2025-26 game log `gamelog_2025-26.csv`, trades
  `league_trades_raw.json`; old seasons' Yahoo data was read through the in-app browser). A player with no games this season is worth 0 to them, and a partner's forced cut is near the line, ~0. Our side
  stays on our projections. Preseason (`is_preseason`: the stats are last season's): 100 x exp(-(rank-1)/tau 35) on the mean of
  Yahoo's pre-draft rank (`.cache/yahoo_adp_<league>.json`) and today's projected FPTS/g rank (no trades to fit). A partner needs
  `market = package(what they get) - package(what they give + the player they cut)` >= `min_market` x package(what they give)
  (a share: the board asks 0.10, since an even deal was rejected). A trade must
  ALSO raise their own lineup (no claims, forced cut, OUT players to a free IL slot first) by `min_lineup` (default 0).
- **How a 2-for-1 improves a partner's roster (owner asked 2026-11-08; numbers for the first, lineup-only version's Wemby-for-CMB-and-
  a-guard offer):** only through volume. Their lineup has empty slots on light days (3 players with a game on 3 days of a week), so
  two bodies play games one star would not: star 62 FPTS/g x 4 = 248/wk vs two players 266/wk, +31 / +6 / -15 over three weeks. If the
  partner streams, the spot I free is a spot they lose (-49 / -60 / -84 there): the slot value is close to zero-sum between two
  streamers, so a 2-for-1 is a real win-win only against a partner who does NOT use their claims, or when the swap itself is fair.
  Each row shows `partner_games` (extra active-slot games a week), and `partner_adds` (claims they used this week, from the
  sync: 0 = not a streamer; one week is a weak signal).
- **Closed form**: no-claims lineup value = sum over days of sum_k c_k x (top-k sum of the day's v), c_k = `claim_planner.layer_coefs`
  (the planner's own objective). Equal to the ILP with 0 claims: 1484.69 vs 1484.69, 1286.50, 1215.51 (3 weeks, 2026-11-08).

## How it is computed

`Ctx` builds, per sample week, one planner `Instance` with EVERY rostered player marked owned (`build_instance(roster_il=...)`:
~0.4 s a week) plus the free-agent pool. A hypothetical roster is a copy of it with other ownership flags (`Ctx.plan`; a traded-away
player is simply absent: not owned, not addable). Cached 120 s. Funnel:
1. (A) every combination of partner x my fillers x their players that the room accepts (market >= `min_market` - 1), ranked by my
   additive swap proxy (FPTS/week, no crowding), top 1200 (6000 for 3 for 2).
2. (B) exact no-claims lineup value of both rosters, the real forced cut, the exact market test and `min_lineup`; top 36 (90 for 3 for 2) by my swap (the freed spot is worth about
   the same to every combination, 82-95 FPTS/wk, so ranking by swap is ranking by the total).
3. (C) the ILP on my side (3 weeks x 36, 4 threads). 2 for 1: ~10 s; 3 for 2: ~20 s; result cache 60 s.

## Checked (2026-11-08, Courtside, anchor = one player, x=2)

(Run on the FIRST version, lineup-only acceptance, before the market filter.) All 1,884 combinations through the ILP, 226 s: the
funnel's top 8 equaled the exhaustive top 8. The market filter only removes combinations before stage A, so it is not a new pruning
risk; the exhaustive run was not repeated with it. x=3 (stage A keeps 6000 of ~49,000 by the proxy) was compared with a 20,000/200 widening: the 36-wide ILP stage missed a top-8 trade, 90 finds it; not re-run exhaustively.

## Traps and assumptions

- **The freed spot is worth ~85-95 FPTS/wk because my roster can only rotate ONE spot today**: the market rule makes every
  player above market + band undroppable, so the baseline streams through its single droppable player (claims worth 91 FPTS/wk to
  today's roster). A roster with more scrubs would see a smaller `slot`. It is the plan's rule, kept on purpose.
- A streamer on waivers above the market is a FAAB bid (`contested`); the plan counts on him anyway, as the week plan does.
- Positions are ignored (the planner's default), partners' IL players are not targets, injured (OUT) players are never targets.
- Today's injury list zeroes a player for all 3 weeks (`Week.injured`), so an OUT star is never a target; ESPN return dates would be new scope.
- `me.season` = week value x weeks left (playoffs included) and assumes the market rule holds all season.
- Acceptance is the room's view only (season + last-10 FPG above 18, fitted on 7 trades): no draft capital, positional need or injury-return view. Raise `min_market` for an offer they would take.
- The best offers give away real market value (a star in the package) because the freed spot is worth ~80 FPTS/wk and the swap costs ~30: it is a big FPTS gain only if the spot is truly worth that, so Keep your best players and compare.
- Rosters are the DB's (hourly Yahoo sync); sync before trusting a result.
- Public repo: concrete trade targets and numbers for one player go in gitignored `.horizon/`, not here.

## Category leagues (`trade_finder_cats.py`, 2026-12-22)

`trade_finder.find_trades` / `evaluate_trade` hand off when the league is not points. Gate `trade_finder_cats`: daily lineups,
category scoring, deadline open, trades open all season (`trades.window` always). WSOP only: the Guillotine's
`stage_start` window (trades only in a stage's first week) is not modelled, so it keeps the "not built" note; its value
would be the chance of surviving the stage. Same payload as points plus `units: 'wins'` and `me.cats`.
- **Value** = all-play expected weekly wins: each sample week, my roster vs every alive team (a partner on its post-trade
  roster; eliminated teams dropped), `category_win_chances` -> `week_win_chance`, averaged over opponents and weeks. Ranked by
  d wins/wk + `STAGE_TIEBREAK` 0.01 x d cats/wk. One win a week: a 7th category in a lost week is worth nothing.
- **Room value** (packaged as in points leagues, `package_value`) = max(0, mean(season VALUE, last-10 VALUE) - line), line = season VALUE of the (teams alive x roster
  size)-th player. Judgement, not fitted: Fantrax 2026-27 has 2 WSOP trades (both preseason) and 0 Guillotine (2026-12-22;
  `pull_fantrax.py trades` keeps `.cache/fantrax_trades.json`, refit with `.horizon/trade-cats-t3/room_value_fit.py` at 15+).
  `STREAM_CAPTURE` here is 0.64, measured on 146 Fantrax claims (both leagues; WSOP alone 0.55, n=57, 90% .35-.71),
  `.horizon/trade-cats-t3/RESULTS.md`.
- **Streamer**: the week's one claim, `rank_moves` vs league-average totals; after a trade the open spot is filled from the
  baseline's best 15 adds. `slot` = all-play(after + claim) - all-play(base + its claim) - `swap`, counted at
  `STREAM_CAPTURE` (see `trade_finder_cats.py`). A claimed player kept in later weeks is not modelled.
- **Funnel**: (A) additive weekly stat totals, no lineup crowding, every room-accepted combination, keep 300 / 800 (2 for 1 /
  3 for 2) -> (B) exact `Week.team` sides of both rosters, the partner's room-cheapest cut, partner all-play may not drop, keep
  24 / 48 -> (C) streamer + the partner's best cut.
- **Funnel recall** (`.horizon/trade-cats-t1/funnel_check.py`): stage B tests the partner with his room-cheapest cut, stage C
  with his best, so a deal he takes only with his best cut can be lost before C. T1: top 8 = exhaustive for two anchors;
  the third lost 4 of 8, all negative keys (never shown). T2 re-check (2026-12-22, WSOP, 6 of the board's 8 anchors, 2 for 1 only;
  outputs `.horizon/trade-cats-t2/`, `run_funnel.sh`): **no shown 2-for-1 row lost**. The one positive row (+0.0059) was kept;
  every miss had a negative key (one anchor's true best, -0.039, lost; the funnel's best was -0.053). 3 for 2 (2026-12-22,
  WSOP, the board's own arguments: scrubs kept, 10% bar, top 12; the two anchors holding 21 of the board's 27 shown 3-for-2
  rows; `.horizon/trade-cats-recall3/funnel_check3.py`, outputs there): **no shown row lost**, the funnel's 12 = the
  exhaustive 12 on both (~11,600 room-accepted each; funnel 6 s vs exhaustive 644-691 s). No width change.
- **Timing**: one search 5-12 s; a cold CLI anchor 15-23 s (context 6-9 s); the board reuses a warm context (`CTX_TTL`).
  Board (CLI, 8 anchors x 2 sizes, cold): 71 s.
- **Offer board**: no season odds (points/Yahoo only): rows rank by the engine's key (above), read `+0.025 wins/wk` (tooltip d cats/wk).
  Scrub = an unflagged player of mine whose VALUE (max of projected and last-10 with 5+ games) is under the projected VALUE of
  the best healthy free agent not on waivers (`keepers.keep_rule` is points-only); no 1.25 margin (a z-value, not FPTS).

## Offer board (`trade_board.py`, `season_odds.py`, `/api/trade-board`, Trades tab)

Owner 2026-12-08: the best trades that gain me a roster spot without offering a scrub, kept as a list to work through. It
replaced the player-hunt Trade Finder page (`/api/trades`, removed: "I don't want to hunt for specific players I want to hunt
for the best"). One line per offer: Offer, ✕ (declined), partner as the manager's name (`fantasy_teams.owner_name`, team
name when Yahoo hides it; served live as `owners`), an activity tag (`manager_activity.py`: a lineup move = a player on
the team two days running whose slot changed; Yahoo never moves slots itself, claims/trades alone don't count; last 14 days
from Yahoo daily rosters, cached in `.cache/daily_rosters/<league>/`; `inactive` = no move, `sets n/14d` = 3 or fewer; built
into the board payload as `activity`, Yahoo leagues only (None elsewhere: no tag); owner 2026-12-09: an offer to a clocked-out manager goes unanswered; owner kept both levels; `Inactive n` button shows the hidden
offers to inactive managers, board and search, pending/accepted always shown), give → get, then `they see` (the partner's gain in the room's view:
market.they / what they give, cut included (tooltip: get, give, cut), red under the 10% bar, on every row; owner 2026-12-08: show what they'd see, not only our numbers) and the
`playoff pts` (`odds.playoff_fpts`, my points a week in the playoff
weeks; owner 2027-01-01, to skip offers that only help the seed), then my `title` odds now → after, both as % (green/red; owner 2027-01-01: a bare +8.7 didn't read as title odds, and 2026-12 an
after figure alone read as a gain), `them` = their change (red when it feeds the partner); absolutes in the tooltips (owner read 11.1% as a gain when it was down from 14.0). Offers that don't raise my title odds
are hidden, pending/accepted ones excepted (owner: "why are we presenting trades that make me worse?"). Sendable | All switch: Sendable
hides open offers sharing a player or the team with a pending one. Every candidate gets season odds (a pending offer ties up
the best ones, so the rest must be rated; build ~10 min).
Player box: typing filters the cached offers instantly (any player in give or get). The nightly board keeps only the best ~12
per anchor of mine, so most targets have no cached offer; picking another team's player exactly offers
"All offers for X": POST /trade-board/search -> `python trade_board.py <league> "<player>"` hidden (`find_trades(want=)`, one
pass over my whole roster per size, every get combination holds him; season odds on the best SEARCH_RATE 12 by FPTS/wk, the
rest FPTS/wk only), ~2 min, `.cache/trade_board_<league>.search.json`, shown above the board unfiltered (no title-odds bar: a
search answers "is there a good one"). One anchor at a time took 3 min (each call re-plans my baseline). The endpoint only
takes `search_targets`: another team's active player, not Out, with a game this season (an IL'd/Out/statless one can't be
priced: a minute's wait for a false "none"). A search is stale (button back) when any roster changed since it ran. An offer
sent from a search keeps its row on the board.
- **Scrub** = my player `keepers.keep_rule` does not keep (see lineup-optimizer.md "Do not drop": no flag, keep value under 1.25
  x the best free agent off waivers by projection and last-10 form, not new to his team): a partner gets that for free. Never
  offered (except when drops are due, below); the page shows the line. Kept = offerable (owner 2026-12-08: "if I'm hesitant to drop it means it's worth something
  more than a streamer to someone").
- **Drops due** (owner 2026-12-30: "I'd like any trade to offload some guys"): IL players who play in the sample weeks
  (`returning`) + actives exceed the roster. Then `find_offloads` adds 2-for-1 / 3-for-2 offers: one pass giving scrubs
  only besides actives (30 / 15 rated), then one per returner with him in every offer (20 / 10 each, so none crowds out
  another). No returner is exempt, stars included (owner 2027-01-01: "I just wanted them in the trade algorithm not exempt";
  the title-odds filter decides). Ranked by my roster's top-N sample-week value;
  the room bar and `with_forced_drop` cut apply, the partner-lineup rule does NOT (shown red as `lineup -N`: most
  weaken the partner). Points leagues. Why: "never offer a scrub" assumes he is free to anyone, but a forced
  drop gets nothing.
- **Yahoo button** (owner 2027-01-01: "opens in Fantrax or yahoo with the trade ready to click send"; `yahoo_links`, on each
  row as `url`, written by the build): `/nba/<league>/<my team>/proposetrade?stage=3&mid2=<partner>&tpids[]=<mine>&tpids2[]=<theirs>`
  is Yahoo's review screen with "Send Trade Proposal"; a GET of it sends nothing (no pending trade after, checked 2027-01-01).
  Web page checked; the phone app (which claims `/nba/*/*` links) is untested.
  It does not mark the offer Offered. An offer that needs my drop (a player given from IL frees no active spot:
  `forced_drops`, the pricer's least valuable, shown as `you drop X`) links to `stage=4` with `dpids[]`: at stage 3 Yahoo
  shows "Players to Drop", and its Continue with nothing ticked just reloads (owner 2027-01-01). Fantrax has no staged link for us: its only one is the Assistant GM trade tab
  (`/fantasy/league/<id>/assistant-gm?tab=trades&team=<id>&with=<id>&give=<scorerIds>&get=<scorerIds>`, then its Propose
  Trade), which answered "Victor is not yet available" on both leagues that day.
- **Sent offers mark themselves** (`record_pending`, owner 2027-01-01): the hourly Yahoo sync, the long pull-down and my-roster
  refresh (which the tab calls on opening and on return) read `transactions;type=pending_trade`; each offer I proposed becomes
  `offered` (`sent_market.yahoo` = its key), and what it ties up (its players, my drop, the partner) is greyed, not hidden.
  My ✕ on a listed offer stands. One no longer listed: accepted if the rosters show it, else `declined` with no `sent_share`
  (rejection, expiry and withdrawal look alike, so no bar learns); it turns accepted if the rosters show it later. The
  "Mark offered" button writes only on this machine (public site is read-only).
- **Candidates**: `find_trades` with every non-scrub as the anchor, 2 for 1 and 3 for 2, scrubs as `keep`, `min_market` 0.10,
  overridden per manager by `bars`.
- **Per-manager bar** (owner 2026-12-09: "dependent on each owner"; `partner_bars`, judgement, not fitted): marking an offer
  Offered stores what they saw (`trade_offers.sent_share` = market.they / market.get from the board/search cache, else
  `evaluate_trade`; `sent_at`, `sent_market`); back to open clears it. Offered then ✕ = they said no at that share; accepted =
  yes. A no at s lifts his bar to s + `BAR_STEP` 0.05; a yes at a caps it at a; a no at or above a share he took is about the
  players (ignored); clamped 0 to `BAR_MAX` 0.30; no answers = 0.10. The build filters with it (`bars` in the payload) and
  `/api/trade-board` serves it live, so the page's red "they see" uses each manager's bar (tooltip "needs"). Once ~10 offers
  are answered, refit the league bar from `sent_share` + status. ✕ on an Offered row is the only way to record a no; clicking
  Offered again (back to open) wipes it. The two rejections from before tracking (sent Dec 8) were backfilled (the Crash one at
  0.10, the bar it passed when sent; `sent_market.backfill` says how).
- **Pickups in the season view (2026-12-23; lineup-optimizer.md "Pickup rates"):** every team adds its
  expected pickups' FPTS (mine every claim, others their habits) to each week left (actual FPTS, so no ratio or injury noise on them; `SeasonOdds.pickups`).
  What the finished weeks' pickups added (`season_adds` less this week's `adds_used`, x that team's per-claim value, over those weeks' days) comes
  out of their scores before the real/model ratio,
  so they are not counted twice and `SHRINK` no longer flattens pickup habits. Finished weeks can't tell this from the old
  way (next week's score against the league, RMSE 183.2 -> 181.1 shrunk, 142.3 -> 143.2 unshrunk); built on the owner's ask. Courtside that
  day: title and playoff odds moved under 3 points for every team (with mine at every claim, .125 -> .167 title, .75 -> .81 playoffs; the median raw ratio reads .93).
- **Ranking**: `season_odds.SeasonOdds` (`league.missing('season_odds')`: points, playoffs, platform scoreboards, so
  Yahoo today): 40k seasons from Yahoo's scoreboards (record, points for,
  schedule, the week under way), each team's weekly model x its real/model ratio shrunk halfway to the median, playoffs reseeded
  or fixed (`playoffs.reseed`), `playoffs.byes` top seeds skipping round 1, one round per playoff week.
  **In the playoffs (2026-12-31, `_bracket`)** the field, finished rounds and the round under way are Yahoo's; the ratio's model side is the
  playoff weeks left. Before, it was nan and one team read 1.0. Yahoo's consolation flag misses the 3rd- and 5th-place games (they
  read as playoff games), so who is still in is tracked from the results; a tie with no Yahoo winner goes to the higher seed. Checked on 2025-26's real
  bracket (6 teams, 2 byes). During the final no move has a title value: no week is left to price. Every player at his own availability (`availability.py`, passed to the week model as
  `Week.use_rates(season=True)` -> `player_week_games(avail_scale=)`), not the flat 0.86: his games-played rate shrunk with 20 team games,
  scaled so rostered players average 0.86; proven back-to-back resters (4+ second nights, sat 2/3+, other nights 70%+: LeBron,
  Embiid, George...) x0.79 on second nights. Validated on 2025-26 (Oct-Dec predicting Jan-Apr): Brier 0.2081 vs flat 0.2192; a
  league-wide b2b discount is worthless; detail in the module docstring. The weekly pages use another version (long absences cut): lineup-optimizer.md "Own play rate".
  Known optimism, not corrected (owner's review open): a late debut (10+ team games missed, 18+ MPG) reads .99 of a regular but plays
  .81 of his remaining games judged 3 games in (n 204), .85 judged 8 in (n 154), the same whether he missed 10 or 40; counting every miss
  is far too harsh (2016-26, `.horizon/late-debuts-2026-12/late.py`).
  **Roster limit** (`SeasonOdds.held`, 2026-12-22; don't remove): each future week a team holds `roster.size` players plus
  IL spots for those out all week. Who sits is one order for the season, `bench`: each time the player whose loss costs the
  fewest model FPTS over the weeks someone has to sit (2026-12-26; was projection x availability, which ignored schedule
  collisions; not every week left, or a long absentee's weeks out bench him first). Removing a player and adding nobody
  should not add points: it did for 10 of Courtside's 211 (up to +171 a season, NSY +88), now 7 (up to +90), none of
  NSY's; single weeks can still rise. Only each team's own strength uses this order; what a move or a trade adds is priced by `roster_worth` (next). Without the limit IL
  returners were free depth: Courtside's
  median real/model ratio went .89 -> .97 with it,
  and good 2-for-1s had read as near break-even.
  **Per trade (2026-12-31): each side = `roster_worth` of the roster after, less today's** (lineup-optimizer.md "Title values"): who sits is
  chosen on that team's own title weights, spots left open are streamed. A freed spot's streaming is inside it: don't add the finder's `slot`.
  Mine streams up to 3 spots. The partner (`RosterWorth.of`) has his own weights and his `pickup_rate` a week, at most 3 (1.4 = the second
  pickup at .4; "Pickup rates"), so a manager who never streams isn't priced as if he fills spots. Who he cuts is the pricer's choice; the
  row's `cut` (the finder's) only feeds `they see` and `lineup -N`. Taking `cut` off first moved my number .12 at most. A man who sits is on
  nobody's wire; traded players are on none either. A team that wins under ~1 in 10,000 seasons weighs its weeks alike (`NO_HOPE`: one lucky
  simulation had put all of one team's weight on 2 weeks). Before (`trade_deltas`: plain-points order, partner never streams, spot at 0.71 x `slot`)
  against now, same model and 193 offers: with drops due (my side was already priced so) the same order (rank correlation .999), 1 of the top 15
  changed, partners' gains .16 of title lower on average, up to 3.2 for one who makes a pickup a week (the extra body
  takes the pickup's spot). With none due .94, and offers read up to 3 points better for me (the open spot counts ~70 FPTS a week, was ~37).
  The search equals or beats brute force on the 5 rows that moved most. Build time unchanged; the partners' week weights are ~90 s of it.
  The streaming capture 0.71 (`claim_planner.STREAM_CAPTURE`; the week plan's) was measured,
  not assumed (owner asked whether "half" was justified; it was a guess): Courtside through Dec 20, every claim off the wire (a
  player on nobody's roster the day before) from Yahoo's daily rosters, real counted FPTS while he stays rostered minus the
  dropped player's real games x his active share, vs the same from last-10 FPG = 0.71 (90% 0.55-0.87, 166 claims; 0.74 on the 140 through Dec 7); NSY 0.65 on
  23. Losses: streamers benched (~13%), dropped players beating their last-10 (~11%). Traps that bit: counting the added
  player's games after he is dropped again (0.56, wrong), pairing adds with drops in set order (seed-dependent). Re-measure: `.horizon/courtside-standings-2026-12-08/streaming_capture.py`.
  Pending (`offered`) offers the search no longer finds (the room re-priced a player) are scored by
  `trade_finder.evaluate_trade` so they keep their numbers. The partner's title chance before/after flags a trade that feeds a contender.
  It lowers `lineup_optimizer.RETURN_MIN_CHANCE` to 0 (a season view must count March returners), so it only runs in its own
  process: the API starts `python trade_board.py <league>` hidden (~10 min), writes `.cache/trade_board_<league>.json`.
- **Statuses** (`trade_offers` table; `sent_*` per the bar above): open, offered (sent: the page hides every open offer sharing one of my players or the
  partner, so what's left can go out at once), declined (ticked), accepted (auto, ONLY for an offered row, when my roster holds
  the `get` and none of the `give`: a smaller deal inside a bigger one that landed passes the same test; an accepted trade's
  players stay tied up). An offered/accepted row a rebuild dropped is re-added from the table (`gone`) so it stays tied and capturable. A board built on other rosters is `stale`; a stale or missing one rebuilds itself at most every 6 h, Rebuild forces it.
- **Nightly**: pure math, no LLM. `daily_leaders._after_stats` (the nightly stats refresh's `on_done`) calls `trade_board.nightly()`,
  which rebuilds every trade-finder league's board on the new stats; the page only reads the cache. A nightly build that dies, or a
  night that can't start them, sends a push, and one when it works again (the page would just keep the old board: 3 days in December 2026); a run that never logged `done` keeps its log as
  `.cache/trade_board_<league>.failed.log`.
- Player-level results stay out of this public doc (`.horizon/courtside-standings-2026-12-08/`).
