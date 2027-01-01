# Projections

This season's projections: players (the `_proj` stats basis, "2026-27 projection" in the UI) and
team wins (`team_strength`). NBA-wide, shared by every league.

- **Data.** `player_seasons` (history, `pull_history.py`, one nba_api call per season);
  `player_projections` (one row per season x source x player, per-game line + games);
  `team_projections` (season x source x team wins; source `owner` holds the owner's +/- wins);
  `projection_adjustments` (owner: `production` factor, `games` override). Third-party numbers
  live only in MySQL; the research CSVs they came from stay out of the public repo.
- **Sources.** `pull_projections.py`: `espn` (ESPN's unofficial fantasy API; a row with games
  but no stat line is not a projection, a missing stat otherwise means 0) and `model`
  (`projection_model.py`). `import_projections.py players <csv> --source X` for others
  (FantasyPros, CBS, FanScout, RotoWire, a rookie survey with `--by-player`); `teams <csv>` for
  win projections. Names match via `norm_name` + `NAME_ALIASES`. `pull_fantrax.py projections
  --league <this season's Fantrax league>`: Fantrax's own projections (source `fantrax`, scale
  like the other experts); it needs the owner's saved login (`fantraxloggedin.cookie`, made from
  their Firefox session with browser_cookie3; the permission rule for it is in the gitignored
  `.claude/settings.local.json`). Fantrax projects no technicals or double-doubles (all 0) and has
  no times-blocked stat.
- **Our model** (`projection_model.py`): last 3 seasons 5/4/3 by minutes + 800 minutes of league
  average, a one-year age factor (delta method, seasons before the target only); players
  entering year 2-3 use last season only + experience curves; rookies = past picks' first
  seasons by draft range; then an **age calibration** (2026-10-16, below). Backtest (fit before each target, 2023-24..2025-26, 9-cat per-game
  value rho): ESPN .840/.847/.800, ours .829/.842/.767, last season .823/.851/.769, blend
  .848/.852/.802.
- **Audit 2026-10-16** (`audit.py` -> `out/audit.md`, `calib.py`, `breakout_shape.py` in the `.horizon` driver;
  players with 20+ games; ours 2015-16..2025-26, ESPN/blend on 2020-21, 2021-22, 2023-24..2025-26, n=1,613).
  - Per game, blend vs ESPN vs ours (MAE): PTS 2.38/2.49/2.58, REB .83/.86/.90, AST .65/.65/.71, STL .18/.19/.19,
    BLK .16/.17/.15, 3PM .36/.37/.38, TOV .33/.34/.35, FG% 2.9/2.9/2.9 pts, FT% 4.0/4.1/4.0 pts, FPTS 4.87/5.05/5.31,
    9-cat value 1.56/1.62/1.64 z. The blend beats every source on every stat but blocks (ours). ESPN runs high:
    PTS +0.8, minutes +1.5, games +9.4, FPTS +1.6 a game; ours +0.2/+0.5/+1.3/+0.4. Everyone under-projects FT% by ~.3.
  - **Biggest miss: minutes.** Players whose minutes then rose 6+ were under-projected by 2.2 z (blend; -7 FPTS a
    game), down 6+ over by 2.5 z (+9 FPTS). That's half the error and nothing in the history predicts it.
  - **Systematic: age.** Before the fix, the blend over-projected 32+ by +0.81 z / +3.0 FPTS a game and <=24 by
    -0.01 / +0.14, in every season (ours alone in all 11, ESPN in all 5). By NBA year: rookies +0.84 z (ESPN +1.09,
    ours -0.46), year 2 -0.10, 3 -0.24, 8+ +0.6. Team changers +0.81 (inflated: "changed" is read off the final
    team, so mid-season trades count). Injury-short last season (<= 40 games) +0.45 vs +0.10 on 61+.
    Games by age: flat (+6 to +8 at every age), so no games fix.
  - **Adopted: age calibration in our model** (`projection_model.age_calibration`): per age (pooled +-1), actual /
    projected per-game sums of the model's own last 6 seasons, relative to all ages, pooled with 100 player-seasons
    of 1.0; scales per-game stats and minutes, rookies untouched. Out of sample on the blend (season-demeaned
    MAE, what ranks and $ feel): 9-cat 1.547 -> 1.538 z (90% bootstrap -.014 to -.004), WSOP-8 1.960 -> 1.946,
    FPTS 4.791 -> 4.764 (-.042 to -.011), Spearman .812 -> .814 / .849 -> .851; 32+ bias +2.96 -> +2.27 FPTS. Small
    because minutes changes dominate the error. On 2026-27 it moved top-150 ranks 2.3 on average (max 13) and $
    under $1.
  - Rejected: calibrating the final blend by age (leave one season out or forward) or both layers: same gain or
    less, and it pushes the young up. A games correction by age: no age pattern. Rookie weight: too few rookies
    with 20+ games and an ESPN line (80) to refit; `source_weights.py` already found the per-type weights tie.
- **Blend** (`projections.player_lines`): experts averaged stat by stat, then
  `EXPERT_WEIGHT` by player type (rookie .9, year 2-3 .9, other .7, age 32+ .6, changed team .5)
  vs our model: fit on 2024-25/2025-26 with ESPN + FantasyPros, the experts with a past.
  Experts overrate team changers and veterans; averaging experts beat ESPN alone. Stats no
  expert projects: times blocked (our BLKA per shot x blended FGA), fouls (per minute), double/
  triple-doubles (scaled with points), technicals (per minute over the last 3 seasons, 5/4/3,
  + 300 minutes of league rate; counts from Fantrax, `pull_fantrax.py techs`, since Fantrax scores
  the category; two seasons predicted the next better than one, a heavier prior did worse).
  Owner adjustments apply last.
- **Would other weights be more accurate? Tested 2026-09-30: no, keep the blend as is.**
  (`source_weights.py` -> `out/source_weights.md` in the `.horizon` driver; out of sample, ESPN
  2021-22 and 2023-24..2025-26, FantasyPros 2024-25/2025-26.)
  - Experts miss the same players: error correlation ESPN-FantasyPros .93 (value), .96 (games);
    each with our model .83-.91. Reweighting can't fix what all of them miss.
  - ESPN vs FantasyPros: best FantasyPros share .7-.8 in both seasons, but it saves .013 of 1.37
    value MAE over equal weights (90% range .001-.032). FantasyPros is clearly better only on team
    changers (1.43 vs 1.73).
  - Experts vs our model: any expert share from .5 to .7 scores within 0.5% (WSOP-8 and 9-cat,
    4 seasons, leave one season out); one weight for everyone, per-type weights and the live
    table tie. ESPN alone is 3% worse, our model alone 5%. The per-type direction holds (team
    changers and 32+ want more model, rookies more expert).
  - By component the best expert share is ~.4 for games, ~.65 for minutes, ~.3 for per-minute
    production (curves flat); splitting the weight that way gains 1-2% on season value, not
    consistent by season. Not adopted.
  - **Projected games run high: experts by ~10, our model by ~3** (top 150: ESPN 70, ours 62,
    played 59; players who missed the season count as 0). Delivered share of projected games
    (`games_haircut.py` -> `out/games_haircut.md`, top 250 x 4 seasons): **.86 overall, .84-.90
    in every value-rank band and every age band, so ranks and $ don't move.** Not uniform on
    injury history: under 41 games last season delivers .78, projected under 55 games .64, 66+
    games last season .89. By season .84-.91 (the top 15 alone swung .77-1.12).
    **It is an average, not a forecast for one player**: ~17% of the top 250 play under 41 games
    and the rest land near their projection, so multiplying a player's games by .88 predicts him
    no better (games MAE 14.2 vs 13.9 as projected; age, last season's games and regression lines
    don't help either; sd around any line ~18 games). Use it as an availability rate (weekly
    model: x .88, x .78 after a season under 41 games), not as "he plays 58". Per-game value needs no
    shrink: actual = -0.7 + 1.02 x projected (top 150), the top 5 projected delivered in full.
  - Fantrax, FanScout and RotoWire can't be scored: Fantrax and Sleeper (RotoWire) overwrite a
    past season's stored projections with actuals, and ESPN's stored 2022-23 set is a mid-season
    one (~40 games a player; never backtest on it). Hashtag Basketball's Wayback pages hold the
    top 30 only. Untested sources stay at equal weight; dropping any one moves the 140 drafted
    players $0.7-1.3 on average (`pricing_check.py`, auction `.horizon`).
- **Breakouts by NBA year** (`breakout_by_year.py` -> `out/breakout_by_year.md`; 2,834 season pairs
  2012-13..2025-26, WSOP-8 per-game value, breakout = +2 z): the biggest jump is into **year 2**
  (+0.84 z, 32% break out), then year 3 (+0.52, 28%), flat from year 4 (+0.13, 22%), falling from
  year 6. But **projections miss year 3 the most**: the blend under-projects players entering year 3
  by 0.53 z (ESPN -0.54, ours -0.42; n=132), year 2 by 0.08, and over-projects year 6+ by 0.76.
  About $3 at $6 a z in the middle of the board. **Not applied in code: it fails out of sample.**
  Year-3 bias by season -0.01, -0.34, -1.11, -0.69 (se .25 overall); adding the other seasons'
  bias makes year-3 error worse (MAE 2.23 -> 2.26); among draftable year-3 players (projected
  value above the ~110th player) the bias is -0.21 (n=33). An owner adjustment (`production`) is
  the place for a view on one player.
- **Breakout lines** (2026-10-16, `breakout_shape.py` -> `out/breakout_shape.md`): what a +2 z year-2/3 breakout
  looks like stat by stat (286 cases, per game after / before): minutes x1.32, PTS x1.52, AST x1.52, 3PM x1.60,
  STL x1.39, REB x1.35, BLK x1.32, TOV x1.35; FG% .445 -> .467, FT% .739 -> .772. Per minute it is usage (PTS, AST,
  3PM, FTA +17-21%), not boards or blocks (+1-3%). A z of WSOP-8 value came with 2.41 FPTS a game (Yahoo weights).
  `player_stats._what_if` scales a year-2/3 player's projection along that shape (multiplier ** t), t solved so his
  value in the league rises by `BREAKOUT_Z` (2) or, for third-years, `YEAR3_BIAS_Z` (.53); in a points league by
  that x `FPTS_PER_Z` fantasy points (+4.8 a game for a breakout). `what_if` on `/api/fantasy` and
  `/api/projections/players`: `{breakout: $, corrected: $, lines: {proj, breakout, corrected}}`; the Projections
  tab shows the lines (click a player, or "Year 2-3 only"), the auction board the $ tags, the points draft board a
  "🚀 FPTS/g · #rank" tag (breakout FPTS a game and the season-value rank it would earn; hover: projection, breakout and,
  for third-years, average-year-3 lines with their ranks).
- **Web breakout / MIP reports vs ours (checked 2026-10-03):** the summer's role changes (trades,
  new starters) are already in the expert lines' minutes, so a breakout list adds narrative, not
  information. MIP rewards a points jump; our value is per-game category z, so a scorer who leaps on
  poor efficiency (the usual MIP long shot) barely moves a price. No systematic adjustment; a view on
  one player is an owner `production` factor.
- **Team-changer typing maps history abbreviations** (`NBA_TO_TEAMS_ABV`: BKN/CHA/PHX -> BRK/CHO/PHO).
  Before 2026-10-03 every returning Net, Hornet and Sun was weighted as a team changer; fixing it
  moved 18 players' type and at most $1.
- **Auction $ on the projection are games-weighted** (2026-10-01): surplus over replacement x
  projected games / 82, so a known absence (ACL return in January) is priced. The `_projected` $ use his share of
  the team's games left instead ("Rest of season", below). 4-season backtest of
  the blend ($ of delivered season value, top 140): error 9.37 per game only -> 9.05 weighted (better
  in 3 of 4 seasons, level in the other); players projected under 55 games were $17 overpriced, now $10. Weighting
  only the under-55 group gives 9.15. Ranks and z stay per game. On 2026-27 it moves the 140 drafted
  players $1.6 on average, 9 by $5+ (the long absences down $5-12, the two most durable stars up $5-9).
  Injured is Yahoo's Out status (`players.injury_status` O/INJ/OFS, hourly `pull_yahoo sync`); there is no hand flag. It drives the healthy filter and lineups; the price uses projected games, which already carry those absences. `players.injured_return` (ISO day) and `injured_games_to_miss` are filled automatically from ESPN's feed at every snapshot (rotation.md "Return dates") and show in the tag as `INJ - 2027-01-15 (45 missed)` while he is Out; the stats pull clears both when he plays.
- **Stats basis `_proj`** (`player_stats._add_projections`): every rostered player with a line,
  rookies included; `GP_proj` >= 20 makes the scaling pool, and only pool players get an auction $ (any timeframe:
  `ELIGIBLE{n}`; the rest show $1. A model-only line on 67 career minutes had priced at $18); ratios are not shrunk again. Once
  his games this season are loaded (`api_updated_at` after opening night), `_projected` updates it (below);
  `_proj` is the line as it is.
- **Team wins** (`team_projection_index`, `team_strength`): sources weighted by past accuracy
  (`TEAM_SOURCE_WEIGHT`: Vegas .41, ESPN summer panel .30, Bleacher .29; no track record = 0).
  Vegas has been off by 6.5 wins a team over 13 seasons, the rest slightly worse. Strength =
  (wins + 20 x projected %) / (games + 20) once this season's record exists
  (`teams.record_season`; `pull_standings` stores it from game 1). Used by Wins (per game) and
  every game's log5 chance.
- **Owner adjustments** (Players tab, Projections): `GET/PUT /api/projections/teams` (per-team +/- wins,
  stored as source `owner`), `GET /api/projections/players` (blended line, every source's line,
  this league's projection rank and $), `PUT /api/projections/players/<id>` (`production` factor
  on counting stats and minutes, `games` override; 1.0 and no games deletes the row).
- **Yearly refresh** (before a draft; the season label flips July 1): `pull_api_data.py --rosters
  --season <new>` (summer moves, rookies), `pull_history.py` (adds the season just finished),
  `pull_projections.py`, `pull_fantrax.py projections --league <a new-season Fantrax league>` and
  `techs --seasons <last three>`, then any research CSVs through `import_projections.py`
  (players per source; `teams` for win projections). Recheck `EXPERT_WEIGHT` and
  `TEAM_SOURCE_WEIGHT` once a season's preseason numbers can be scored against what happened.
  The backtest scripts (ESPN vs model vs last season, per-type weights, expert averages, team-win
  accuracy) live outside the repo, in this machine's `.horizon/projections-2026-27/driver`.
- **Fantrax's own player ranking (`Rk`/`Score` in `getPlayerStats`, projection view) vs ours**
  (WSOP 2026-27, checked 2026-10-02, top 400 by our `overall_rank_proj`):
  - **Calibrated to the league's categories in the header only**: columns are TS%, 3PTM, NFT, PTS,
    REB, A-TO, ST, BLK, TF, BLKD, W (the same 11). Displayed NFT and A-TO equal 2*FTM-FTA and AST-TOV
    from the stored Fantrax line (r .998/.999). But **TF, BLKD and W are 0 for every player**, so the
    Score ranks on 8 of 11 categories. It also isn't an equal-weight z-sum of those 8: best fit
    R2 .81 per game, .89 on season totals (games count), PTS weighted ~2x the others and TS% ~0 or
    negative. Don't treat `Score` as a reference for our value.
  - Rank agreement with ours: Spearman .80 (top 100 overlap 64, top 150 109). Our value without W/TB/TF
    against Fantrax: .88 (top 100 overlap 74). So the three categories Fantrax zeroes explain about
    half the gap; the rest is Fantrax's Score formula and its games (it ranks on totals, so players with
    a short projected season sink: Fantrax gp 20-25 vs ours 28-42 for the injured). Rank gap vs
    W+TB+TF z-sum r .44.
  - Direction: Fantrax over-ranks high-usage scorers who are blocked a lot and play for weak teams
    (our TB and W cost them 2-3 z) and under-ranks low-usage defensive bigs and wings on good teams.
  - Name collisions: Fantrax lists two players under one name (two Jalen Johnsons, two Jaylin
    Williamses); join on team too or keep the better rank, or a scrub's row overwrites the starter's.
- **Check a new source before blending it**: median per-game ratio to ESPN per stat and games.
  CBS 2026-27 came out at .84 points / 1.12 games (totals over too many games) and is in
  `NOT_BLENDED`; the others sit within ~7% (ESPN is the most optimistic, as in the backtests).
- **In-season update, spec U (2026-11-04; `inseason.py`; research `.horizon/unified-projection/`: build.py rows, fit.py, spec.py,
  verify_U.py, parity.py, live.py).** `_projected`, THE projection (the one stats choice besides Season / Last 10 / Last 5): the blended
  line moved by his preseason games (prior), then his games this season, minutes and per-minute rates on different clocks
  (a = games ago, 0 = latest; n = games played):
  `MPG = (Km x prior MPG + sum w x min) / (Km + sum w)`, w = 1 + 16 x 2^(-a/5), Km = 64 / (1 + n/80);
  `rate = (Ks x prior MPG x prior rate + sum v x stat) / (Ks x prior MPG + sum v x min)`, v = 2^(-a/20), Ks = K / (1 + n/80),
  K: PTS 10, REB 16, AST 10, STL 48, BLK 24, 3PM 16, TOV 20, FGA 6, FGM 12, FTA 16, FTM 16; per game = MPG x rate. PF / BLKA / DD /
  TD / TECH borrow a neighbour's K (`inseason.FOLLOW`; PF takes REB's, unfitted); BLKA and TECH come as season totals only (NBA), spread
  at his season per-minute rate; DD / TD per game from the line. Game-by-game lines in one query (`player_stats._season_lines`, re-read only when count / latest date / NBA-row count of
  `game_lines` change; a request costs the same as before, ~0.2 s for `load_player_stats`).
  Constants fit 2016-2025 (prior = `project_season` + `preseason.adjust`, checkpoints 5/10/20/30/45/60 team games, error on his
  rest-of-season per-game stat, players projected 15+ MPG, weighted by games left, error = MSE / variance).
  **Walk-forward check (verify_U.py, refit before each test season 2023-25 on earlier seasons only; U - the old per-stat blend, 90% cluster
  bootstrap by player-season):**
  | games (T) | error | Spearman 9-cat | Spearman FPTS |
  |---|---|---|---|
  | 5 | .221 -> .213 [-.010,-.004] | .811 -> .832 [+.014,+.027] | .860 -> .865 [+.002,+.008] |
  | 10 | .205 -> .200 [-.007,-.002] | .823 -> .838 [+.009,+.020] | .874 -> .878 [+.001,+.007] |
  | 20 | .190 -> .185 [-.007,-.003] | .847 -> .855 [+.003,+.013] | .895 -> .898 [+.001,+.006] |
  | 30 | .191 -> .188 [-.005,-.000] | .837 -> .843 [+.001,+.011] | .892 -> .895 [+.000,+.005] |
  | 45 | .211 -> .206 [-.007,-.002] | .829 -> .834 [-.000,+.011] | .888 -> .892 [+.001,+.007] |
  | 60 | .250 -> .233 [-.021,-.013] | .819 -> .839 [+.011,+.027] | .881 -> .897 [+.012,+.023] |
  Per stat (all checkpoints) every stat improves or ties (MIN .280 -> .275, STL .382 -> .367, TOV .233 -> .219; BLK .214 -> .215).
  The refit picked the same structure every season (tau 160 / 40 instead of 80 / 80, K within one grid step); the shipped constants
  score the same. **Which half earns it:** U's rates on the old minutes get most of the ranking gain at 5-10 games; U's minutes
  alone (old per-game stats) only move minutes (MIN error better at 20/45/60, ranks don't use minutes), but full U beats "U rates on
  old minutes" at 20-60 games (60: error .233 vs .242, FPTS .897 vs .889), so both ship. 2026-27 holdout (live.py: projected from
  games before 10-27, scored on 10-27..11-02, n=271): FPTS Spearman .827 -> .838, 9-cat .631 -> .655, error .648 -> .636; production
  `inseason.project` equals the research spec to 2e-14 (parity.py). **The prior fades, slowly:** share of the estimate that is still
  the prior at ~50 games played: MIN 18%, PTS/AST 20%, REB/3PM 29%, BLK 38%, STL 55%. Forcing a fast fade (tau 5) was worse at every
  checkpoint (spec.md). The backtest prior is our model alone; with the expert blend as prior the same K are best (K x1 to x1.5).
  FG%: FGM's K (12) above FGA's (6) leaves players whose shot volume moved off (10 games: risers -1.8 FG% points, fallers +1.8);
  FGM at K 6 fixes those slices but is worse overall (FG% RMSE 3.86 -> 4.15 points; the refit picks 12 in every test season,
  `verify_fgm.py`), so K stays 12.
  Re-fit after a season of live games. A first-game call-up has no prior of his own (no line): he sits outside the pool.
  **Traded mid-season** (2026-12-08): games for a team other than his latest game's weigh x0.25 on the minutes clock and x0.5
  on the rates clock (`inseason.OLD_TEAM_MIN/RATE`; `game_lines.team` per game). Traded players' error .254 -> .230 [-.041,-.012],
  FPTS MAE 4.65 -> 4.50 [-.38,+.05] (n=148, 2023-25); refits before each test season picked .1-.25 / .5. Nobody else moves.
  **A reported trade NBA hasn't processed** (2026-12-11): `pull_api_data.py --trade "<player>" "<team>"` sets `players.team`
  and `team_pending`; every roster pull keeps him there until NBA's roster agrees, then clears it. The role-minutes model and
  the planner read `players.team`, so his games and teammates are the new team's at once (Murphy/Poole to BKN: 34.2 / 23.9 min
  vs H 33.5 / 22.4). Gap: the old team's teammates don't inherit his minutes and the new team's aren't squeezed (the role
  model has no trade channel; MPJ/Mann's BKN minutes simply leave); the minutes/rates clocks reweight only once he plays.
  **A trade channel for the squeeze: tested 2026-12-26, not built** (`.horizon/trade-arrivals-2026-12/`; 2016-25 logs, teams
  whose arrivals brought 15+ more minutes than left, incumbents 15+ MPG; fit 2016-22, scored 2023-25). Their next 5 games
  run 1.85 min under the 10 before (1.25 on even swaps). A correction for minutes in / out cuts next-5 minutes MAE 3.27 by
  3% before his first game after the trade, nothing after it, nothing for the season: the clocks already adapt. A box-score
  position proxy adds little. Down-weighting an incumbent's pre-trade games (x.5 / x.25) makes rest-of-season MAE worse
  (+.10 / +.28 min). Starters (28+) down 7+ over 3 games after such a trade (n=41): 31.9 before, 21.6 over the 3, then 25.7
  next 5 (week clock 26.6) and 26.5 for the season (projection 27.8): most of the dip comes back, the model ~1 min high.
  - **Faster correction for disrupted players only (owner asked 2026-12-26; `arrivals3.py`): worse, don't add it.** Minutes
    down 5+ since a trade, FPTS/g, 2023-25. Teams that added 15+, after 3 games: model 25.5, since the trade 19.9, then 25.1
    over the next 5 (n=50) and 27.8 for the season (n=39). Forgetting pre-trade games x.5 / x.25 (with or without the
    prior) or pulling toward the since-trade average: no next-5 gain that holds across k = 2, 3, 5, 10, and season MAE
    worse or unchanged (x.5 at k=3: +0.38 [+.03,+.73]).
  The old form (per stat `(K x prior + games + R x last 10) / (K + n + R x n10)`, 2026-10-24) is the "live" column above; before it,
  a "Recent form" default (half season, half last 10, no prior) was 25-59% worse than either.
- **Running projection v2 (2026-12-08; research `.horizon/running-projection-v2/`: NOTES.md has the table, out/f*.md the runs).**
  Owner: make it aware of recent play, minutes changes, role (injury replacement), give a quick read of how well a player is
  playing, test everything, keep it simple. Protocol: fit 2016-22, score 2023-25, every checkpoint, ROS and next-7-days targets.
  - **Nothing simpler competes**: ROS FPTS MAE U 4.14 vs season average 5.10, last 10 5.33, last 5 5.91, prior alone 5.36;
    next week U 6.41 vs 6.66 / 6.68 / 7.06 / 7.87.
  - **Rejected: net points as a pickup signal (2026-12-28, `.horizon/net-points/`).** ESPN's own Net Points can't be stored:
    espnanalytics.com's robots.txt / llms.txt refuse any automated or AI retrieval, and ESPN's game summary feed has no such
    field. Tested instead: Dean Oliver's box-score version (points produced, possessions used, individual DRtg; team sums track
    the real margin, r .99; overrates centers). ESPN's play-by-play version is therefore untested.
    - Free = outside the top 170 by FPTS/g, each Monday Nov 20 - Mar 20, 11 seasons. Top 5 by net points per 36: 10% reached
      27+ FPTS/g over 8+ later games (2022-25; 7% in 2013-18 + 2021), top 5 by last-3 / last-5 form: 47% (26%).
    - At equal form and minutes its sign is negative: partial r with the next 28 days' FPTS/g -.11 [-.13,-.09], also for players
      under 20 min, in years 1-3, with the center bias removed, and for next season (-.09). It rewards efficient low-usage
      players; fantasy points come from minutes and usage.
    - Next to THE projection: free agents' rest-of-season FPTS MAE -0.025 of 4.31 (again a negative weight), next week no gain.
  - **Rejected (no gain or too small)**: blowout / OT minutes; league scoring environment; "production earns minutes" (FPTS per
    minute, +/-, team wins); schedule (opponent pace + what each opponent allows: next week -0.4%); rookie prior weights
    (rookie stat error -5% but FPTS / ranks unchanged). **Injury replacement in the season projection**: knowing exactly who
    sits ahead would cut ROS FPTS MAE 3%, but from absence streaks the gain is 0 and even perfect return dates for the
    currently injured give -0.1%: it lives in the nightly role model (rotation.md), not here.
  - **U is calibrated for the season**: its move vs preseason carries 0.96 of itself; a streak beyond it carries ~0 (players
    10 FPTS/g above it over their last 5 delivered +0.8 vs it, like everyone). **For the next week it under-reacts**: that
    gap carried .22-.28 (10 above -> +3.0), and almost all of it is minutes.
- **Week minutes (2026-12-08).** The optimizer's next games use a faster minutes clock (fading with games ahead: rotation.md "Forecast nights"): `inseason.week_minutes`
  (prior Km = 16 / (1 + n/40), game a back 1 + 16 x 2^(-a/2): follows his last 2-3 games), U's per-minute rates unchanged
  (a faster rate clock gained ~0). Stored as `MIN_week`; `role_minutes.factors` serves `(MIN_week + delta) / MIN_projected` on posted nights (forecast nights: shares of both) with
  the role delta measured against the same clock (`'_week'` weighting + centre). **The Tonight tab and Player Rankings'
  Opp / Tonight columns use the same minutes** (`app._rotation_json`: `mif` = MIN_week + the poller's `opp_week`, `opp` =
  mif - MIN_projected, `fpts` = projected FPTS x mif / MIN_projected clipped .5-2, x the star shots' move; live 2026-12-08: mean gap to the optimizer
  0.66 -> 0.06 min). That also beats the role model's own minutes, the old `mif` (2024-26 replay with the sheet, centred:
  4.61 vs 4.78 MAE). The 2026-11-09 surge lift on top was removed (owner, 2026-12-08): on surge nights max(week minutes,
  lift target) moved MAE -0.08..+0.10 by the HOLD kind assumed, all nights -0.01..+0.02 (`f19_tonight_week.md`), and it
  made Tonight differ from the optimizer. Don't re-add it without beating that. No traded-player rule on this clock (untested
  there). Walk-forward refits of the clock picked (16,2,16,40) for 2023 and (32,2,32,40) for 2024-25: the half-life of 2 games is stable. Next 7 days FPTS MAE 6.408 -> 6.309
  [-.130,-.068], Spearman +.006 (T=5: -0.26). With the role delta, replay of 2025-26 with the NBA's pregame sheet: tonight's
  minutes MAE 4.695 -> 4.598 [-.107,-.088], forecast nights k=2/3/4 -.05/-.04/-.04 (CIs clear). Players back from an absence
  or after a short last game: still better (U over-projects them by 2-4 min). **Not for the season**: the same clock on the
  whole projection costs ROS FPTS MAE +0.16, middle clocks lose on both, so THE projection keeps U's.
- **Late debut (2026-12-25, `inseason.return_floor`; `.horizon/return-ramp/fit.py`).** The owner's call, not a measured
  gain: project a returner on his healthy minutes, he is an investment (DiVincenzo held at 20.9 of last season's 30.4).
  Team had played 10+ games before his first, 18+ MPG over 20+ games last season, preseason line below 0.9 x that, and
  his first game beat the line (the first one decides, so it can't flip later): the season line's minutes go to 0.9 x
  last season, rates unchanged. `MIN_week` (his next games) stays unfloored: flooring it tested level.
  - 2016-25, the rows it changes: next 6 games FPTS MAE 5.60 -> 5.51, rest of season 4.86 -> 4.73, bias -1.96 -> -0.36 and
    -3.23 -> -1.62. Both 90% CIs of the gain include 0. 2023-25 better (6.81 -> 6.23), 2016-22 worse (3.44 -> 4.22).
  - No gain after one game (5.99 -> 6.08), and no comparable player: the 8 it changed averaged 18.5-23.2 MPG the season
    before. Re-judge on 2026-27 returners.
  - No floor before he plays: past returners ran 5.9 FPTS/g under their lines.
  - `minutes_weights` consumers (role_minutes' delta) see the unfloored weights: ignored.
- **Weeks 2-3 after a minutes change (2026-12-15, research only; `f20_weeks23.py` / `out/f20_weeks23.md`).** Owner: "Should we
  modify our projections if they're late? We want to get ahead of pickups" (the keep value's next two fantasy weeks use U).
  gap = week-clock FPTS/g - U's (minutes gap x his FPTS/min); target = per-game FPTS over days 8-14 / 15-21 after the
  checkpoint; w fit 2016-22, scored 2023-25, walk-forward refits, 90% player-season bootstrap. U itself runs +0.4..+0.6 low
  in those windows for everyone (players who keep playing), so "net" shares below subtract that.
  - **All players**: slope of (actual - U) on gap .65 [.52,.79] days 8-14, .44 [.28,.59] days 15-21. Blend U + w x gap,
    w .65 / .45 (walk-forward .65-.70 / .45-.50): FPTS MAE 6.695 -> -0.054 [-.077,-.032], 6.859 -> -0.041 [-.057,-.024].
    Clear but under 1%. Much of it is the cold side: a minutes drop (gap <= -2) keeps ~.57 net into days 15-21.
  - **Surges (gap >= +2, ~230 test rows)**: days 8-14 deliver the whole gap (net ~.84), days 15-21 ~nothing (net ~.07, MAE at
    the fitted w -0.001 [-.17,+.17]). The surge carries one more week, not two.
  - **By cause** (fill-in = 15+ more minutes of 20+ MPG teammates out over his last 3 games than before, with a new absentee;
    no absence = no more out than his norm; 26% / 54% of rows). Gap >= +1, days 8-21: no-absence share 1.08 [.70,1.45]
    (net ~.75), blend w .85 MAE -0.199 [-.307,-.086]; fill-in .53 [.20,.92] (net ~.25), best blend -0.003 [-.13,+.12].
    Difference +.54 [+.04,+1.01] (gap >= +2: +.34 [-.37,+.95], ~70 / ~90 rows). Role changes stick; fill-ins mostly don't.
  - **Fill-in whose absentee stays out (hindsight, upper bound)**: absentees out at the checkpoint and through day 21 (46 rows):
    share 1.29 [.34,2.14], full gap (w 1) MAE -0.498 [-.880,-.085]; absentee back at some point (263): .49, blend +0.02. The
    fill-in gap lasts exactly as long as the absence: that is the role model's return-date job (rotation.md), not a blend.
  - Verdict: nothing shipped. Candidate if wanted: keep value's FPTS/g = U + w x gap with w .65 (next week) / .45 (week after),
    or by cause .85 for no-absence gaps and 0 for fill-ins (none of these windows uses ESPN return dates; past seasons have none).
  - **Live case, Bassey (2026-12-15, owner thought the model was low).** Started Nov 18 - Dec 1 (Kerr benched Horford), bench Dec 7,
    started Dec 10/12 only with Green out, bench Dec 14 (15 min); Kerr Dec 10: "better off the bench". Since Nov 18 (n 11) 28.7 FPTS/g
    in 21.9 min vs 18.5 / 13.4 before. Model: MIN_projected 17.3, MIN_week 18.2, ~23 FPTS/g: lags the 11-game role by ~4.6 min
    (~5 FPTS/g) but sits right on the current bench role. Not a bug; it is the documented lag, and his Nov 18 change was a coach's
    call with no new absence (the case where w .85 helps). Raynaud's low `GP_ros` that day (G League games counted as misses) is fixed: "Rest of season".
- **Quick reads (2026-12-08, `f18_indicators.md`; share of the gap the future delivered, FPTS/g, 2023-25).** Player Rankings
  Δ (points leagues) = running projection - preseason projection: 0.96 delivered over the rest of the season (raw season
  average - preseason, the old Δ: 0.53, and 0.37 at 5 games). Hot / cold badge = `/api/fantasy` `trend` {min, week, proj,
  fpts}: week-clock minutes vs THE projection's (x his projected FPTS per minute in points leagues), shown at +-2 FPTS (points)
  or +-2 min (a display threshold, ~7% of players): ~0.99 delivered over the next week (the old badge, last 5 vs season value:
  0.30 next week, 0.14 rest of season). Both correlate .17 with what follows: the new badge is sized right, not sharper. Δ in
  production is `_projected` - `_proj`, so it also carries the preseason games' adjustment (the research compared the same prior).
  Daily Leaders' 🔥/🧊 (`daily_leaders.signals` `streak`, `trend`) is the same read since 2026-12-08 (`player_stats.week_trend`,
  `TREND_SHOW`); it used to be last-10 OVR vs season OVR (+-8), the kind that carried 0.14-0.30. It also feeds the Pickups filter.
- **Rest of season (2026-11-04; `player_stats._availability`, `_rest_of_season`).** `GP_ros` = his share of the team's games left x
  those games; share = `(15 x projected games / 82 + games played) / (15 + team games so far)` x a factor for his current absence
  streak (team games missed in a row: 0 .97, 1 .89, 2-3 .85, 4-7 .82, 8-15 .77, 16+ .94). Fit 2016-22, scored 2023-25
  (`.horizon/unified-projection/verify_avail.py`, per-game line U): Spearman of rest-of-season total FPTS .677 (projected games / 82,
  what `GP_projected` carries) -> .744 (+.068 [+.054,+.083]); his own games alone (no streak) .736, the streak adds +.009 [+.007,+.011];
  better at every checkpoint (60 games: .570 -> .688); games MAE 11.0 -> 9.7. In production the projected games are the expert blend's
  (they run ~10 high; the 15-game shrink takes most of it). Used for the `_projected` auction $ (surplus x share, `_games_share`;
  `_proj` keeps projected games / 82), never for per-game z. **ROS value** (`ros_value` / `ros_rank` / `ros_games` / `ros_min` on `/api/fantasy` and
  `/api/projections/players`, "ROS" column on the desktop player table, sorted by rank): GP_ros x THE projection's per-game line.
  Points leagues: total FPTS. Category leagues: max(summed z - the scaling pool's last player's (`drafted x SCALING_POOL_FACTOR`), 0)
  x GP_ros, ties below that edge by per-game value (a negative surplus x games ranked a player out for weeks above a healthy one:
  review 2026-11-05). No role-model minutes (rotation.md "Rest of season"). The schedule can hold fewer than 82 games a team (NBA Cup
  knockouts dated late): games left = 82 - played then; a game today counts as played once its lines are in.
  His own return date is not in it (the streak factor stands in; ESPN dates are unscored).
  **Back from a long absence (2026-12-22):** after 5+ straight missed team games (G League stint or injury), the misses before his current
  run count 0.3 each (`AVAIL_GAP`, `AVAIL_OLD_MISS`) unless he is 5+ games out again. The logs can't tell the two apart and needn't: both
  ran low by about the same. Scored 2023-25, games MAE: every row the rule moves (n 5,514) 8.47 -> 7.69 (-.784 [-1.072,-.508]); the clearest
  returners (8+ missed, 3+ back, playing 80%; n 604) 11.36 -> 9.30; everyone 8.62 -> 8.40 (-.215 [-.293,-.140]). Bias on the blend games
  production uses +1.33 -> +2.57: moved players go from -2.4 to +2.3, level with everyone else's +2.7, so ranks get fairer. Only the 0.3
  was fit on 2016-22; the "not out now" gate and K 15 were kept by hand (training slightly prefers no gate and K 10; same test score).
  `.horizon/gleague-avail-2026-12/`.
- **Week-1 check (2026-10-25, `.horizon/week1-review/bias.py`, 242 players 2+ games, projected 18+ MPG, 4 days).** League-wide
  scoring ran under the model line: PTS -9%, 3PM -12%, AST -10%, FGA -9%, MIN -5%; TOV +9%, STL +8%, FTA +7%. A level shift
  hits every roster alike (H2H unaffected); the in-season update already closed half of it (PTS -5%); it was too short to
  retune on. Role changes (a teammate's long injury) are what the
  blend can't see. The optimizer and week plan now move each game's minutes for who is out that night (`role_minutes`,
  rotation.md "Role-aware minutes"; the projection itself is unchanged); a lasting view on one player is still the owner's
  `ProjectionAdjustment` (Players tab, Projections; `production` x).
- **Preseason signal (backtest 2026-10-17, `.horizon/preseason-2026/`: `backtest.py`, `holdout.py`).** In the app
  as step one of the `'_projected'` timeframe (`preseason.py` holds the constants below; the in-season update, next entry,
  runs on top; there is no separate preseason stats choice any more). Players projected 32+ MPG keep their minutes (below). Lines: `game_log.store_preseason` -> `preseason_lines` (every
  `pull_api_data.py` full pull, one call; minutes clamped at 0: the NBA log had a -4).
  stats.nba.com `LeagueGameLog` `Pre Season` has every season (one call each; 2019-20's also holds the July 2020
  bubble scrimmages: keep 45 days from the first game). 4,285 player-seasons 2013-14..2025-26 (500+ regular-season
  minutes), baseline = `project_season` fit before each target. Update: `rate = proj + m/(m+k) x (pre/(1+offset) - proj)`,
  m = preseason minutes (attempts for FG%/FT%). Preseason runs hot, so the offset comes off first: TOV +28-32%,
  FTA +24-30%, STL +20%, vet 3PM +14%, the rest +2-9%; FG%/FT% -0.6 to -0.9 points. k (minutes) by NBA year:
  | | PTS | REB | AST | STL | BLK | 3PM | TOV | FGA | FTA | FG% (att) | FT% (att) |
  |---|---|---|---|---|---|---|---|---|---|---|---|
  | years 1-3 | 200 | 120 | 120 | 500 | 190 | 180 | 300 | 130 | 300 | 170 | 70 |
  | year 4+ | 350 | 450 | 300 | 1400 | 800 | 350 | 650 | 250 | 550 | 550 | 160 |
  A young player's 100 preseason minutes move his REB/AST projection ~45% of the way; a veteran's ~18% (STL ~7%).
  Out of sample (fit 2013-20, scored 2021-25) the error removed vs the projection alone: young REB 35%, AST 30%,
  BLK 27%, FGA 23%, PTS 20%, 3PM 20%, TOV 12%, FG% 7%, STL 5%; veterans 2-16% (FGA 16, AST 11, REB 12, PTS 9, STL/BLK/FG% 2-3).
  Minutes: preseason MPG is not the role: starters play 8-11 fewer (projected 32+: -11.2), deep bench +5. Against
  the expected preseason MPG (13.3 + 0.31 x projected MPG) the surprise carries g/(g+5) games' weight and removes
  8% of the minutes error out of sample (young 7%, vets 9%); weakest part, and a star resting looks like a role loss.
  **In fantasy points** (`eval_fpts.py`, default weights, constants fit 2013-20, scored 2021-25, top 150 by the
  baseline, 500+ min players): vs our model FPTS/g RMSE 6.64 -> 6.39, Spearman .788 -> .80; vs ESPN's preseason
  projection (2020-21, 2023-24..2025-26) 6.14 -> 5.63, .816 -> .836, better in every season. Where the update reorders
  two players it is right 58-60% of the time: a tiebreaker inside a tier, not a reshuffle. Rates only (no minutes)
  gains about half. **By draft range** (`eval_cutoff.py`): ranks 60-250 gain most from the minutes part (RMSE -0.5,
  60-65% of reorders right); in the top 60 a rested star's minutes are noise: exempting players projected 32+ MPG
  is best vs ESPN (top 60: -0.50, 64% right; none exempt: -0.33, 54%) and keeps the gain below rank 60. **Top 30:**
  preseason doesn't help (vs ours RMSE +0.18, reorders ~coin flip): don't let it reorder the first ~30 picks.
