# Lineup Optimizer (the Matchup page): where things are

Read this first; it is a map. The rules and model are in `leagues.md` "Weekly matchup model", "A week under way",
"Mid-week pickup timing", "Pickups", "Stage plan"; the page design is in `frontend.md` "Matchup page".
The optimizer is NOT a lineup-setting tool: it projects this week's head-to-head and ranks free-agent claims (add + drop + claim day).

## Map

| Piece | Where |
|---|---|
| Week model (schedule, opponent, free agents, remaining games, claim days) | `lineup_optimizer.py` `Week` |
| Rank pickups (one `Move` per candidate: best drop + day) / greedy claims | `rank_moves` / `best_moves` |
| Guillotine stage plan, ranked by P(cut) | `plan_stage` + `StageCut` (`/api/stage-plan`; leagues.md "Stage plan") |
| `/api/analyze` payload, `/api/pickups` payload | `get_matchup`, `get_pickup_candidates` (routes in `backend/app.py`) |
| Platform's own played lineups (canon) | `canon.py` (shape, provider registry, TTL cache, back-off, concurrent day loop) + providers `fantrax_canon.py`, `yahoo_canon.py`; used by `Week.team(canon=)`. A new platform = one module with `PLATFORM`, `fetch_day`, optional `period_totals`, `canon.register(...)` |
| Played games, live pro-rating, tipped games | `week_actuals.py` (`WeekActuals`, `game_left`); slates from `daily_leaders.slate` |
| Per-player games, lineups, category totals and chances | `player_stats.py` (`player_week_games`, `fill_slots`, `team_week_totals`, `category_win_chances`) |
| Claims already used this week | `fantasy_team_helper.claims_left` (Yahoo only) |
| Per-day minutes factor (week minutes clock + teammates out / back, ESPN return dates, tonight's sheet) | `role_minutes.factors` via `Week.minutes_factor(suffix)`; on FPTS use `Week.points_factor` (adds star shots, rotation.md "Star shots"); model in rotation.md "Role-aware minutes", clock in projections.md "Week minutes" |
| Week plan (ILP: adds, drops, IL moves, claim days; Yahoo daily points leagues) | `claim_planner.py` (`week_plan`, `solve`, `score_judge`, `keep_values`), `/api/plan`; drawn by `components/matchup/Moves.js` |
| Week plan's memory (no swap on a tie) / "now" or "by <tip>" on each add | `plan_hold.py` / `claim_timing.py` |
| Free agent form scan (terminal: last-3 / last-5 vs season, missing teammates + ESPN return dates, keep, claim day, my weakest; `--player` / `--without`: named players, split by a teammate) | `pickup_scan.py` |
| What the page draws beyond totals: days, nights, a player's nights, claim options | `matchup_view.py` ("Matchup page payload" below) |
| "Add on Yahoo / Fantrax" buttons, and submitting from them | `components/matchup/platformLink.js`, `submit_pickup.py` ("Add links" below) |
| Page | `frontend/src/components/LineupOptimizer.js` + `components/matchup/`; API client `services/api.js` (`analyze`, `getPickups`, `getPlan`, `getStagePlan`) |
| Crowded day: who to start (top of the Tonight tab on a conflict day; any daily-lineup league) | `start_day.py` (`status`, `lineups`), `/api/start-day[/status]`; `components/StartDay.js`, tab logic in `App.js` |
| Terminal | `python lineup_optimizer.py <league> proj [moves] [plan]` ; `python claim_planner.py <league>` |

## Traps

- Previews are real `/api/analyze?add=&drop=&day=` calls; the page never does model maths (only the week-win chance, Poisson-binomial).
- Mid-week the played part is the platform's own (`canon.py`: Fantrax via `fantrax_canon.py`, Yahoo via `yahoo_canon.py`: one `teams/roster;date=D/players/stats` call per day gives each team's slot that day and Yahoo's points; BN/IL player-days don't count, so a player picked up mid-game, who lands on the bench, no longer brings points he scored for someone else, Hyland 2026-10-30). Only player-days the platform counted AND the player played are listed (a Yahoo starter with no game has every stat `-`: leaving him in zeroed today's projection, because slots read as full). A starter with no line (Fantrax: in `scorerMap` ACTIVE, not in `statsMap`) goes to `Canon.waiting`; once his game has tipped `Week.waiting_starters` counts his slot as taken (Raynaud, 2026-12-21: C read as open for his first minutes and the plan filled it). Canon unreachable today: the week plan holds the slot of each Yahoo stored-lineup starter (`yahoo_lineups`) whose game has tipped (`build_instance`; the `lineup_of` guess sees only players with a line); no stored lineup either and a game of mine tipped: `week_plan` warns. Same `Canon` shape; `Week()` loads canon and ESPN slates side by side (cold ~9 s Yahoo / ~3 s Fantrax, warm ~0.4 s; `daily_leaders.slate` holds one global lock across its fetch, so threading the slate days buys nothing); refreshes of the Yahoo token / Fantrax cookie are locked because days fetch on 4 threads. See leagues.md "A week under way". `progress.canon` says whether it applied; `/api/analyze`'s `canon` block (Fantrax only) diffs our played totals against Fantrax's. Checked 2026-10-30: our Courtside total = Yahoo's scoreboard (1003.45).
- **Waiver = yellow, free agent = green (owner 2026-11-08).** "Free" in code means not on any team, so waiver players read as free agents. Every place that marked a player free now shows a yellow `WaiverChip` (`components/WaiverChip.js`, "W Tue") when `waiver_until` is set: Daily Leaders rows (`daily_leaders` `waiver_until`, free rows only), the player card (yellow "Waivers: clears Tue" in place of the green "Free agent"), the pickup rows (`waiver_from`) and the plan's FAAB "bid" chip. `fantasy_team_helper.get_waiver_ids` is the by-id source; the Available filter still includes them.
- Yahoo waiver players: `pull_yahoo.py sync` stores the day they clear in `league_player_flags.waiver_until`; `Week.first_claim_day` is that day (Yahoo's `waiver_date` = `display_date`, the date the UI shows; the API has no processing time, and the owner saw PJ Washington available Nov 10, 2026; a +1 guess was tried and reverted). `add_days`, the pickup rows' `days` and `claim_planner` all use it. A plain free agent: now. Pickup rows carry `waiver_from` (Yahoo's date, not clamped to the week; null for a week that starts after he clears, when he is a plain free agent); the card shows a yellow "W <day>" chip. The what-if (`/api/analyze?add=`) starts the claim on the latest add's `first_claim_day` and echoes it as `what_if.day`: Yahoo makes a waiver claim's drop when the claim processes, so the drop keeps his games until then. A player is on waivers through his clear date itself (`>=` in `get_waiver_dates`; the plan's `on_waivers` compares against the planned week's first claim day, so a future week sees him as a plain free agent once he has cleared). Stale until the next sync.
- Injuries: `players.injury_status` is Yahoo's status for every player, refreshed by the hourly Yahoo sync. O / INJ / OFS (out for season; `fantasy_team_helper.OUT_STATUSES`) = out all week (`get_injured_players`; the owner's hand flags are ignored here). P / Q / D / DTD / GTD = may play his next game only, at `DAY_TO_DAY_CHANCE` (.9 / .5 / .2 / .5; guesses; Yahoo's status at tip is already logged per game in `rotation_picks.injury_status` since 2026-11-04 (join `game_lines`): 2026-11-04..12-07 played P 8/8, Q 31/67 (.46), DTD 73/128 (.57), D 0/2, too thin to move the guesses; re-measure mid-season) via `player_week_games(doubtful=)`. A player the NBA lineup sheet confirms as tonight's starter is dropped from that list (`nba_rotation.tonight_doubtful`, server only; Inactive-tonight is NOT fed in: wrong-day trap, rotation.md "Round 3"). **Return dates (2026-11-16):** an O/INJ player ESPN lists Out with a return date plays from then on: `Week.returning` (`lineup_optimizer.returning_players`) = 1 - `role_minutes` `Season.p_out` per game from today (long date: SLIP spread; short date: >= .85 out before it, the streak table for his first game on/after it, then ~.75 to play for 20+ MPG players (`back()`, rotation.md; lower bands use their own tables, unscored); tonight's sheet wins), games under `RETURN_MIN_CHANCE` .5 set to 0 (a long shot keeps his full-score rank in the daily layers and would push a healthy bench player out). `player_week_games(play_chance=)` scales each game like a doubtful one; he stays in `week.injured` (IL eligibility, the IL strip), `unavailable` is injured minus returning. The week plan's v[t] carries the same chance (`PlayerData.back`/`plays`), so ILP and judge agree: Courtside 2026-11-16, Kyrie Irving (short date Nov 18) IL'd Monday, activated Saturday; now 1216 -> 1260 FPTS. No ESPN date = out all week, as before. **Out free agents (owner 2027-01-02, "pickups only"):** in daily-lineup leagues `Week.available` adds to the healthy ones every unowned Out player with an ESPN date and a game this week at .5+; he can be added only from that game (`add_games` / `add_days`, the ILP's `first_add`), priced in title chance like anyone else (`title_odds._worth`), and never sets the market or the replacement level. Courtside 2027-01-02: Terrence Shannon Jr (Yahoo O, questionable) became an add of the plan. The page's free-agent search stays healthy only (its strip draws every team night). Tonight's list shows a Yahoo-Out player ESPN has as a game-time decision once "Likely to play" is off (he is at 50%, like Yahoo's Q). Not covered: no ESPN date, stashing one in IL before his return, weekly-lineup starters (`best_starters` skips the injured), the Start tab (`start_day` skips them).
- **Games x/y under a score (2026-11-10):** `games_total` = games played + every scheduled game still to play that fits the slots with NO availability, injury or minutes discount (`Side.scheduled`, a second `player_week_games` call), because that is what Yahoo's "Games Played" total counts (Courtside week Nov 9: Yahoo 8/45 and 7/44; the old expected-plays total said 41/40). `plays` per player stays the discounted expectation.
- Minutes factor (2026-11-03): `Week.minutes_factor(suffix)` = `role_minutes.factors` over the WHOLE week's schedule (not `remaining`: `score_judge` narrows that per day), cached per suffix; `Week(role_minutes=False)` switches it off. `player_week_games(minutes_factor=, effective={})` scales what each game adds to his stats (into `effective`, which `Week.team` passes to `team_week_totals` as the stat games, real games as `games_played` for wins), never the game count, wins or `plays`; in daily leagues a day with factors re-sorts that day's lineup by score + (f - 1) x |score|. `claim_planner` puts the same factor in `v[t]` (`PlayerData.mf`, also in the `_split_doubtful` copies and the IL d* copy), so ILP and judge agree (checked: Reed v = FPTS x factor on both of his games). CLI runs read MySQL (`injury_reports`, `depth_charts`, `game_lines`); only "tonight's sheet" needs the poller. No model / no data = {} = every game at his usual minutes. Add budget, add windows and IL logic are untouched (Courtside 2026-11-03: 5 adds either way, 3 of them the same; the judge scores with the factor too, so its FPTS are not comparable across the switch). Evidence it picks better: rotation.md "Streamers".
- Do not drop: `league_player_flags.undroppable` (per league) keeps a player out of every drop (`rank_moves`, `best_moves`, `plan_stage`). Yahoo's can't-cut sets it in the sync; the owner sets it by hand with the locks in the page's roster (`PUT /api/undroppable {player_name, undroppable}`, this machine only). The sync never clears a hand flag. Flags are per league: lock a player in each league he is yours. IL players have a lock too (the week plan honours their flag). On top of the flags, `keepers.keep_rule` keeps my players it calculates as too good to drop (points leagues; `rank_moves` via `get_pickup_candidates`, `plan_stage`, the week plan; the locks show only the flags): keep value = max(projected, last-10 FPTS/g with 5+ games) >= 1.25 x the best free agent off waivers, or fewer than 5 games for his current team (a trade: `game_lines` team change, or `players.team` differs from his last game's team = traded, not yet played: 0; `teams` codes PHO/BRK/CHO map to the log's PHX/BKN/CHA). The CLI `moves=true` path uses it too. Owner 2026-12-08: "Spencer is actually good, look at his recent games", "Green is an experiment because he just got traded"; Green 33.5 projected alone is a streamer. 1.25 is set on those calls, not fitted (no Yahoo transaction log). Measured that day: flags-only suggested dropping Spencer (38.0 last 10) in 5 of 40 pickup rows; the rule keeps him, Green (1 of 5 games for NOP) and Bailey, and leaves Turner, Reed, Poole, Bassey, Dieng droppable. **Checked against the owner's hand flags (2026-12-11; owner: "I instinctively just dont drop players that are
  good", wants the model to say who instead of a hand list):** the rule alone keeps all 6 rostered hand-flagged Courtside
  players (Bailey 34.9, Peterson 36.4, Embiid 48.3, Irving 43.3, Castle 50.1, Edgecombe 40.4 vs line 32.13), and three week
  plans (the current week, Dec 14, Dec 21) with the hand flags removed drop none of them. A 14-day "slump" term (best last-10 within 14 days) was
  tried and dropped: today it only added Reed (27.8 proj, 30.5 last-10, never flagged), and no replay shows a hand-flagged
  player lost without it (`player_projections` keeps no history, so past weeks can't be replayed with their projection).
- IL on the page: a player with NO Yahoo tag still in IL freezes the lineup and blocks adds. The page never says so, under the moves or on a night (owner, 2026-12-27: they know); the plan's "<name> back" line is all it shows. Where no plan speaks, my O/INJ/OFS players on the active roster read "out: to IL" while a slot is open (`il_slots` = the league's `roster.il_slots` rule, the planner's K too).
- Claim day: waiting costs (owner 2026-12-24, "later moves are not free"; before that, ties went to the latest day): `rank_moves` takes `CLAIM_WAIT` 0.001 categories a day off a claim for each day past his first claim day, in the day choice and in the ranking (`Move.key`/`gain` stay plain). So a pickup who only starts tomorrow reads "today" unless the drop's remaining games are worth more than the wait. The size is a chosen small cost, not fitted; the top row was the same player with and without it in 12 league-weeks (2026-12-24). The week plan has its own (`WAIT`, below).
- A claim is assumed to take effect at once (a waiver claim, and its drop, on his waiver date); a player in a started game can't be dropped that day.
- Claims left: Yahoo leagues from the sync's pickups used; Fantrax leagues ask Fantrax live (`fantrax_canon.claims_remaining`, "Claims Remaining (Week)", current week only, 90 s cache; any other week or no answer = the full allowance). Guillotine showed 1/1 while Fantrax said 0 (2026-10-29).
- Week shown (owner, 2026-12-08): always the current week until 11 pm local on its last day, then the next (`defaultWeekStart`), whatever claims are left. The old jump to next week when claims ran out read as "opens on the wrong week" and is gone. A hand-picked week is never stored (a stored one came back stale on later visits); older builds' stored `week` is dropped.
- To test a mid-week state without waiting for one: build `Week(league, ws, we)`, set `week.actual = WeekActuals(ws, we, today, fake_slate, norm_name)` and `week.remaining, week.day_weights = week.actual.remaining(week.schedule)`, then call `rank_moves`. Compare against a brute-force drops x days search.
- DB rosters and injury flags go stale between syncs (`pull_yahoo.py sync`, `pull_fantrax.py rosters`); sync before judging a ranking. Exception for MY team: pages load the DB roster first, then `useRosterRefresh` calls `POST /api/roster-sync` (`live_roster.refresh_my_team`: Yahoo roster + IL + pickups used, Fantrax roster; Fantrax's roster and claims-left share one `pull_fantrax.roster_info` call, cached 15 s; one platform call, 15 s throttle per league, silent fallback to the DB); every /api response carries `X-Roster-Version` (`live_roster.version`: a checksum of my stored roster, IL and pickups used, so a pickup the hourly task wrote first counts too), and a page (Lineup Optimizer, Week plan, Trade Finder) loaded under another one reloads in place (no blanking). The platform wins and the DB is its cache. When the platform can't be read (saved login expired, site down) the DB copy stands, `/roster-sync` answers `status` and `RosterStatus` shows one amber line; an expired login also pushes once per PLATFORM via Pharos `incident` (re-pushed after 12 h; every good refresh sends the all-clear so a recovery is never missed; test scripts must stub `pharos.incident`/`pharos.send` first: a reviewer once phoned the owner 3x); a failed refresh is not retried for 60 s. The hourly tasks remain for every other team, free agents, waivers, positions and the transaction log, and keep the DB warm when the app is closed.
- Not yet looked at in a browser by the owner as of 2026-10-26; verify with endpoint probes and the build, not a screenshot.

## Add links (owner 2026-12-28: a button on each pickup that gets as close to doing it as the site allows)
- Also on Tonight's free agents and the Matchup page's "Find a free agent" (owner 2027-01-01): always the link, never the Tailscale submit, since no drop is picked there.
- **Yahoo:** `/nba/<league>/addplayer?apid=<id>&dpid=<id>` is the confirm screen (stage 2) with add and drop filled (seen with one GET for a free agent; a waiver player adds one field, `faab`). A GET changes nothing. Drop only when he is on my roster now (a planned drop not yet added is left for Yahoo to ask). Ids: `players.yahoo_id` (`pull_yahoo.py sync`), sent as `/api/analyze` `yahoo_ids` (Tonight: `/api/fantasy` `yahoo_id`). No id = no button (Yahoo's name search doesn't filter from a link).
- **Fantrax:** no add link exists (their claim is a dialog); the players list takes `;searchName=` (checked against `getPlayerStats`, not yet in a signed-in browser). Search without Jr. / III: Fantrax's names carry none and "Tim Hardaway Jr." finds nothing.
- **Phone:** both domains are claimed by their iPhone apps (`/.well-known/apple-app-site-association`: Yahoo `/nba/*/*`, Fantrax `*`), so the same link should open the app. Not verified on the device; whether Yahoo's app reads `apid`/`dpid` is unknown.
- **Submit (owner 2026-12-28: "allow submit on tailscale").** On a `*.ts.net` page the button is "Add": it asks with both names, then `POST /api/submit-pickup` sends it (`submit_pickup.py`: `prepare` gives a token, `confirm` spends it; who may call: ops.md "Tailscale"). Anywhere else it stays the link. A drop the plan has yet to add keeps the link too.
  - **Never sent for real as of 2026-12-31** (no Yahoo POST, no `createClaimDrop`): the first press is the owner's. The site's answer to the last one is kept in `.cache/last_submit.json`.
  - Once only: a token works once, 2 minutes, for its own add / drop / bid; the same add + drop is refused for 3 days after a try (`_sent`, gone on an API restart and unknown to the terminal: a waiting claim leaves both players looking unmoved); the POST is never retried or redirected (don't route it through `pull_fantrax.call`, which asks twice). Success is the site's own record (Yahoo: the move in its transaction list; Fantrax: a lone `EXECUTED` / `ACCEPTED_WAITING_FOR_CLAIM_RESOLUTION`), all else reads "unknown, check the site".
  - A FAAB bid is the model's (`waiver_bids.prices` `bid`); with none to quote (category leagues) it refuses, since `tops` can be the whole budget.
  - Yahoo: the form behind the link above, posted with its own fields. It may send scripted page loads to sign in: the fix is the owner signing in to Yahoo in Firefox. Each press loads one page.
  - Fantrax: slot and status come from `getClaimDropConfirmInfo` (their site's read before its Submit button exists; it changed nothing when called with no claim left, 2026-12-31).

## Sim audit (2026-12-21): what was measured
- **Weekly noise is right.** Points: a team's 7-day score swings 214 FPTS around its own mean, but 113 once the league-wide week effect is out too (weeks 2-8, 10 active teams); the season sim uses about 146. Don't raise `NOISE_X` off the 214. Categories: real SD of one side's weekly score 1.6 (9-cat), 1.8 (11-cat) vs 1.6 assumed.
- **Own play rate (owner 2026-12-22; `availability.rates`, `Week.use_rates`).** An untagged player plays each later game at his own rate: games played this season, shrunk with 20 team games to the rostered mean, scaled so that mean is 0.86. A finished absence of 5+ team games counts 0.15 a game (`GAP`, `CLOSED_MISS`): he is back from it. Tagged players (O/INJ/Q/D/P/DTD) stay on flat 0.86 x the tag's chance, where the own rate was no better. Tonight: regulars 0.99, under 20 minutes his own rate. No game this season yet = flat.
  - **This season, real tags** (Nov 9 - Dec 20, untagged, n 3,319): Brier .1033 flat -> .0965 (-.0069 [-.0103,-.0040]); 20+ minutes -.0035 [-.0053,-.0019], under 20 -.0182.
  - **Counting long absences in full is worse than flat** for a player who is back: 2023-25 Brier .1118 vs .1106 flat vs .1071 with them cut (57,854 games, 10+ min, played his team's last game); after a 5+ game absence .1513 / .1404 / .1332. Don't drop the cut. The season view (`season_odds`) counts them in full on purpose: over months the injury-prone do miss more (availability.py).
  - **Past seasons don't earn a place** (owner asked): shrinking to his last 3 seasons instead of the league mean is worth .0003-.0004 in 2023-25 (.0008 in weeks 1-6) and nothing on this season's tags. A minutes-based prior is worth .0006, all of it under 16 minutes. K 20 and 0.15 were fit on 2016-22. `.horizon/play-rate-history-2026-12/`; the flat-vs-own test is `.horizon/availability-backtest-2026-12-22/`.
  - **The planner:** the rate sits in `v` (`PlayerData.rate`); `Instance.cover` (0.86 x my healthy active players' mean rate over their games) sets how often a starter is missing for the bench's layer weights (`layer_coefs`), or the 10th man is overvalued.
  - Still open: day-to-day players played ~.75 vs .5 assumed ("Calibrate Day-To-Day Play Chances"); the 0.86 level is a little low (untagged .884 played, .872 predicted).
  - Known and left (review 2026-12-22): about 70% of this season's gain is the 200 untagged rows whose player missed his team's last game (those who played it: -.0019 [-.0039,-.0003]), and the 2023-25 proxy leaves that group out. In all-UTIL leagues the judge's later days still rank the bench at flat 0.86 cover (`_lineup_chance`; at most 0.06 games). The season view still reads second nights missed inside an injury as rest (`B2B_FACTOR`); the week view does not.
- **Fixed from it (2026-12-21):** a Yahoo-Out player with no ESPN date gets the absence table's chances while at most one game has been missed (55% of 24+ minute players on a first night Out played the next game, 75/136; 66-68% the ones after), longer is out all week; a day-to-day tag counts for a later week only when he has no game before it; `plan_stage` ranked by weeks won (P(cut) since 2026-12-22, leagues.md "Stage plan"; `StageCut` draws each category on its own, so its week is narrower than the 1.6 measured above); the plan's win chance allows for both sides ("Week plan").

## Matchup page payload (`matchup_view.py`, 2026-12-26)

- `view` (`week_view`), on `/api/analyze`, its category what-ifs and `/api/plan` (there under the plan's own rosters): `days` = every day of the week, each side's points `got`, what
  those players were projected for (`exp`, today's projections: old ones aren't stored) and `left`; games in a category league. The days add up to the
  page's projected totals. Every league's bars print `games` / `left_games` beside the name. Category leagues have no points: the page reads only those two (the day tone `YARDSTICK` makes is drawn nowhere since 2026-12-31, `CategoryRace`).
- `nights`: today on (or last night while a game is still on): who is in the lineup (platform's own players first, then `fill_slots`), `sit`, `out`, `open`.
  Seats can differ slightly from the model's layers; the totals are the model's.
- `/api/plan` `view.moves`: each add with the drop that makes room (i-th with i-th of a day), its own `gain` (win chance with and without that pair) and the
  `ALTERNATIVES` next-best adds (the plan re-judged with him swapped in, no re-solve). `view.players` (`player_nights`): projected points and minutes per
  night, the hurt teammates (claim_timing's rules) and the `swing` on a night one may or may not play (`COST_MIN` minutes, 25%+ to sit). A night of a player coming back from injury also has `chance`
  (`Week.return_odds`: before the .5 cut, but 0 for one under it before ESPN's date); the page reads it, the plan never does.
  The plan never waits on any of it: a failure is `view: null`.
- `/api/plan?keep=<name>` (repeatable, my players only): a what-if that may not drop them. Never held, never remembered by `plan_hold`; one solve at a time
  (public endpoint). The page asks for both weeks when a move is opened, once per set of names, never again on failure (it looped before that).
- Category leagues: `/api/pickups` `claims` = the ranking's top adds, each with its drops by win chance (`claim_options`); the page then asks `/api/analyze` for
  the one shown.
- **Matchup cards (owner 2026-12-26):** a guillotine shows every matchup left in the shown week's stage (3, 2, then 1),
  others this week and next. Next week's claim carries into the third card. The stage's cut chance sits under the last
  card. In a stage's last week next week's matchup isn't shown; its claim line still is.
- **Bid targets (owner 2026-12-26: "List the targets").** Under the hold line: the best 5 players on waivers by the week's
  ranking, each with its drop and win gain, then what my balance can do against rivals' biggest bids (`claims.price`,
  `waiver_bids.prices`; category leagues have no per-player price). Any waiver player shows, cut or not. **A cut team's
  players are missing until that team is eliminated in the app** (until then they still count as his): the roster sync
  does it once the commissioner empties the roster on Fantrax (leagues.md "Guillotine leagues").
- Category tiles are one row at any count; past 9 they drop the % sign (`mx-dense`, WSOP's 11).
- **The weekly race (owner 2026-12-26: "if it's a 1 pickup week and we're rushing, we need a backup").** One-pickup leagues
  only (`claim_reset`). From 2 days before the reset until a day after it, while that claim is unused, the card moves from the collapsed Next week to Moves, reads "Sun midnight" (after the reset: "now") and adds
  "If he's gone: <backup>". Once the claim is used it is all gone. `lineup_alert.rush` pushes the same two names and who to drop in the 30
  minutes before the reset (first task run in the window, about 11:32 pm). While this week's claim is still unused, those two days show
  both: its own card, then the race as a second line (`aheadMove`; never the add or drop this week's card takes, so after 11 pm,
  when the page moves to the next week, the name can change). It is in no other number on the page, and its button is the link on Tailscale too: a submit before the reset would spend this week's claim.
- **Guillotine card = the stage plan's** (`/api/stage-plan` `cards[week_start]`): its pick (ranked by P(cut), not this week's categories), then the plan re-run without him (the backup), then the
  alternatives. The page waits for the plan (~35 s cold); no stage in play = the `/api/pickups` ranking.
- **A guillotine stage's first week holds the pickup** (owner 2026-12-26; FAAB leagues, `matchup_view.bid_hold`): the cut
  teams' players come out Monday morning and are bid on at 3 pm ET, so until then the card says "Hold for the 3 pm bids" (no
  midnight pick) and the push says the same.
- **Waiver players are out of the race** (both platforms sync `waiver_until`): `claim_options` marks a claim `on_waivers`
  when he is still on them as the reset opens (one clearing Sunday is a free agent by midnight). The card drops those rows
  for the race window, alternatives included (bids show again after it), and the push skips them; both take the next free
  agents, so `claim_options` ranks past `CLAIM_ROWS` until that many are free. Outside the race he is offered as before,
  dated from the day he clears.
- After midnight Eastern with a game still on, `score_judge` adds what my players have left in it (`late`): it is in no day of the plan, and the opponent's side counts his.
- Trap: `/api/daily-leaders` `trend.proj` is projected MINUTES. Compare a night's points with the view's `pts`.

## Page cache (`page_cache.py`, owner 2026-12-08; rebuild and live-game rules 2026-12-24)

`/api/analyze` (matchup + what-if previews), `/api/pickups`, `/api/plan` (both weeks), `/api/stage-plan` and the Start tab's badge serve a stored
response until something it depends on changes, live games included.
- **Valid** only while `fingerprint` matches: the NBA date, every shared MySQL table's `UPDATE_TIME` bar `SKIP_TABLES`, a hash of the league's own rows in
  `LEAGUE_TABLES` (rosters, flags, waivers, bids, results: a move in one league rebuilds that league only, owner 2026-12-24; an injury status or box
  score is shared, so all three), the league's rules, tonight's NBA sheet (`role_minutes.tonight_sheet`, in memory) and `daily_leaders.game_marks`
  (which games of today and yesterday have tipped off or have a final box score, and corrections). A new page input that reads another league's rows must join the key. `SKIP_TABLES` = `trade_offers`, `nba_lineups`, `rotation_picks`: rewritten every 10 min all day by the
  rotation poller and read by neither page (tonight reaches the model through the sheet); without them the cache lived ~10 min.
  `leagues` too: every league switch writes it (`is_active`), which threw away all three leagues' pages; the key holds the rules themselves.
- **Live games don't bust it (owner 2026-12-24: "keep the cache even during live games and it gets busted when a new game boxscore is
  added"; "rebuild at each tip off").** Tip-offs and finals bust it, the score in between doesn't. A tip-off is the scheduled start time (`week_actuals.started`; owner 2026-12-24: Yahoo locks then; ESPN shows a game live 10-16 min later,
  18 games, Dec 22-23), so games due together cost one rebuild. A starter whose game is due but not on yet keeps his slot and his projection from the platform's lineup
  (`Canon.waiting`). A tip closes only that game's players: their game that night no longer counts for a pickup and they can't be dropped until it is final; a 10 pm game stays
  open (simulated on the Dec 25 slate). Before, every request
  from the first tip-off to the nightly refresh computed (5-21 s). Both also drop the platform's day held by `canon` (up to 90 s old).
- **Rebuild = the last step of the pull that changed the data, no watcher (owner 2026-12-24)**: `page_cache.after_pull(source)`, 3 s after
  the pull ends (`serve` stores nothing built within 2 s of a shared table's write), one background pass at a time over every page of every league, ~45 s
  for all three. Calls that land together share a pass. Nothing changed = all hits. Which pulls call it: ops.md "Data pulls".
- **Overlapping pulls** (`pulls.py`): a pull holds an OS lock while it writes; a rebuild waits (3 s checks) until none is held. A killed pull's lock
  goes with its process. Yahoo and Fantrax, both at :07, cost one rebuild (2026-12-24).
  A new pull that writes what these pages read must run in `pulls.pull(name)` (own process) or `pulls.writing(name)` + `after_pull` (API process).
- **One build per answer**: `serve` holds a lock per key, so a visitor during a rebuild waits for that build instead of running a second.
  A new input outside MySQL must join the fingerprint. A body built while `canon.backed_off` (platform down: played part and
  claims guessed) is not stored, nor one started within 2 s of a shared table's write (MySQL's stamps are whole seconds). `claim_planner`'s own 60 s
  plan cache holds one plan per key and answers only for the same fingerprint, else `serve` would
  store its old plan under the new fingerprint; a plan built during a back-off is not held. `role_minutes.season()` re-reads Yahoo tags
  and rosters and checks for new game lines on every call, so a page built right after a tag change or a final carries it. Not covered: a platform's own stat corrections to canon lines, an opponent's claim until the
  hourly roster task writes it; for the plan, Yahoo's stored lineups (frozen days only) edited on Yahoo until something else
  changes.
- **Key** = resolved week, opponent, timeframe and the what-if args (the plan: `after`'s week and `keep`), so the page's and the warm-up's
  calls share entries. A plan built on copied lineups (a Yahoo read failed) or cut by its solve budget is not stored.
- **Miss log**: `serve` prints `page cache req: <time> <page> <league> hit|miss|stale [build s]` per request into the API's
  stdout (`C:\Development\.server\logs\fantasy-api-*.out.log`); `py -3.11 page_cache.py misses [log ...]` gives the cold share
  per page and league. `warm-` rows are `warm()`'s own requests.

**Opening request** (`/api/fantasy`, 2026-12-14: the app waited 1-2 s for it on every open). `page_cache.players` keeps the player list at
all hours, live nights included, because its key (`players_key`) covers every input: dates, table writes, league rules, the
rotation poller's state, the minutes surges. **A new input to `app._players_json` goes into that key.** Config is built fresh each
time. A thread rebuilds it within ~10 s of a change (`keep_players_warm`), and at least every 15 min (in-process caches that
re-read MySQL on a timer). Nothing is stored within 2 s of a shared table's write (MySQL's stamps are whole seconds). The ETag hashes the
content, never the key.

## Week plan (claim_planner.py)

Built from the `.horizon/claims-ilp/` prototype (formulation `04-opus-final.md`, owner answers `05-decisions.md`, the
corrections in `driver/NOTES_plan.md`); equal to it on the live Courtside week (same moves, objective diff 0, judge
P(win) equal; 2026-11-02). Since then production alone has the pool rule, bounded d* search and doubt split below
(the prototype's `driver/plan.py`/`extract.py` take force options and a league id, so they stay separate). Supported: `league.missing('week_plan')` (stored daily lineups, daily, points). Elsewhere `/api/plan` is `{supported: false, reason}`.

**Shown win chance and points are what to expect** (`realistic`, owner 2026-12-21): the plan's IL moves and drops count
in full, its claims' gain at `STREAM_CAPTURE` .71 (what claims really delivered of their promise), and the opponent gets
`CLAIM_FPTS` 18 per pickup still expected of them ("Pickup rates" below). Moves are still chosen by the judge. The page's scores and win chance are
the plan's (with the moves made); `/api/analyze` alone counts no rival pickups and reads higher (owner 2026-12-21, "leave it as is"): shown only until the plan is in. Re-measure both: `.horizon/courtside-standings-2026-12-08/streaming_capture.py`.

**Pickup rates (owner 2026-12-23: "project based on their history of streaming, ie who streams and how often").**
`fantasy_teams.pickup_rate` = pickups a week to expect, from Yahoo's dated adds over finished fantasy weeks
(`waiver_bids.pickup_rates`, written by the hourly `pull_yahoo.py sync`): weeks half as heavy 2 weeks on, one week of the
league mean mixed in (so a team with none still reads ~0.4; 0 before a week finishes). `claim_planner.expected_claims`
(rate x days left, at most the claims left) x `CLAIM_FPTS` 18 (net realised gain per claim over the rest of its week,
177 claims: 18.1; per-team values too noisy to use) is used for the opponent this week, for the opponent in the later
weeks of the stakes, and for every other team in the season view (trade-finder.md).
**Mine is never my history (owner 2026-12-23: "i basically underused them because either I didnt need to or it was hopeless
but I would use all 5 if it meant Id win"):** every claim (at 5 a week over the days left, at most the claims left) at
`MY_CLAIM_FPTS` = 16 x `STREAM_CAPTURE`, ~57 for a full week (team-weeks with 5+ claims made 55 [25, 86], n=9; not
18 x 5 = 90, more than a plan even promises). Don't go back to my rate.
Predicting next week's pickups (weeks 3-8, 84 team-weeks, variant picked in sample): MSE season average 2.71, this 2.09
(MAE 1.23 both). `.horizon/pickup-rate-2026-12-23/backtest.py`.

- **Rules encoded (owner-confirmed):** adds cost the week's claims, drops and IL moves are free (but a drop gives up
  his keep value, below). A dropped player is
  unaddable league-wide for 3 days (`waiver_until`); re-adding my own drop is banned. IL takes any Yahoo-tagged player (O/INJ/Q/D/P: `PlayerData.il_ok`; owner 2026-11-16, Yahoo's rule changed: Embiid and Irving, both Q, in IL no longer blocked adds, the plan had dropped Egor to activate them), but an UNTAGGED
  healthy player may stay there: that **freezes** the lineup (Yahoo's stored lineup plays) and **blocks adds** (Yahoo
  help SLN6863) until he is activated, and activating needs an open active spot. Only starters score; the bench covers
  absent starters (`_lineup_chance` layers at `Instance.cover`, "Own play rate"). A player in a game under way can't be dropped or moved today.
- **Objective = the judge's own day value, Abel-summed:** `sum_r w_r v_(r) = sum_{k=n}^{R} c_k S_k`, `c_k = w_{k-1} - w_k`,
  `w_R := 0`, S_k = best k active players' v. For n = 9, R = 13: c = 0.2213 0.2788 0.1952 0.1002 0.0645 (sum 0.86; at cover 0.86).
  04's form (0.86 on the starters + dw on the bench) double-counted `w_n S_n` and dropped `w_13 S_13`: up to 216 FPTS/day off.
  v carries no 0.86 (it lives in the weights) or it is counted twice; it does carry his own rate / 0.86. Plus each player's keep value on o[last day]
  (mine at the week's end); `model_fpts` and the judge exclude it, so "points" and win chance stay this week's.
- **Past this week the current plan counts title chance, not four weeks (owner 2026-12-26;** they saw Hayes and Strus
  where DiVincenzo was the better title move). `title_odds.values`: each player's share of my title chance over the
  season (dropping him, or adding him; "Title values" below; free agents other than the best are priced with the best already on the roster,
  as pickups overlap), x 100 x `TITLE_FPTS` 100 = FPTS (measured: +20 this week = +0.24 point of title, +40 = +0.38).
  Replaces the keep value and the stakes re-solve. **Next week's plan (2026-12-27: it dropped Braun, a keeper by title)** uses
  `next_values`: only the weeks after it (its own games would count twice) at its own price, points per point of title
  read off next week +/- `NEXT_BUMP` 40 (Dec 28: about 300, seeds 269-383, same moves across them; 100 for the week under way). Not priced yet
  (Monday's first minutes): the four-week keep, with the "No title values" warning, never held. That day it kept Braun and added Risacher:
  title after next week 12.9% -> 16.9%, next week's win chance 64% -> 58%. Weeks further out: the four-week keep.
  Priced in its own process (~4 min) per day and rosters;
  meanwhile the last values are used; injury news alone does not re-price. It costs this week: the first day's plan took
  Courtside's win chance from 57% to 51% for +2.8 points of title.
- **Title values (2026-12-29, `roster_worth.py`).** Owner: a free agent added with nobody dropped read -1.7 title; a $17 bid on a last-man
  upgrade. A player's title value (`values` and each swap's tag) = the title chance on the team's points **after the week's pickups** with him,
  less without him. Differences only: `season_odds`' own weekly strength and pickup income are untouched. Four parts, each measured or proven needed:
  - **Who is held is chosen on the priced number**, weeks weighed by title per point (a playoff week ~10x a regular one). On plain points an
    extra player could win a spot in January and cost March: that was the -1.7.
  - **A spot is held or streamed**: 0-3 spots stay open for each week's best free agents. A team misses its 11th-13th man by 57 points
    a week with the spot left empty, ~3 once it is streamed.
  - **A free agent counts at `FREE_SHARE` .9**: over weeks 2-9 the best 12 made .916 of their projection a game, rostered players 1.014, so .904
    [.85,.97] against them (.89-.92 by any grouping). Nobody took him for a reason: those claimed later that week made 1.12, the rest .86. He
    counts in full once rostered (players added in the last 7 days made 1.05), so his number jumps the day he is added.
  - **Pickups land `PICKUP_SHARE` .85** of the rest (replayed .84 [.78,.90]; the two together .77, real claims .71).
  - **Under about .3 of title a price is a coin flip**: at .92 instead of .90 one last-man upgrade goes from 0 to +.12 and his $17 bid returns to
    the plan, because the plan does not count what a bid costs (owner 2026-12-11: the bid is display only).
  - Real points per point of price (112 team-weeks, projection as of each Monday, real box scores), before -> after: top 7 .49 -> .99, 8th-10th
    .23 -> 1.23, 11th-13th .07 -> 1.14. Fit and scored on the same weeks: re-score in February (`val_free.py 0.9`).
  - **Prices it must never give** (test_roster_worth.py): an add below 0, a drop above 0, a swap above the add alone. The search equals brute
    force on my roster (4 cases, ~1,500 ways each); where it misses (2 of 14 teams), `deltas` enforces them.
  - Tried and dropped: pickups that may replace anyone at a cost (a better player could price at 0), "last 3 only" (1.2-point cliffs),
    weights from 40k sims (one week misread 10x). Ladder: +.25 FPTS/g moves a price at most .16, never down.
  - `value_players` ~1 min in its own process, next week the same. A bid price (`waiver_bids`) never reads title value. The Trades tab
    prices both sides of an offer with it (trade-finder.md "Ranking"). Research: `.horizon/title-bench-2026-12/RESULTS.md`.
- **Keep value (2026-11-04, `keep_values`):** before it, a player with no games left looked worthless, so plans sold
  roster quality for one-game streams (Jalen Green, ROS rank 77, dropped on the week's last day: the old objective
  was an exact tie between dropping him and a streamer). keep = max(his FPTS/g - replacement, 0) x the games he is
  expected to play in the next 4 fantasy weeks, weighted `KEEP_WEEK_WEIGHTS` 1 / .5 / .35 / .25 x each week's stakes (below) (a 2-week matchup counts its first week only; league schedule; chance per game = `role_minutes`
  Season.p_out: ESPN return date, Yahoo status, streak; a game he misses costs nothing, he sits in IL). Replacement =
  the `claims_per_week`-th best healthy free agent's FPTS/g; in a league with positional slots only among free agents who
  fill one of his non-UTIL slots (owner 2026-11-22: it dropped Turner, C only, over Green, a wing, while the wire's 5th-best C was 20.5 vs
  24.9 overall; Turner's keep 21 -> 41, the plan then dropped Spencer, guard, 27.4). Not in the keep sim (positionless);
  the in-week day value seats by position since 2026-12-21 (below). Season's last week (no next week) = no keep: pure
  streaming; a week whose NBA schedule is not stored = `AVG_WEEK_GAMES` 3.5 games x ROS_SHARE (noted). No claim
  carry-over (claims reset weekly); the 3-day unaddable rule needs nothing extra (a drop forfeits all of it).
  Payload: `keep` on add/drop transactions, `plan.keep_total` (week-end roster's keep minus today's).
  Evidence (`.horizon/keep-value/`, `driver/sim.py` + `summary.py`): 51 start weeks of 2023-24..2025-26 game logs x 4
  draft slots, no look-ahead (walk-forward priors + `inseason.project`), other teams re-take the top 117 every
  Monday, the planner re-solved every morning, realised FPTS of the top 9 who played. Over 3 weeks keep beats no-keep
  by +135 FPTS in that 10-team world (95% CI +100..+170, of ~4580; it gives up ~15 in the first week); the review's
  independent sim (`.horizon/review-keep/rsim.py`) at Courtside's real 14 teams: **+57 (CI +29..+89), ~1.4%**; plentiful
  free agents +28 (CI -5..+52), streaming unhurt. A bare tie-break (of two zero-value drops, drop the worse player)
  already earns +23..+26 of it; the keep value still beats that (-32 for the tie-break, CI -56..-6). Top-100 drops
  3.98 -> 0.63 per trial, adds unchanged (15). Weights 1/1 vs the shipped 1/0.5: no measurable difference (the first
  sim said 1/1 by +10, CI 1..20; the review's sim +5, not significant); 0.5/0.25 worse, a third week (weighted 1/1/1, see "Four keep weeks") no better,
  replacement = the best free agent worse. A flat `max(fpg - repl, 0) x 7` keeps 90-96% of the gain (3-11 FPTS behind,
  not significant) but cannot see return dates, which no sim can test.
- **Four keep weeks, not two (owner 2026-12-25:** a stash is an investment; DiVincenzo back from injury lost to two
  one-week streamers). `.horizon/keep-value/driver/horizon.py --summary`: the keep sim scored over 6 weeks, 420 paired
  trials, 2023-26; a 10-team positionless league (not run at Courtside's 14, where the keep gain itself was far smaller),
  no stakes, no return dates. 1/.5/.35/.25 against 1/.5, 90% CI over 6-week blocks: +28 FPTS in 6 weeks, +0.3% (+8..+47;
  by season +3 / +48 / +32); +63 counting 14 more days with no moves (+39..+90; that score flatters a deeper roster). It
  gives up 7 in the first week and changes a first-week drop for 37% of teams. 1/.5/.35 alone: +8 (-13..+28) (the
  2026-11-04 third week was weighted 1/1/1). Cost: the MILP is unchanged; the stakes read two more matchups, plan
  2.7 -> 4.3 s. It does not settle every stash: with stakes on, the DiVincenzo plan won by 2.2 (`plan_hold.MARGIN` 2).
- **Title chance per swap (owner 2026-12-26:** a pickup can help this week and cost the title; `title_odds.py`,
  `/api/plan-odds`, "+0.3%" by the cup top right on each move's card, and every team's title chance with my moves made (`teams`: Matchup's names, Standings' Title column; `after` = mine); asked with no moves too, for those alone). Each swap alone against today's roster, rest of the season
  through `season_odds` (trade-finder.md): the week under way is excluded (its card shows the win chance), a player added
  and dropped the same week is not priced, a player who missed games only before his first counts as healthy
  (`availability.rates` counts from it). ~40 s in its own process, one at a time per league; cached per day, rosters and
  plan, so injury news that leaves the plan unchanged moves the number the next day. Not for `keep` what-ifs (public
  site). **"No change" is usually real:** the last bench spots are worth 0.0 while IL returners will push them off the roster (2026-12-26: Harris,
  Raynaud, Hayes 0.0; dropping Braun -1.9, DiVincenzo -2.9). A swap the plan did not pick: `title_odds.py <league> --swap "<add>" "<drop>"`. Each priced week plan, moves or not, is logged to `.cache/title_odds_history.jsonl` (once per day per roster and plan). **Ticker** (owner, 2026-12-27): `/api/plan-odds` `last_week` = `base` of the last reading taken during the previous fantasy week, whichever week's plan it priced (no-move plans of two weeks share one job key). Readings come from opening the page only (no scheduled run): the ticker compares with the last visit of last week, and there is none after a week with no visit.
- **Next week plan (owner 2026-11-08):** the page also asks for the week after
  the one selected (`/api/plan?after=previous`): it continues from the roster THIS week's plan ends with (`claim_planner.end_state`;
  Yahoo's stored lineups are not read then, `stored_source='continued'`; the DB's free agents never overwrite its pickups: they
  stay free agents in the DB until synced) with its own 5 claims. A future week has no "Do today" (`days[].today` only for the
  real today). Tried and removed the same day: a "claims for this week + next" box (`last_days.py`, a greedy search judging each
  claim on both weeks) that duplicated the two plan cards and contradicted the plan.
- **Stakes: each later week weighted by its matchup (owner 2026-12-10, "build it":** claims are use-or-lose, so a won or lost
  week should spend its leftover claims on the next matchup that is still in play; never tell the owner to "save" claims).
  `week_plan` solves with the default keep weights, reads the stakes off that plan (`week_stakes`), and, when any ratio moves
  more than 5%, solves again with keep week k weighted `KEEP_WEEK_WEIGHTS[k] x r_k`. m = `win_slope` (normal density at the
  projected margin / (SD_SCALE x sd), dP(win)/dFPTS); this week's m0 from the judged plan; a keep week's from my plan's end
  roster (Week.team, no claims) + its expected pickups ("Pickup rates") against its scheduled
  opponent's the same (a 2-week matchup's margin is both weeks); m0 uses this week's margin as the card shows it. A week with no opponent in the schedule (Courtside's playoff weeks
  19-21) keeps ratio 1: how to weight playoff weeks is the owner's call, not made. r_k = m_k / max(m0, m_coin / 4), clipped
  `STAKE_BOUNDS` (0.25, 4); m_coin = this week's slope at a coin flip over its REMAINING days, so in a decided week the boost
  tapers as the week runs out (a coin-flip next week: x4 on day 1, ~x1.5 on the last day; the backtest ran exactly this).
  The floor matters: without it a decided week capped every later week at 4 (Courtside Dec 10: next week 93% and the week after 66% both
  x4; with it x0.89 and x2.36). Payload `stakes.weeks` (ratio, win chance; no UI). Latency: about 2x (two Week builds +
  a second solve). Each week is still its own plan (claims reset, the next-week card
  continues from the end roster); the Nov 8 attempt that judged candidates on next week's P(win) (removed: it picked Hayes
  over Wagler on a figure next week's own plan erased) differs: this only reweights the keep value inside one ILP.
  The backtest below gave only my side claims (16 FPTS each) and none to opponents; adding both sides' pickups
  (2026-12-23) is **not** backtested for wins (its sim has no opponent streaming). That day's Courtside plan made the same
  moves; later weeks' ratios fell (.82 -> .76, .69 -> .59).
  **Backtest** (`.horizon/opp-aware/driver/sim.py`, real 2023-26 game logs, 14 snake-drafted teams, round robin, opponents
  x1.15 so the baseline wins 59%, re-planned every morning, 588 paired 6-week trials): +1.22 wins per 100 weeks (CI
  +0.57..+1.90), FPTS +0.5; opponents spread x lognormal(0, 0.15) (inactive / strong managers, Courtside-like): +1.45 (CI
  +0.74..+2.16), FPTS -8 (n.s.). Alternatives (even): bounds (0.5, 2) +0.71; (0.25, 8) +1.16, -10 FPTS; no m_coin floor
  +1.05, -17 FPTS; floor 0 +1.16; stream gain 0 +1.02, 30 +0.74. Spread favours bolder bounds (x8 +1.70, no floor +1.87)
  at -31..-36 FPTS; kept (0.25, 4) as the best on both. Read it as an upper-ish estimate, about +0.2 wins a season: the CIs
  treat overlapping trial windows as independent and n4 was picked from 8 variants; the sim has no positions, no
  opponent streaming, no 2-week matchups or playoffs, and knows each opponent's strength exactly. The Courtside week it
  was built for (wk9, a coin-flip opponent) did not move (63.6% either way): with 2-3 droppable spots the week's own 5 claims already fill
  them; spots, not claims, bind.
- **Continued plans (2026-12-10):** the next-week card and chains carry the week before's drops as bans (`carried_bans`: a
  drop is unaddable `waivers.period_days` + 1 days (Yahoo 2 -> 3); the chain re-added Grimes the day after dropping him), and in a week that
  starts after today a player whose ESPN return date is on or before its first day (and not already past: a passed date
  with him still Out is stale) is not IL-parkable on today's Yahoo tag (`Week.return_dates`, `build_instance(clear_returned=)`,
  week plan only: the trade finder keeps the tag; Paul Reed, back Dec 13, sat in IL for free through two weeks of plans).
  The date can slip (2026-12-22): the tag goes only when his chance to play the week's first game (`Week.returning`, role_minutes
  SLIP) is `RETURN_MIN_CHANCE` (.5) or more, the line that counts that game in his value. A date on the first day itself is .23
  (long estimate): he stays parkable and the plan activates him on a later game. Replay (Courtside, next week 12-28, Anthony
  Edwards' real ESPN date 12-28 / chance .00 swapped into my IL): before, activated 12-28 plus a forced drop; after, kept in
  IL to 12-31, plan .571 -> .634 win.
  **IL is per day (2026-12-22, every week, trade finder too, every Out player with a `Week.returning` entry):** he may sit in IL only before
  his first game at `RETURN_MIN_CHANCE` or more (`PlayerData.il_until`); from that day the ILP gives him no IL slot (Yahoo
  drops the tag once he is back), except today while his game is on and on frozen days (he leaves when the freeze ends).
  No entry (no ESPN date, or no game at .5+) = the tag holds all week, as before. Replay (Courtside, next week 12-28, Edwards
  swapped into my IL): before, Embiid activated 01-01 and parked in IL again 01-02; after, he stays active (.571 -> .528 win:
  the old plan was illegal). Live week: same win chance and points; with `Week.returning` emptied the plan is identical.
- **Each week is judged on its own (owner 2026-11-08):** claims reset every week with no carry-over, so a week's plan is the
  ILP for that week (+ the stakes-weighted keep value) and the page shows it with the NEXT week's plan under it
  (`after=previous`). Pick another week in the dropdown and the card shows that week + the one after.
- **Market rule (owner 2026-11-08):** market = the best free agent NOT on waivers by FPTS/g (Wagler 26.3, 2026-11-08), band = market
  minus the `claims_per_week`-th best (2.4-3.0), cutoff = market + band. (1) A player on waivers above the cutoff (PJ Washington 33.5)
  is wanted by other teams: the plan still adds him (from his clearing date) but the transaction carries `bid: true` and the card shows
  a yellow "bid" chip: in a FAAB league (Courtside, budget 100) the owner claims him with a bid, and a lost bid just means the next
  re-plan. Since 2026-12-11 the chip carries a price (`bid $X`, tooltip the $ that beats every rival's top bid so far and whose: leagues.md "Waivers and FAAB"); `bid` stays True where nothing is synced to price from. An earlier version excluded such
  players from the plan ("someone scoops him") and then listed them in a "waiver watch" box; the owner pointed out a bid can win, so
  both were removed. (2) Owned players above the cutoff are undroppable in the plan (Paul Reed 30.5 was being dropped). Since 2026-12-08 my own DB
  roster uses `keepers.keep_rule` instead (the cutoff, ~30, protected streamers like Green); everyone else keeps the cutoff: the
  trade finder plans every roster through `build_instance`, and without it partner plans dropped OUT stars (Banchero, Mobley) to
  stream, inflating values ~50 FPTS/wk (126 protected with it, 35 without, 2026-12-08). Cruder
  versions tried and dropped the same day: "nobody on waivers is planned" and "nothing at or above the market is dropped" (only
  Hezonja droppable, next week's plan did nothing). Pickup rows elsewhere show waiver players with the yellow "W <day>" chip.
- **Positions count (2026-12-21):** the judge seats each night by slot (`player_stats.seat_chances`, exact: same as `fill_slots`
  over every who-plays outcome) and `week_plan` solves with `positions=True` in a league with positional slots. Only the ILP's
  9-man layer is slot-bound, its bench layers are not (solver minus judge -14..+7 FPTS a week). Before, a plan could drop the
  only healthy C and count 12 men on a night that seats 8. 11 Courtside rosters, simulated with real slots: never worse on
  points + keep, mine +20 FPTS. A player whose game has tipped is held in his exact Yahoo slot
  (`held`, from the canon entry's `slot`), never reshuffled to make room. The trade finder (`solve` default) and the season view
  (`Week.season_view`) still ignore positions.
- **Today is not 0.86 (2026-12-21):** `TODAY_AVAILABILITY` 0.99 x his tag's chance on today's games (`today_layer_weights` in the
  ILP, `lineup_chances` / `seat_chances` in the judge); later days use his own play rate. Untagged at tip, 20+ projected minutes: 4006 of 4039
  played (2026-11-04..12-20); off ESPN's list the night before: 2781 of 2800. Under
  `TODAY_MINUTES` 20 his own play rate stands (`today_chance`: 16-20 minutes .897, 12-16 .754, 8-12 .569; coach's decisions, not tags). By days after an untagged game (24+ min): next day
  .85, then .94 / .91 / .93 / .89. The flat rate started a 10th man behind nine healthy starters 64% of the time (now 9%), so
  the plan dropped Turner to add Dieng for a full night.
- **Freeze by search over d*:** each healthy IL player's activation day d* in {today..last day, never} (today skipped
  while his game is on); one MILP per combination, the best objective wins. Activating on d* leaves him droppable,
  which covers "drop him". Frozen days: stored starters at their own play rate (today 0.99), no cover, no adds, no IL entries.
  Up to 60 combinations (`FULL_ENUM`) every one is tried (exact). More (2-3 healthy players or a 12-14 day week, up
  to 3375 combos, 127 s): every player on one common day D first (the freeze ends at max d*; activating earlier
  scores nothing on a frozen day), then coordinate descent one player at a time. **Hard budget 8 s** (`SOLVE_BUDGET`):
  past it the best plan so far is returned and the payload warns. Checked 2026-11-02 (`.horizon/claims-ilp/out/b3_check.json`):
  40 small instances identical to full enumeration; 20 largest (64-3375 combos) objective gap 0, max 8.1 s (one hit the budget, still exact) vs 100 s.
- **Pool:** per day t and base position, the top C+9 free agents by v[t] PLUS the top C+9 by the rest of the week
  if added on t (sum of v[t..] + keep). The day-only rule cut multi-game streamers who top no single day (13/2000 property
  instances lost up to 8.4 FPTS); with both, all 13 match the objective with every free agent. Pool ~60-90.
- **Doubtful players:** the Q/D factor is about his NEXT game, so it sits on his first game after the day he is
  actually added (the judge's rule). A doubtful free agent is split into one candidate per add window (days whose
  next game is g, factor on g), at most one copy added; a doubtful healthy IL player gets his factor on his first game
  from his d*. Cost +4% solve time. On the 50 property instances where the old window put the ILP below greedy on
  the judge, 30 remain: 12 are doubtful IL players in the no-freeze test world (no d* there; production has it), 15
  are a judge convention the ILP can't copy: `player_week_games` keeps a doubtful player at his full-score rank and
  scales his chance, the ILP sorts by the doubt-scaled v (gap closes with owned doubt := 1); 2 are tie-break size, 1 other.
- **What claims are worth (measured 2026-11-22, Courtside, this ILP + judge, k claims forced):** one streaming spot,
  k = 1..5: +35 +48 +54 +65 +65 FPTS (wk 11-23) and 0 +20 +28 +45 +45 (wk 12-14); a 5th claim adds nothing with one spot
  (a week has ~4 useful game days). A second spot (a keep-valued player opened) reaches +91 / +62 at k = 5; a third adds 0.
  Script and the season-sim effect: `.horizon/lineup-audit/` (gitignored).
- **Waiting costs (owner 2026-12-24):** `WAIT` 0.5 FPTS per day an add sits past his first claim day, in every plan (this week, the next-week
  card, the trade finder's); it only steers the choice, "points" and win chance exclude it. Measured on Courtside, Nov 5 - Dec 18: a rival took a
  top-3 free agent (last-10 FPTS/g, off waivers) by the next day 9.8% of the time, #4-6 9.1%, #7-10 6.8%, #11-20 3.2%; within 4 days 34% / 17% / 19% / 14%.
  Losing a planned pickup cost 6.6 FPTS on average (median 4.0, 23 adds over 5 weeks). Swept over 10 weeks: 0.5 gave up 1 FPTS + keep in total,
  1.0 gave up 21, 2.0 gave up 68; claims used stayed at 48 through 1.0. A last-day add worth under ~3.5 FPTS can stay out of the plan until its day is near (the wait counts from today; none in those 10 weeks). `.horizon/wait-cost-2026-12-24/`.
- **Tie-breaks (FPTS):** 0.1 per day earlier on drops (prefer later; under `WAIT`, so an add's drop goes with it), 0.5 per drop, 0.25 per IL move (without
  it the solver moved an OUT player out of IL for a day to drop him later).
- **The card holds its plan (2026-12-25, `plan_hold.py`):** a rebuild showed a different drop though the two plans were 0.01 FPTS apart in
  the objective (win chance .641 / .643) and nothing had happened to either player. `week_plan(held=)` solves again for exactly
  the moves last shown (`solve(who=)`: same players, same days, else the best days; IL moves free; today's numbers) and keeps them unless the new plan gains more than
  `MARGIN` 2 FPTS, so holding never costs more than that. A held drop that leaves a spot open lets the plan go (`needless`: with an open
  spot a pickup drops nobody). On Monday a week with no plan of its own yet starts from the one its next-week card showed. Moves already made drop out of the held set; a claimed pickup makes it
  impossible, a one-day pickup whose game went by ends it, and a new plan that is only part of the held one (a pickup lost his point) always shows. Kept per league, week, stats choice and card in `.cache/held_plans.json`,
  written by the server only; the terminal reads it. Margin, 25 rebuilds of a full week with 3% noise on every game: 20 flips at 0,
  10 at 1, 5 at 2, 0 at 3 (0.6 FPTS given up on average); with 1% noise 17, then none from 1 up.
- **When to make an add (2026-12-25, `claim_timing.py`, `transactions[].timing`):** owner: a breakout "sooner than later", a short-term
  opportunity "not until after we're sure". `early` (chip "now", "early" on a later day) = a scorer back from a long absence, counted as a breakout (owner 2026-12-26; `role_alert.coming_back`, back within `LONG_DAYS`), or a player to keep, worth `KEEP_NOW` 0.5 point of title chance (owner 2026-12-26: DiVincenzo's card said Sunday, "it would typically be a race to get him"; "by" is a deadline for a one-week fill-in), or a minutes surge (`role_minutes.surges`) that should last: no
  teammate behind it is back, and no regular who missed those games (`causes`, `also_out`) is due within 14 days. `kind` none alone is not enough:
  a teammate out most of the season and due tomorrow is no cause there (Okorie, Cunningham). A `benched` teammate (no Yahoo tag, not on ESPN's report for 7 days, not expected to play) does not count: that is a role change;
  7 days because ESPN drops a hurt player once he is cleared, before he plays. Replay Nov 12 - Dec 16, all players: 235 of 2,679 surges read early
  (327 without the 7 days, 87 if benched teammates counted); those a benching turned early kept .67 of the jump over 5 games, the waiting ones .58. Any other add shows "by <tip-off>": the first game the plan wants from him, or an
  earlier game that day of a player leaving the lineup (locked at his tip), plus a dot and the name (`check`: {name, out}; red = ruled out of that game now, amber = questionable: `role_minutes.ruled_out`, tonight's sheet for a game today, else Yahoo, except ESPN's questionable beats a Yahoo O) of each teammate still out,
  and (owner 2026-12-25, a fill-in whose minutes have not jumped yet) every hurt teammate the minutes model says costs him 2.5+ minutes that night by playing
  (`role_minutes.costly_returns`: 25%+ to sit, not certain, not out 14+ days). Replay Nov 8 - Dec 24: he got 2.6 more minutes when
  the named teammate sat. These names never cancel `early`: players they would have held back kept .94 of their jump over 5 games. ESPN down: the day alone, after one 4 s try. When every add on
  today's row can wait past today it reads "Can wait", not "Do today". Cards in a day: "now" first, then by deadline, ties by title chance, then win chance (owner 2026-12-26: DiVincenzo, "now", sat under Strus, "by 10:30"). This week only; a waiver claim has no tag. It labels the plan and never changes it (`WAIT` still puts adds on the first free day).
- **Assumes an atomic IL swap** (one player out of IL, another in, one submit on Yahoo; by Yahoo rule, unverified):
  the payload warns whenever a day has both.
- **Rolling:** only today's moves (`do_today`) are actionable; the plan is re-solved on each load (60 s result cache).
  OUT = out all week unless ESPN dates his return (`Week.returning`; he leaves IL by his first likely game, above), a healthy IL player stays healthy, the opponent makes no moves, claims land at once.
- **Win chance** = `score_judge`: each day's roster through `Week.team` (one day's `remaining`/`doubtful` at a time),
  then `category_win_chances` vs the opponent; "now" is the same judge on no moves (frozen days included, so it can
  read lower than `/api/analyze`'s chance, which ignores the freeze).
- **Cost:** one Week build + 7 Yahoo `team/.../roster;date=D` GETs (4 threads, cached 30 min in memory, one burst at a
  time) + ~8 MILPs (~0.05 s each, only on `claim_planner._solver`'s 4 permanent threads: a thread that ran HiGHS corrupts memory when
  it ends, which crashed the API and the trade board builds until 2026-12-23; live Courtside 2026-11-02: 1 MILP, 0.07 s, endpoint ~4.5 s cold). Keep values:
  ~0.23 s (the Season role_minutes already built + one `injury_reports` read). The card fetches only after `/api/analyze` is in, so the Week's canon is warm.

## Start (top of Tonight; start_day.py, 2026-11-04)

Fantrax category leagues (WSOP, Guillotine) set `roster.active` (6) starters of 10, and on a night when almost everyone
plays the question is who. Capability by rule, not id: `supported` = daily lineups. Courtside (Yahoo points, positional slots, 2026-11-18): points leagues skip the opponent grid: each free player is valued at tonight's FPTS x `points_factor` (role) x play chance, the best lineup is `fill_slots` best-first, and bench cost / loss are in FPTS (`PTS_MUST` 5 = must, `PTS_TOSSUP` 2). Category leagues keep the grid. Not modelled: a tipped player is reseated freely; Out players with an ESPN return date are not candidates.
- **Method:** every legal lineup of the players who can still start (healthy, game today, not tipped) goes through
  `Week.team`; the sat players get a window starting tomorrow, so the rest of the week plays as usual. Value = expected
  categories won against this week's opponent, plus the week-win chance (Poisson-binomial). Exact search up to
  `MAX_LINEUPS` 600 (6 of 10 = 210 lineups, 3-5 s cold, cached 60 s); more is reported as `too_many`, not searched.
- **Roles:** MUST = benching him costs >= `MUST_COST` 0.03 categories of the best lineup; the rest compete for the open
  spots ("toss-up" within `TOSSUP_LOSS` 0.04 of the best lineup, else bench), each with what the best lineup containing
  him loses. Q/GTD players keep `DAY_TO_DAY_CHANCE` and show "% to play".
- **Tab:** `/api/start-day/status` (no lineup search, but builds a Week: ~2 s cold, 60-s cache, then the page cache) decides it; the tab shows only when TODAY has more candidates than
  slots, is first in the row and lit with a pulsing dot (phones show three tabs), and the tab row fades at a cut edge.
  Day chips list the week's conflict days (`conflict_days`); `?day=` takes any day left this week. A sat player is left
  out of that one game only (`player_week_games(sit=)`, `Week.team(sit=)`); `windows` would cut his earlier games too.
- **Not modelled:** a tipped or finished player holds a slot only if the platform has him starting (2026-12-27; every one does when its lineup
  can't be read);
  swing numbers carry the model's usual overconfidence (leagues.md "Calibrated"). Seen 2026-11-04: best vs worst six was about 6-7 points of
  week-win chance in WSOP, 3 in Guillotine. A sat Q/GTD player's doubt is dropped
  for that lineup (else it moved onto his next game).

