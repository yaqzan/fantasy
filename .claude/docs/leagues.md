# Leagues

Every league-specific thing (rules, teams, rosters, undroppable flags, position eligibility,
schedule, your team) belongs to a league. NBA data (players, games, standings, injuries, daily
stats) is shared by all leagues.

- **Storage.** `leagues` table: `id` (slug), `name`, `settings` (JSON), `is_active`.
  `league_rules.py` declares every key ("Rulebook" below); `validate_settings` (`leagues.py`) merges onto
  the defaults (`_upgrade` first rewrites older documents: position minimums become slots,
  `fantrax_league_id` becomes `platform_league_id`), `LeagueConfig` is what the stats code
  receives. `fantasy_teams.league_id` scopes teams; team names are unique per league, not globally.
  `league_player_flags` holds per-league `undroppable` and `positions` (write through
  `set_league_flags`, which touches only the fields given: a peewee `replace` would wipe the other
  one). Injury status (`Player.injury_status`) is NBA-wide.
- **Rulebook** (`league_rules.py`, owner 2026-12-21: league differences live in one editable system, not in constants,
  docs or memory). One `Rule` row = default, check, League settings field (the form is drawn from `schema()`, sent as
  `/api/leagues` `rules`) and which platforms' sync writes it. **New rule: add a row, read it through `LeagueConfig`, and
  return it from the platform's `parse_league_rules` if published.** Features declare what they need in `FEATURES`; code
  asks `league.missing('week_plan' | 'lineup_alert' | 'season_odds' | 'trade_finder' | 'trade_finder_cats')`, never tests a platform or id
  (platform *readers* still branch on it). `python league_rules.py [league]` prints every rule, its source and each
  feature's gap. Both hourly syncs write synced rules (`leagues.sync_rules`); a synced rule changed by hand in League
  settings is **pinned** (`settings.pinned`): the sync prints the difference and keeps the owner's, until he clicks
  "yours x". Not published, set by hand: Yahoo's FAAB budget, byes, stages, FAAB wins per stage, `trades.window`,
  Fantrax's playoff team count (its field is stale).
- **Team names change; ids don't.** `fantasy_teams.platform_team_id` is the platform's permanent
  team id (Fantrax `teamId=`, Yahoo team number); `abv` is our own stable key. Both hourly roster
  syncs take the platform's team names and manager names (`owner_name`). A new Fantrax team is linked first: `python
  pull_fantrax.py teams --league <fantrax id> [--apply]` (by its current name, else set the id by hand). Match
  rosters/schedules by id, never by name.
- **Platform importers** (dry run unless `--apply`; `settings.platform` + `platform_league_id` pick
  the league). `pull_fantrax.py` (saved browser cookie; a rejected login is re-read from Firefox once): team names by
  id, projections, techs, and `rosters`: prints new transactions (claims/drops and trades are separate
  Fantrax views; seen ids in gitignored `.cache/fantrax_transactions_seen.json`), then makes each team's roster
  exactly Fantrax's by team id (a player moving between teams keeps his draft price; an empty answer never wipes
  a roster). Hourly task, see ops.md.
  `pull_yahoo.py` (XML API v2, `nba.l.<number>` = the current season's league; two transports: Yahoo OAuth
  with the owner's app keys in `.env` + gitignored `yahoo_token.json`, else, or when Yahoo refuses the token
  (401/403: the developer program hadn't approved the app, 2026-10), the same API on Yahoo's site host
  `pub-api-ro.fantasysports.yahoo.com` with the owner's Firefox login, saved to gitignored `yahoo_web.cookie` and
  re-read from Firefox once on a 401; sign in to Yahoo in Firefox): teams
  linked by Yahoo team id (first sync by name), each roster made exactly Yahoo's, every rostered or
  available player's eligibility into `league_player_flags.positions`, Yahoo's can't-cut list into
  `undroppable` (a hand-set flag is never cleared, only reported). League rules, starting slots and IL
  spots included, are written ("Rulebook"). Names match through `projections.norm_name`.
  IL slots and pickups used come from the same roster call: the optimizer leaves IL players out of the active roster (no spot, no games, never a drop) and `fantasy_team_helper.claims_left` takes the week's used adds off `claims_per_week` (`claims_left` in `/api/analyze` and `/api/pickups`); Fantrax leagues don't read IL slots; their claims left come live from Fantrax (`fantrax_canon.claims_remaining`). Parsers are tested on Yahoo-shaped XML (`test_pull_yahoo.py`); transactions aren't read. `draft` writes Yahoo's
  round-1 order (teams' `draft_position`, empty until Yahoo sets it shortly before the draft) to settings
  `draft.order` (team abbreviations) and puts each drafted player on his team (Yahoo wins; no pick number is
  stored); `--watch N` polls. `adp` writes Yahoo's pre-draft rank (`OR`) and ADP for the top 300 to
  `.cache/yahoo_adp_<league>.json` (the snake room model, draft-strategy.md). `schedule` (dry run unless `--apply`)
  writes our weeks and opponents from Yahoo's scoreboards, opponents matched by Yahoo team number; sync never
  touches the schedule, and the lineup optimizer's opponent is wrong until it runs.
- **Which league a request is about.** `X-League` header (the frontend's switcher, stored in
  localStorage `fantasy.league`), else `?league=`, else the active league. Switching in the UI
  also activates the league, so CLI scripts (`lineup_optimizer.py`, default `--league`) follow
  the last pick. Every league-scoped query must filter by league (`league_team_ids`,
  `get_team_by_abv`); draft/undraft only touch the current league's teams, so one player can be
  on a team in each league. Every league-scoped stats view starts from
  `player_stats.league_player_stats(league)` (the league's position eligibility, then its scoring).
- **Capabilities.** `LeagueConfig.capabilities()` (in `to_dict()` and `/api/fantasy`'s `config`,
  which adds `draft_plan`): `scoring`, `punts`, `positions` (filter chips; empty = all flex),
  `auction`, `guillotine`, `faab`, `claims_per_week`, `team_wins`, `long_weeks`, `playoffs`, `trade_finder` (`missing_trade_finder()`: `FEATURES` 'trade_finder' (points) or 'trade_finder_cats' (categories, trades open all season: WSOP, not the Guillotine); League's Trades section). Tabs,
  columns and controls switch on these names, never on a platform or league id: $ vs draft round,
  punt boxes, position filter, Team wins projections, FAAB line, playoff cut line, Eliminate,
  Daily Leaders' points vs category columns, the Draft Day tab (`draft_plan`: `draft_day.json` was built for this league).
- **View state per league** (`frontend/src/useLeagueViewState.js`): each tab's picks (stats
  timeframe, week, punts, position chips, filters, star premium, standings view) live in
  localStorage `fantasy.view.<league>.<tab>`. Only what the user picked is stored, over defaults
  that can change (the default timeframe flips when a season starts); a sanitizer drops stored
  values the league no longer has (a category, a week, a position chip). `<main key={leagueId}>`
  remounts every tab on a switch, so each reads its own league's state. Draft mode is per league
  too (`fantasy.draftMode.<league>`); off unless toggled on. The app opens on Tonight (live board +
  start + pickups), or on Matchup on a quiet phone (frontend.md "Tabs"); draft mode has neither and opens Draft, or Players without a draft plan.
- **Scoring mode.** `settings.scoring`: `{type: 'categories'|'points', points: {stat: weight}}`. A points
  league's only category is `FPTS`: `player_stats.add_fantasy_points` folds the league's weights
  (`POINT_STATS` keys) into a per-game `FPTS{n}` for every timeframe, then z-scores, totals, weekly
  matchup, pickups and standings run unchanged on that one category. A single category isn't capped at
  +/-3 z (stars keep their full lead). Its noise: variance per game 6.0x the mean (2025-26 game logs,
  default weights, 452 players with 20+ games; the same method gives PTS 3.3 and REB 1.5, matching
  the catalog). The 2.5x estimate it replaced made points-league win chances far too sure. The
  coefficient grows roughly with the size of the weights, so a league with much bigger weights
  would need its own measurement.
  `fantasy_config.FPOINTS_SCORING` is the default weight table; Courtside Tamasha (Yahoo) uses it.
  Daily Leaders scores each game line with the same formula (`leagues.fantasy_points`); FPTS is its pinned primary
  column in every sort (bold, wider: 3rem on phones; in Pace order the pace number sits under it), paid for by 2rem stat
  columns so PTS REB AST STL BLK still fit a phone (166 + 48 + 5 x 32 = 374px). There's no separate FPts
  column in the player table: it was the same idea hard-coded for every league.
- **Categories.** `CATEGORY_CATALOG` in `leagues.py`: key, label, `inverse` (lower wins), `kind`;
  ratios also carry `attempts` (per-game attempts formula) and `prior` (shrinkage strength in
  attempts, method of moments on 2025-26; FG% measured ~55, stored 60). Adding a category = a per-player per-period stat in
  `player_stats.load_player_stats` (keys `CAT`, `CAT_5`, `CAT_10`, `CAT_projected`, and `CAT_proj`
  via `PROJECTED_STATS`/`_ratios` in `_add_projections`) + a catalog entry with its weekly noise
  (`noise`, or `attempt_sd` for a ratio); `calculate_team_totals` sums counting stats generically
  and special-cases ratios and `WIN%`.
  - `BLKA` (times blocked): `leaguedashplayerstats` (the game logs lack it); its last-N filter is
    the team's last N games, an approximation.
  - `TECH`: play-by-play scan, `pull_technical_fouls.py`, one fetch per game ever
    (`pbp_scanned_games`). Counts `Foul` actions whose subType contains "Technical" by players
    (coach/team techs and defensive 3 seconds drop out). Unscanned games count 0.
  - `WIN%` ("Wins"): per player, wins per game played (game log `WL`). Before the season's
    first game (`is_preseason`) and before player wins exist: his current team's strength
    (`projections.team_strength`, see projections.md), since
    his wins came with last season's team (Anthony Davis: Dallas-era .500, Washington .207).
    In a week projection a player's wins are the summed log5 chances of his team winning each
    game he is active for (`week_schedule`, from `team_strength`: projected wins faded into the
    real record).
- **Positions and slots.** `roster.slots`: the `active` starting slots from `SLOT_TYPES` (PG SG G SF
  PF F C UTIL), e.g. Courtside `PG SG G SF PF F C UTIL UTIL`; empty = all UTIL. A player's positions
  are the league's imported eligibility (`league_player_flags.positions`), else NBA's
  (`Player.positions`, the roster listing "G-F", filled by `pull_api_data.py`). `POSITION_REACH`:
  a position fills its own slot and its group (PG -> PG, G), and NBA's generic G/F reach every
  slot of their group, so leagues work before an import. Beside a PG/SG/SF/PF, G and F are Yahoo's slots (an SG is
  listed SG, G) and fill only themselves (`slot_reach`). `player_stats.fill_slots` picks the
  lineup: players best first, each gets in if the ones already in can be reshuffled to make room
  (augmenting path). Players that fit the slots form a transversal matroid, so this greedy is the
  best lineup for any ranking. Test: `test_league_rules.py` (9 centers score less than a balanced
  roster with slots, the same all flex).
- **Daily vs weekly lineups** (`roster.daily_lineups`). Weekly: `best_starters` (fill_slots on the
  healthy roster by Z-SCORE) play every game. Daily: each day `fill_slots` over the players whose
  team plays (`player_week_games`); injured players hold a spot and score nothing, and a pickup
  means choosing a drop. Opponents are modelled the same way.
- **Weekly matchup model** (`team_week_totals`, `category_margins`, `category_win_chances`): a
  team's weekly totals, each with a variance from per-game noise (catalog `noise`: variance per
  game = coef x the player's per-game stat; `attempt_sd` for ratios; wins are coin flips at each
  game's log5 chance). The constants come from the 2025-26 game logs: points swing 3.4x their mean,
  most counting stats 1-1.5x. A category's margin is my lead in SDs of the difference; P(win) is
  normal on it. A roster's value is its expected categories won (points leagues: the chance of
  winning the week). One model for the Lineup Optimizer and the CLI
  (`lineup_optimizer.py`); the old hand-tuned lineup score and its weight table are gone.
  **Calibrated 2026-10-13** (`.horizon/weekly_model_backtest.py`: 2025-26 logs, Dec-Apr, 4,800 random
  10-player head-to-head category matchups from the top 150 by minutes, each player's season-to-date
  average): single-game noise alone was far too sure (it called 96% categories that won 83%, 4% ones
  that won 15%). Two fixes, both in `player_stats.py`: `AVAILABILITY` 0.86 (a healthy-looking player,
  one who played in the last 7 days, played 85.5% of his team's games; the level each untagged player's own rate is scaled to,
  lineup-optimizer.md "Own play rate"; a game counts that fraction, and
  in daily leagues a bench player covers an absent starter: `_lineup_chance`, by slot in positional leagues; today's games use 0.99, lineup-optimizer.md "Today is not 0.86",
  plus the variance of games played) and `SD_SCALE` 1.5 on the difference's SD (log-loss optimum
  k=0.6-0.7 for counting categories, 0.7-0.75 for FG%/FT%; it covers projection error, minutes swings and
  teammates' correlated nights). Log-loss .644 -> .577. Still a little overconfident at 90%+.
  Known-injured players still count 0 for the whole week (the flag has no per-game dates).
  **Every WSOP category (2027-01-01**, `.horizon/wsop-category-backtest-2027-01/`: 6 of 10 start daily, app rates, 2025-26 fit,
  2021-25 and 2026-27 held out): all stay at 1.5. Alone, 3PM, REB, A-TO, BLK and W fit 1.14-1.24 (held out 1.08-1.14): at 1.5 the
  favourite won 65-77% where it said 61-72%. **Don't give them their own factor**: categories move together, and 1.5 makes up for
  that in the week's win chance (80%+ calls said 86%, won 86%); with 1.2 on those five it said 87% and won 84%. TS% 1.46, times
  blocked 1.40, PTS / NFT / STL 1.2-1.36. Technicals unproven: 1.30 [1.06-1.68], 7 held-out weeks.
- **A week under way** (`week_actuals.py`, owner 2026-10-26): the Lineup Optimizer works mid-week and mid-game.
  Played games are facts: Daily Leaders' ESPN slates (`daily_leaders.slate`, matched to rosters by `norm_name`) give
  every line; final games count as their box score, a game in progress as its box score so far plus the share
  still to play (`game_left`, by clock), and only unplayed games stay projected (`Week.remaining`, `day_weights`
  into `player_week_games`). The played part rides as `carried` through `calculate_team_totals`/`team_week_totals`
  (ratios are formed from played + projected components; a ratio's variance only from the unplayed attempts), so
  a category's chance converges to 0/100% as the week ends. `/api/analyze` adds `progress` (started, live, final,
  partial), `current.leading` (categories I lead now) and per-category `now_mine`/`now_theirs`; `mine`/`theirs` stay
  whole-week totals. **Canon (owner 2026-10-29): in a Fantrax league the played part is Fantrax's own** (`fantrax_canon.py`):
  `getLiveScoringStats` with `viewType='1'` + `date` gives, per day, every team's ACTIVE-slot players and their lines, so
  adds, drops, bench moves and the OPPONENT's real lineup are all in (a dropped player keeps what he played for the team
  that counted him; one added Wednesday has no Monday line). `Week.team(canon=)`: default = my Fantrax team id, the
  opponent passes its own, the league-average path passes False. Fantrax decides which player-days count and the nine
  categories' values; ESPN's line for the same player-day adds attempts (FGM = FG% x FGA, same for FT) and any category
  Fantrax doesn't show per player (`week_actuals.canon_carried_impl`). `/api/analyze` adds `canon` (Fantrax's own period
  totals vs ours, `diff_*` 0 = agrees; the page shows "so far = Fantrax's lineups" or "differs from Fantrax") and
  `progress.canon` (true; false = Fantrax unreachable, fell back to the guess; null = not a Fantrax league). Checked
  2026-10-29 (Guillotine week 2): all 9 categories x both teams equal Fantrax's page. **Trap (2026-11-14):** `slate` froze a game at its first final fetch, but ESPN corrects box scores (FGA, REB,
  STL) for hours after; the stale FGA showed as "differs from Fantrax" (FG% only; Fantrax has the corrected numbers).
  `daily_leaders.recheck` refetches every final box score 30 min and 3 h after the night's last game went final and at 09:00
  Eastern next morning, replaces changed lines in memory (season stats come from the guarded nightly NBA pull). The NBA game log is not the referee: it is pulled at the
  buzzer and a late game can sit in it half-played (2026-11-13 LAC-OKC: NBA rows 103/105 vs final 113/112). So the nightly pull is guarded too:
  `nightly_stats` passes ESPN's final scores (`--scores`) and `pull_api_data.night_is_in` exits NOT_YET (retry in 30 min, give up
  after 12 h) until the NBA PLAYER log's per-game point sums equal them. **Trap (2026-11-08):** a day with no NBA
  games (Election Day 2026-11-03, Thanksgiving) answers with the PREVIOUS day's lineups, its own date in `displayedSelections.date`;
  `fantrax_canon._day_or_empty` drops a reply whose date isn't the one asked, else Monday counted twice (app 4-5, Fantrax 5-4). Cache: past days 6 h, today and
  yesterday 90 s. Future days are still our projection (Fantrax's future lineups are whatever is set so far).
  What-ifs pass `owned=` (today's roster): a pickup adds only unplayed games.
  **Yahoo canon (owner 2026-10-30, `yahoo_canon.py`, behind the platform-agnostic `canon.py`):** same idea for Yahoo leagues. Per day, `league/<key>/teams/roster;date=D/players/stats;type=date;date=D`
  gives every team's roster with `selected_position` and `player_points`; players in BN/IL/NA or without a game that day are dropped, the rest carry
  Yahoo's own points as `FPTS` (`canon_carried_impl` prefers it over re-scoring ESPN's line). Bug it fixed: a player
  picked up mid-game got his full-game points counted although Yahoo put him on the bench. No per-team totals check
  (Yahoo's scoreboard `team_points` was equal by hand on 2026-10-30).
  **Limits (no canon: Fantrax down, Yahoo unreachable):** rosters are today's (no transaction history), so a player added
  Wednesday also gets his Monday line and one dropped Tuesday is missing; a past day's daily lineup assumes the best
  fitting players with a line started (the lineup you set is not read); wins count once a game is final. Before the
  first game the week is the pure projection as always.
- **Mid-week pickup timing** (owner 2026-10-26): a claim has a DAY. The add plays from it, the drop until the day before
  (`player_week_games(windows=)`, `_claim_windows`); a game under way is closed to new lineups (only players already in that
  day's lineup keep it) and its players can't be dropped that day (`Week.can_drop_on`); the earliest claim is today
  (`Week.start_day`), so a game that has tipped never counts for an add. `rank_moves` returns ONE `Move` per candidate: his
  best (drop, day). Stage 1 scores every drop at the add's first catchable game (`add_games`); later days evaluate every drop
  who plays between the previous option and that day, plus drops locked at the first (verified against a full search of all
  drops x days: 0 misses in all three leagues). `best_moves`/`plan_stage` chain claims with windows + ghosts (dropped players
  still playing earlier days) and emit `day`. `/api/analyze?day=YYYY-MM-DD` is the what-if's claim date (default now); its
  `what_if` has `day`, `day_options`; `/api/pickups` rows have `day`, `day_options`, `days` from the claim day, and the payload `today`.
  Assumes a claim takes effect at once (if the platform processes claims overnight, today's games don't count). Weekly-lineup
  leagues swap for the whole week (no day options). Cost: `/api/pickups` ~1.1-1.6 s.
- **Opponent** (`Week.opponent`): the week's scheduled opponent once its roster is in, else the
  average of the league's other teams still playing, else none (the Lineup Optimizer shows my
  totals only, "opponent TBD"; pickups judge against a copy of my team).
- **Pickups** (`rank_moves`): for each of the 250 best free agents (Z-VALUE) whose team plays that
  week, every drop is tried; gain = change in expected categories won. **With an open spot nobody is dropped** (`drop_options`; owner 2026-12-26: an
  injured Edwards tied with the open spot and was the drop shown for Eason). Moves
  rank by gain + 0.01 x the change in summed margins (SDs), so when a week is as good as won or
  lost (Courtside against a weak team: 0.99+) a bigger margin still ranks first instead of
  everything tying at 0. The Lineup Optimizer's candidate list shows single moves; its best pickups
  (`best_moves`) are greedy up to `claims_per_week` (Courtside 5): best move, then the best on top
  of it among the previous step's top 30, until nothing helps. Exhaustive claim combinations
  (5 of 150) are out of reach. ~0.4 s per league-week. `/api/analyze?add=&drop=` (repeatable) is
  the what-if; `moves=true` adds the best pickups.
- **Pickups per week are the league's own** (`claims_per_week`: Courtside 5, WSOP 1, Guillotine 1) and use-or-lose: they
  reset each week, none carry over (owner 2026-12-10). Never advise "saving" one for a later week; to load up for a hard
  opponent, spend the week before's late pickups on players with a big schedule in his week. A free claim slot is not a free claim: off waivers
  in a FAAB league it costs its bid too ("Waivers and FAAB").
  **The count resets at Monday midnight: Fantrax Eastern, Yahoo Pacific (3 am ET)** (owner 2026-12-26; `matchup_view.CLAIM_RESET`).
  Checked: both Fantrax leagues show adds at 12:00 am Monday; Yahoo Courtside adds from 3:00 am Monday counted toward the
  new week (counting them in the old one gives two teams 6 of 5).
  Yahoo daily points leagues (Courtside) also get a **week plan** from an ILP (`claim_planner.py`, `/api/plan`): IL
  moves, the freeze and waiver locks included; `best_moves` stays for the CLI and other leagues. lineup-optimizer.md "Week plan".
- **Stage plan** (`plan_stage`, `/api/stage-plan`, `python lineup_optimizer.py <league> proj false true`): guillotine
  leagues only. The claims for each remaining week of the current stage: beam search (4 rosters) over `rank_moves`,
  each week judged against its scheduled opponent, the roster carrying over, so a claim that pays next week's
  4-game slate shows. A path is ranked by **P(we are cut)** (`StageCut`, payload `cut_chance`), less `STAGE_TIEBREAK`
  (0.01) per expected category over the stage (categories only break near-ties). P(cut): this stage's records so far
  ("Records": `w + t/2`, `score` summed, stage weeks only), every alive team's week (`Week.team`, as the opponent is
  built), my scheduled opponents; the other teams are paired at random each draw (only my pairings are stored), each
  category its own draw (`category_win_chances`, as `week_win_chance`), the bottom `per_stage` on wins then category
  points are cut (final stage: all but the top, i.e. P(not winning)); 20,000 draws, the rivals' drawn once, so paths differ by my chances alone. P(cut) covers `most_categories` and points leagues only: an `each_category` guillotine (standings count categories, not weeks) ranks by expected categories and reports `cut_chance: null`. The roster after a path's
  last claim is held for the stage's later weeks. Every ranked claim is scored (a top-N by the week alone dropped
  claims that pay the week after). `expected_wins` and `faab_wins`
  (used of `faab_per_stage`) are in the payload. Claims per week = `claims_left` (the current week: what Fantrax says is left, so a used claim
  plans no add and lists no alternatives this week; later weeks: `claims_per_week`). Shows 5 next-best claims per week (the blind auction can be lost),
  by the P(cut) of the path with that claim instead. Checked 2026-12-22 against the private stage sim on the same rosters
  and availability: the same claim order (Kendall tau 0.98 on the sim's availability, 0.93 on the app's; the swaps were
  pairs under half a point apart); `StageCut` reads about 1-10 points higher, widest at the tail (each category drawn on its own: a narrower week
  than the sim's SD 1.6). The sim's season-style
  availability (`availability.rates` per player + back-to-backs, as `season_odds`) reorders claims more than the
  objective does: an open choice, not switched. Not modelled: FAAB bids, the
  next stage's pool before the cut (whose players a cut will release; once a team is eliminated here its players are
  free agents, so the plan sees them), waiver processing time, the rivals' real pairings. ~25 s (was ~13).
- **Team Standings** (Standings tab) is a power ranking, not the league's real standings. `view=per_game`: one
  game each of every team's `best_starters`. `view=week`: the current fantasy week through
  `player_week_games`. Injured players are left out unless `healthy_only=false`. Ranked by the sum
  of category ranks, which in a points league is the rank by projected points. `playoffs.teams`
  draws the cut line. Its W-L-T column (points leagues: W-L) is the real record ("Records"; guillotine: the current
  stage; playoff weeks left out) and sorts the table: `standing` = wins + ties/2, then FPTS / category points.
- **Records** (`matchup_results`, 2026-12-22): every finished week's head-to-head result per team, as the platform
  records it: `w`/`l`/`t` is the matchup result (the unit both platforms' standings count in our leagues: points and
  most-categories), `score`/`opp_score` the FPTS or category points. Sum a span for a record. Yahoo: `scoreboard;week=N`
  (`parse_scoreboard`, also behind `season_odds`), the matchup's own `winner_team_key` / `is_tied` (nested
  `stat_winner` keys are category winners), `postevent` weeks from the last stored one (re-read for stat corrections), in `pull_yahoo.py sync`.
  Fantrax: `getStandings` `view=SCHEDULE` ("Record vs Fantrax" below), the `Pts` cells compared, weeks ended before
  today, all re-read and corrections updated, in `pull_fantrax.py rosters`. A guillotine team gets no rows after its cut
  stage (Fantrax pairs cut teams with each other in filler weeks: 4.5-4.5 Pts ties, every category 0, shown as T);
  filler rows stored before the team was marked eliminated are deleted on the next `--apply`. Matched Yahoo's and Fantrax's standings pages for
  every team 2026-12-22 (Fantrax's guillotine page shows the current stage only). Not handled: an each-category
  league, whose standings count categories (none synced).
- **Record vs Fantrax "Season Stats"** (owner asked 2026-11-30). Season Stats is roto on season totals and
  doesn't decide the H2H record; judge luck by all-play (each week's line against every team). Source:
  `getStandings` `view=SCHEDULE`, one table per week, rows paired (0-1, 2-3...). Compare cells **by position**:
  the wins category is headed `W`, same as the matchup W column. `TF` and `BLKD` lower wins. Reproduced
  Fantrax's result for all 96 team-weeks (WSOP weeks 1-6). Owner then: 1st in Season Stats, 3-3, all-play
  4.3 expected wins (4th of 16), 40.9 expected categories (3rd) vs 37 won; all 3 losses by one category.
  Rest-of-season title odds (weekly model blended with all-play rates; assumptions inside): gitignored
  `.horizon/wsop-standings-2026-11-30/` (`season_sim.py`, `RESULTS.md`).
- **WSOP playoffs are 12 teams, seeds 1-4 bye round 1** (commissioner, relayed by the owner 2026-10-04 and
  2026-11-30), four rounds Feb 15 - Mar 21 (weeks 18-21; Fantrax's rules page said 2 periods in October, 4 on
  2026-11-30; our weeks 20-21 added then). **Don't take Fantrax's `getLeagueInfo` `playoffs.numPlayoffTeams` (4)**:
  matchups are entered by hand and the field is stale (it misled an agent 2026-11-30).
- **Courtside playoffs are single-week rounds** (Yahoo settings, re-checked 2026-12-08): 8 of 14, reseeded, weeks 19/20/21
  (Mar 8-28), `has_multiweek_championship` 0. The two-week matchups are regular-season weeks 7 and 17 only.
  **The weekly model runs ~10% over real scores** (real/model FPTS per day, weeks 1-6, today's rosters, no claims: league
  median 0.90, range 0.77-1.03; an inactive team 0.57). Mostly depth no roster can play: held to the roster limit, as
  `season_odds` does since 2026-12-22, the median is 0.97 (the rest: it assumes perfect lineups; 0.93 since 2026-12-23, with
  what pickups added taken out of the real scores). Calibrate by team before simulating
  standings. Title odds, seed paths, trade sims (gitignored): `.horizon/courtside-standings-2026-12-08/`.
  **`Week.returning` is a one-week tool:** it drops any return game under `RETURN_MIN_CHANCE` (.5) and SLIP past +28 days is
  extrapolated, so a season-horizon sim must lift the cutoff (it zeroed March returners in the playoff weeks).
- **Player value** (`calculate_overall_scores`): per category, a z-score of the per-game value
  against the scaling pool (1.8 x `teams_alive x roster.size`, `SCALING_POOL_FACTOR`, re-ranked 3
  times from the qualified players; bigger than the drafted set because it tracked categories won
  better, draft-strategy.md "10 spots"), capped at ±3, then summed (`VALUE`; `Z-VALUE` without punted categories). Ratios are
  scored as impact, attempts per game x (rate shrunk by `prior` - pool rate). Display scores are
  0-100: per category 50 = the scaling pool's average, 0/100 = ∓3 SD; overall (`SCORE`,
  `Z-SCORE`, the UI's OVR) 10 points per SD of value among drafted players. Don't reintroduce min/max scaling
  (garbage-time players set the scale) or a logistic squash (it priced specialists like Gobert
  64 spots too low); both were tried 2026-09. Non-auction leagues show the draft round (value
  rank / teams) instead of $.
- **Auction values** (`calculate_auction_values`): value over replacement. Each drafted player
  (`teams_alive x roster.size`) costs $1; the rest of `teams_alive x budget` goes by (value -
  first undrafted player's value) ^ `draft.price_exponent`, rounded to whole dollars that add up
  to the budget. `/api/fantasy` prices every timeframe (`auction_value_<period>`) so the table's
  $ always sits on the same stats as its rank. **One projection** (2026-10-24; was three: model, preseason-adjusted, "recent form"): the stats choices are
  `projected` = "Projection" (the default everywhere; the model moved by preseason games, then by his real games,
  per stat, last 10 weighted extra: projections.md "In-season update"), `season`, `10`, `5`. `_proj` stays as the
  unfaded model line (Projections tab, what-if, the card's first row), not a stats choice; an older client's `proj` / `pre` falls to `projected`.
  `player_stats.default_stat_type(league)` is `projected` once this season has a projection or a game, else `season`.
  A player with no line (2 of 517 on 2026-10-24) keeps the old recent-form numbers in `_projected` but sits outside the scaling pool. Players under
  `games_floor` are flagged `small_sample`. Fit the exponent to the league's past auction prices by rank (least squares
  over the drafted players); the owner's league stores its fit (a gitignored
  `draft_history_price_curve.json` holds the price curve it came from).
- **Guillotine leagues** (`elimination.stage_weeks`, e.g. `[3,3,3,3,3,3,2]`: six 3-week stages + a 2-week final; empty = ordinary
  league). Stages are consecutive schedule weeks; after each stage but the last, the
  `per_stage` worst records are eliminated and every record resets. `LeagueConfig.stage_info()`
  (in `to_dict()`, so the header shows it) gives the stage, its weeks and dates, teams in it and
  the trade window (first week of a stage). The official rules play the 2-week final as one matchup; the app scores
  its two schedule weeks separately (not modelled, noted 2026-10-14). Eliminating a team (`/fantasy-teams/<id>/eliminate`,
  Standings tab: tap the team, Edit team) sets `fantasy_teams.eliminated_stage`, saves its roster to
  `released_roster` and releases the players to free agency, so pickups see them; `/restore`
  undoes it minus players another team took since. **Fantrax keeps listing cut teams** (and lets them bid), so
  `pull_fantrax.py rosters` eliminates them itself (`eliminate_cut_teams`, owner 2026-12-27): a team with no player on
  its Fantrax roster that is also bottom `per_stage` of the stage that last ended (wins + ties/2, then category points;
  all three 2026-27 cuts so far match). The commissioner empties the rosters between Sunday night and ~8 am ET Monday, so
  the next hourly run releases the players and the bid targets have them. Never on the standings alone (a tiebreak guess), never on an
  empty answer alone. Undo (Edit team) sets `restored_stage`: the sync won't cut that team for that stage again.
  While the stage still owes a cut, an emptied team that isn't bottom is pushed to the owner (Pharos incident
  `cut-<league>`: once, a reminder every 12 h, an all-clear when fixed). Left as is: a cut team that claims a player
  before any run saw it empty is neither cut nor pushed (cut it by hand).
  Yahoo leagues: by hand. The sync skips eliminated teams so it never gives them players back, and `pull_fantrax.py schedule` stores a cut team as no opponent for weeks after its cut stage (the field is the opponent; earlier weeks keep it) (2026-12-08: four cut Guillotine teams were never eliminated and stayed ranked). Eliminated teams drop out of the League standings
  and of the league-average opponent; Standings marks the bottom `per_stage` rows by the real stage record
  ("Records": wins + ties/2, then the stage's FPTS / category points, then the power ranking; the stage plan reads the
  same records for its P(cut), "Stage plan"). **Valuation counts
  teams alive** (`LeagueConfig.teams_alive` = `num_teams` less eliminated teams; ordinary leagues: `num_teams`): z-score
  pool, OVR, rest-of-season replacement, auction $ and Daily Leaders' scale (Daily Leaders and the player card share a 1-hour stats cache keyed on settings, so both lag an eliminate by up to an hour). Fewer
  teams = a shallower pool, so replacement rises and free agents' value / $ / ROS fall (2026-12-08, 10 of 14 alive: pool
  252 -> 180, the top free agents' Z-VALUE about 1.1 lower; ranks barely move). Pickup gains (expected categories won) don't use the team count. `faab_per_stage` is a
  hand-set rule: the stage plan shows the count used, nothing enforces it.
- **Waivers and FAAB (owner 2026-12-11: "a truly organized league setting and a competent model", after a FAAB re-claim
  of a player we were told to drop).** `waivers` = `claims_per_week`, `faab_budget`, `period_days`, `tiebreak`
  (`priority` | `standings`), `min_bid`, synced from the platform ("Rulebook"): Yahoo `league/<key>/settings`
  (max_weekly_adds, waiver_time; FAAB ties go to the rolling priority) in `pull_yahoo.py sync`; Fantrax `getLeagueRules`
  (claims a week, bid tie-breaker, claim budget, minimum bid, days on waivers) in
  `pull_fantrax.py rosters`. On both platforms free-agent adds and waiver claims share the weekly count. Per team:
  `fantasy_teams.faab_balance` / `waiver_priority` (Yahoo team fields; Fantrax `claimBudget` in getTeamRosterInfo, no
  priority). Winning bids (`waiver_bids` table; neither platform shows losing ones) from Yahoo `transactions;type=add`
  (`faab_bid` on adds from waivers, Eastern date) and Fantrax's executed WW claims. Who is on waivers and the day he
  clears (`league_player_flags.waiver_until`): Yahoo's waiver list, and Fantrax's `getPlayerStats` `ALL_AVAILABLE` column
  `Sta` ("W", with "Off Mon Dec 28, 3:00 PM EST" in its tooltip, no year; 7 rows matched Fantrax on 2026-12-26). A tooltip
  that doesn't parse stops the run rather than store the player as free. Both syncs are hourly.
  **Bid price** (`waiver_bids.prices`): a rival's ceiling = min(balance, his top winning bid this season); `tops` beats
  every ceiling ($1 more, or equal when our priority wins the tie; not a guarantee: a rival with money can go past his
  top); `bid` = the same over only what each rival paid for
  players no better than this one (last-10 FP/g at the claim <= his now + 1, 5+ games; points leagues, else None).
  Courtside 2026-27: 33-37 FP/g claims went for $26-55, 22-30 mostly $2-12, so price follows level (one free-spending rival
  short on money can set most mid-level bids; player-level numbers stay in gitignored `.horizon/`). Shown on the week plan's bid chip. **Not
  modelled:** the bid's cost in the plan's objective (no FPTS-per-$ rate to defend), losing bids, a rival with money who
  has never bid (ceiling 0).
  **FAAB is the small lever** (chained plans + season sim, Courtside week 9, 2026-12-23; `.horizon/faab-streaming-2026-12-23/`): every
  claim the plans make to the season's end is on an uncontested, free player, and those are worth +12 title / +13 playoff points over
  no claims (range +9..+15 title on STREAM_CAPTURE's 90%). Weeks 19-21 carry most of the title part. Money adds about +0 title for a
  29 FP/g player, +2..+4 for a 33+ one; holding it for the playoffs does not beat spending it when such a player is dropped.
  $20+ claims this season: 33 FP/g in the 10 games before, 27.8 after (n=6).
- **Schedule.** `[[week start, opponent abbreviation], ...]`; a week ends the day before the next
  starts (last week: 7 days). `LeagueConfig.weeks()` (in `to_dict()`) gives each week's start,
  end, `days` (Courtside weeks 7 and 17 are 14) and `playoffs` (from `playoffs.first_week`); every
  week picker labels range and day count (`frontend/src/weeks.js`) and opens on the week being
  played until 11 pm local on its last day, then the next. The player table shows each NBA team's GP for this and
  next week (`config.current_week`/`next_week`). Empty schedule: Monday-Sunday weeks, no opponent.
  "Fill weeks from NBA calendar" (`/api/leagues/generate-weeks`) makes opening day + every Monday
  from the stored NBA schedule, opponents blank. Fantrax leagues: `pull_fantrax.py schedule` copies
  Fantrax's scoring periods and my opponents (by Fantrax team id; playoff opponents stay blank, seeding
  decides them) and fills an unset `playoffs.first_week`. Playoff weeks already set are kept: Fantrax's
  matchup list can run past the real rounds (check the settings page; WSOP's playoffs are below). The NBA leaves the Cup knockout window (Dec 4-11
  in 2026) unscheduled until the group stage ends, so those days have no games until a later
  schedule pull.
- **Daily Leaders** (`daily_leaders.py`, `/api/daily-leaders`, the live board on the Tonight tab): every
  stat line of a day, ranked by the selected league, rows marked mine (highlighted) / taken
  (dimmed) / free. **Mine means mine in ANY league** (`my_players_everywhere`, row field `mine_any`; frontend
  `isMine`/`ownerKey` in `dailyLeaders.js`): the highlight, the My team filter and its count ignore which league is selected;
  the gold overlay is bright only when he is on my team in the selected league (`owner === 'mine'`); mine only in another league (free or taken here) is gold AND dimmed (owner 2026-10-31), and a taken one keeps the other owner's initials chip. Scoring and `owner` stay the selected league's. **Source is ESPN's public site API** (scoreboard + one `summary` per game):
  cdn.nba.com answers this host 403 and stats.nba.com box scores are empty while a game is on
  (checked 2026-10-09), so neither can be live. ESPN's box lacks times blocked and techs; both
  come from its play-by-play (a block play's first participant is the shooter; "technical foul"
  minus defensive 3-seconds, never "technical free throw"). Players match NBA ids by
  `projections.norm_name` (185/185 on 2026-10-08). **Refresh:** a background poller thread
  (`start_poller`, started by `backend/app.py` outside pytest) refetches today, and yesterday until
  its late games are final, every 75 s while a game is on (`REFRESH_SECONDS`; 2026-10-20, was 5 min; sized so a
  15-game night is ~2,200 calls, under the ~2,500/day guess; `espn_calls_today` in the API response counts
  the real ones, tune against it; watch for 429s, revert to 300 if it throttles (none in the API logs through 2026-12-21); a game counts as
  on once its start time passes, whatever ESPN says), at the first tip-off, every 3 h before it
  (hourly in the last 3 h, so a game moved earlier shows up within the hour), never once all games
  are stored final. The 3-h check can't swallow a game: the tip time always cuts it short. If the
  poller is 2 min overdue (stalled thread, slept machine), a page request fetches itself. It sleeps until the next
  of those is due (`due_at`; 30 s..3 h), not on a fixed tick: a simulated 8-game day wakes 79 times
  (a 60-s tick: 1,440), 7 pm-1 am every 5 min, otherwise every 3 h. A refetch costs ~0.9 s CPU
  per 5 games (play-by-play parsing). The page is ready when opened; page requests read the cache
  (they fetch only a day nobody cached, or another date) and the Refresh button has a 60-s floor (`FORCE_FLOOR_SECONDS`). Only unfinished games are refetched; one
  failed game keeps its last lines and retries next pass. ESPN publishes no limit (hobbyist docs
  guess ~2,500 calls/day); a 15-game night is ~550 at 5 min, ~2,200 at 75 s (scaled from the 5-min figure; finished games drop out). It does drop TLS handshakes now and
  then (SSL EOF on 2 of 6 calls, 2026-10-09), hence the kept-alive session with backoff retries.
  Default day: yesterday until noon Eastern (`SCOREBOARD_FLIP_HOUR`), then today.
  **Logos + channels:** team logos are NBA's primary SVGs (`cdn.nba.com/logos/nba/<team id>/primary/L/logo.svg`, answers this host 200), saved once to `frontend/public/logos/<NBA abbr>.svg` (30 files); the UI maps ESPN's GS/NO/NY/SA/UTAH/WSH to them (`LOGO_ABBR`). Channels come free in the scoreboard call (`comp.broadcasts`: national / home / away names) and show in a modal opened by tapping a scoreboard chip (X, outside tap or Escape closes; its button toggles the only-this-game filter); ESPN fills them in close to tip-off, so a far-off game reads "not announced". The poller rechecks a not-yet-started slate at 7, 10, 12, 14 and 16 Eastern (`CHANNEL_CHECK_HOURS`, one scoreboard call each) on top of the 3-h/hourly checks, so channels are in by midday. Tomorrow's slate isn't polled.
  **Game progress / on court:** the same `summary` call carries `plays`, so no extra request: the
  box score's `starter` flags seed each team's floor, every "Substitution" play (participants
  `[enters, exits]`, team id on the play) is replayed, and a live game's lines get `ON`
  (verified 2026-10-15 on a finished game: 5 per side, 0 exits of a player not on the floor).
  It is as fresh as the 5-min refetch. The scoreboard adds `period` + `clock`; a player row gets
  `game_period`, `game_clock`, `on_court`, and `game_result` ("W 144-128", own score first, final
  games only). UI: four quarter pips under the name, the current one pulsing red on the floor and
  plain grey on the bench; a final game shows only the muted result. DNP: box-score athletes with
  `didNotPlay` stay off the stat lines (`_dnp`, so folds and pools ignore them) and come back as
  last-ranked rows (`dnp`, `dnp_reason`) only for rostered players of a finished game.
  Category leagues rank by summed z per category: (game value - scaling pool's per-game mean) /
  the SINGLE-GAME noise SD from the matchup model (`noise`, `attempt_sd`, wins a coin flip),
  capped at +/-3, ratios as impact. Wins count once final. **Don't switch to the OVR scale**
  (between-player SD of season averages): single-game noise is 1.1-1.2x that SD for PTS/REB but
  3-6x for STL, TECH, WIN%, TS%, FG%, FT%, so on the OVR scale every winner gets +3 W, one tech
  -3, an efficient 10-shot night +3 TS%. Measured on 2026-10-08 (WSOP): 1.84 capped cells per
  player vs 0.09, and a 12-3-0 line (2 stl, 2 blk, a win) ranked first over a 22-10-3-blk line.
  The two orders still agree broadly (Spearman 0.94, 8 of the top 10 shared, both leagues).
  Price of the cap: one technical is -3 in a TECH league, more than a 28-point night earns (+2.2 PTS): 10-13 Reaves 28 pts, 1 tech, 7 TO ranked 37th, under da Silva's 18. Matchup math agrees (one tech is ~2.5x the category-win swing of +14 points), so the page names the drag instead of softening it.
  **Signals** (`daily_leaders.signals`): *pace* (▲/▼ by Val) = tonight vs his own per-minute norm:
  expected = projected per-game line x (minutes tonight / projected minutes; `_proj` is the only
  timeframe with minutes, so real season minutes are a later pull), per category (tonight -
  expected) / single-game noise for that many minutes, capped +/-3, summed / sqrt(count); W, DD,
  TD, +/- skipped. So a hot first quarter shows, and a short stint needs a bigger surge; 6-minute
  floor; arrow at |pace| >= 1.5. Look (`frontend/src/dailyLeaders.js`): Val's colour is the
  night's quality (green/red at +/-1 and +/-3; FPTS plain), the pace mark has its own colours (sky
  up, amber down) and three steps (faint < 2.5, full, doubled >= 3.5), grey when it disagrees with
  Val (ahead of a low norm on a night that still hurt): a green arrow on -5.3 read as a good night. 2026-10-06..08: SD 1.07-1.15 in category leagues (≈N(0,1)), ~10%
  up / 5% down; the points league runs narrower (SD 0.75, ~4% flagged: its 6.0x FPTS noise looks
  high for preseason minutes, recheck in season). *Minutes* (green `27m`): >= 1.25x and +5 over
  projected minutes (15-18% of preseason lines; rotations). *Streak* (🔥/🧊): last-10 SCORE vs
  season SCORE, +/-8 (0.8 SD of value), off in preseason and under 10 games. The *Pickups* chip was merged into *Available* (2026-10-17, owner): one free-agent chip, ordered by the Best/Pace toggle; a saved `pickups` filter reads as Available. The owner chips multi-select (saved as `"free,mine"`; none lit = All). `isPickup` (pace up, or minutes up at pace >= 0.5, or hot; never a negative-Val night) is no longer shown.
  **Preseason** is per game, from ESPN's season type (1 pre, 2 regular, 3 playoffs, 5 play-in);
  the stored schedule agrees (`season_first_game`: 2026-10-20). Starters sit second halves, so
  minutes are rotations and raw Val favours reserves: no minutes flag, arrows hollow (△▽), default
  sort Pace (a Best/Pace toggle, remembered per league once picked; Best = Val, the server's order; renamed 2026-10-14 because the pinned column showed Val under a Pace order and read as random), Pickups = pace up among
  rotation players only (projected 15+ min: 2-12 a night on 10-06..08 vs 7-17 without). No
  on-page note (owner removed it 2026-10-09). Regular-season games switch all of it back on their own.
  Season averages take each game as ESPN calls it final, and the official NBA pull confirms them
  after the night (`game_log.py`, `nightly_stats.py`, ops.md); the page's pools and baselines
  rebuild on each. `daily_player_stats` (old per-player nba_api scrape) is no longer written or read.
- **Team Manager** (`/api/team-rosters`, one request for every team): rosters best first, each
  healthy starter's slot (BN = bench) and the starters' average OVR from `best_starters`, and
  spots used against `roster.size`.
- **Upgrade from the single-league app.** `init_db.py` adds the columns/tables and imports teams
  with no league as `league-2025-26` (that league was removed 2026-09-30; backup in `.horizon/league-2025-26-backup.json`), with the rules `fantasy_config.py` used to hard-code and
  `league.json`'s `my_team`/`schedule`. `league.json` is no longer read.
