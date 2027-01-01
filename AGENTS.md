# Fantasy

NBA fantasy basketball dashboard and lineup optimizer: https://fantasy.yaqzan.dev.
Flask + Peewee/MySQL backend, React (CRA) + Tailwind frontend, one process on port 5001.

**Public repo (github.com/yaqzan/fantasy), plug and play.** Owner state is gitignored or in MySQL:
`.env` (Fantrax login, Yahoo app keys, DB), the `leagues` table (rules, schedule, league mates' names),
`*.cookie` (Fantrax session), `yahoo_token.json`, `ops/cloudflared-config.yml`. Tracked files carry no credential,
league id or person's name. Pre-2026-09-23 history (it holds a real password) is in private
`yaqzan/fantasy-archive`.

## Commands

- `C:\Development\server.ps1 start|status|logs -Service fantasy` - api + tunnel (`fantasy-api`, `fantasy-tunnel`)
- `ops\windows\build-frontend.ps1` - deploy a frontend change (builds into `build-next`, swaps on success; Flask serves `frontend/build`, live on reload; ships the whole working tree, other sessions' edits too: `BUILD_PATH=<temp dir>` npm build to check without deploying)
- `py -3.11 -m pytest -q` - the tests (also workbench `run_gates`; never make `npm run build` a gate, it deploys)
- `python init_db.py` - create/upgrade the database + tables (safe to re-run, additive only)
- `python pull_api_data.py [--season 2025-26 --force]` - schedule, standings, rosters, stats, techs (in season it runs itself after each night; ESPN folds each final game in first: ops.md)
- `python pull_technical_fouls.py` - play-by-play tech scan alone (~3s per new game)
- `python pull_api_data.py --rosters --season 2026-27` - teams from next season's rosters, stats untouched
- `python pull_api_data.py --trade "<player>" "<NBA team>"` - a reported trade before NBA's rosters show it (kept until they do)
- `python pull_api_data.py --return "<player>" YYYY-MM-DD|clear` - a reported return date later than ESPN's (kept until ESPN's date reaches it or he plays)
- `python pull_history.py` then `python pull_projections.py` - history, then our model + ESPN projections
- `python import_projections.py players|teams <csv> [--source X]` - load another projection source
- `python pull_fantrax.py projections|techs --league <fantrax id>` - Fantrax projections / past techs (saved login)
- `python pull_fantrax.py teams --league <fantrax id> [--apply]` - link teams to their Fantrax ids (names then follow in `rosters`)
- `python pull_fantrax.py schedule --league <fantrax id> [--apply]` - weeks + my opponents from Fantrax
- `python pull_fantrax.py rosters [--league <fantrax id>] [--apply]` - transactions, rosters, team + manager names from Fantrax (hourly task "Fantasy Fantrax Rosters": ops.md)
- `python pull_fantrax.py trades --league <fantrax id> [--apply]` - executed trades into gitignored `.cache/fantrax_trades.json` (category Trade Finder fit)
- `python pull_fantrax.py draft --league <fantrax id> [--apply] [--watch 60]` - live auction picks + prices onto the draft board (Fantrax wins for sold players; unsold hand entries stay)
- `python pull_yahoo.py sync --league <yahoo league number> [--apply]` - Yahoo teams, rosters, positions, can't-cut (app keys via `auth`, else the Firefox login)
- `python pull_yahoo.py schedule --league <yahoo league number> [--apply]` - our weeks + opponents from Yahoo's scoreboards
- `python pull_yahoo.py draft --league <n> [--apply] [--watch 20]` / `adp --league <n>` - draft order + live picks onto the board / Yahoo rank + ADP
- `python pull_yahoo.py who "<player>" --league <n>` / `moves --league <n> [--since YYYY-MM-DD]` - is he free, on waivers or whose / who moved whom
- `python submit_pickup.py "<add>" ["<drop>"] [--league <id>] [--apply]` - make the pickup on Yahoo / Fantrax; without `--apply` it prints the request. Never `--apply` without the owner's word: it can't be undone
- `python lineup_optimizer.py [league] [timeframe] [moves]` - this week's matchup (and best pickups) in the terminal
- `python pickup_scan.py [league]` - free agents by last-3 / last-5 form, who is out ahead of them and until when, beside my weakest spots; `--player "<name>" [--without "<teammate>"]` looks up named players (points leagues)
- `python claim_planner.py [league] [timeframe]` - the week plan (ILP: adds, drops, IL moves; Yahoo daily points leagues)
- `python title_odds.py <league> --now` - title chance of each swap in this week's plan (the page's `title` tag); `--swap "<add>" "<drop>"` prices a swap the plan did not pick
- `python lineup_alert.py [--league <id>] [--apply]` - pre-tip push when a benched/IL player with a game could start, and the pick + backup just before a one-pickup league's weekly reset (task "Fantasy Lineup Alert", every 15 min: ops.md)
- `python role_alert.py [--league <id>] [--apply]` - push when an absence turns a free agent into a starter, or a regular is newly Out and the model says it will (task "Fantasy Role Alert", hourly: role-alert.md)
- Restarts on this machine: the shared "Sites Watchdog" task (`C:\Development\Spore\ops\sites_watchdog.ps1`), see ops.md

## Invariants

- **One origin.** API routes live under `/api` (blueprint prefix); every other path is the React
  app (`serve_frontend`). `static_folder=None` so `/static/*` reaches the build. Don't add a
  second host for the frontend (it used to be a Cloudflare Pages project; retired 2026-09-24).
- **Bind 127.0.0.1**, never `0.0.0.0`, and never `FLASK_DEBUG=1` on a reachable host (the
  Werkzeug debugger runs arbitrary code).
- **Public and read-only** (owner 2026-12-19, after an unknown visitor saved League settings through the open site and flipped Courtside to Fantrax): no login by design; `backend/app.py` `_public_site_is_read_only` refuses every write that arrives through the tunnel (`Cf-*`/`X-Forwarded-For`) except `PUBLIC_WRITES`. Edit leagues, teams, drafts, projections at `http://127.0.0.1:5001` (a local write also needs that `Host`, or `localhost`, and no foreign `Origin`); the League settings buttons show only there (`App.js` `editLeague`). Writes are logged (`write ok|REFUSED ... from <ip> body=`). Never add a public write route without putting it in that set on purpose. One exception: `/api/submit-pickup` (sends a real add / drop) opens only to the owner's tailnet, not here either (`_tailnet_submit`), off unless `.env` has `FANTASY_TAILNET_HOST` (ops.md "Tailscale").
- **Own tunnel** `fantasy` (locally managed, `ops/cloudflared-config.yml`). Never route Fantasy
  through the dashboard-managed `trading-api` tunnel again.
- Credentials only from `.env`; never a default league id or password in code.
- **Terse UI, expert user** (owner 2026-12-08, after stripping over-explaining out of every feature): a page shows actions and
  the numbers that decide them. No intro paragraphs, no footnotes on the method, no sentence restating what a control does,
  tooltips a few words. Method and caveats go in `.claude/docs`, never on the page.
- **Pickup advice comes from the model** (owner 2026-12-11): an add, drop or FAAB bid I recommend is the planner's
  (`/api/plan`, `claim_planner.py`, `/api/pickups`) with its price (`waiver_bids.py`), not a hand ranking. Context (role,
  injury, a trade) goes into the data the model reads (`--trade`, statuses), then re-run it.
- **Multi-league.** Rules, teams, rosters, undroppable flags and schedules belong to a league;
  every league-scoped query filters by it. Every rule a league can differ on is a row in `league_rules.py`
  (leagues.md "Rulebook"); gate features with `league.missing(...)`. Requests pick it with the `X-League` header. Never
  reintroduce league constants in `fantasy_config.py` (it holds NBA-wide settings only).

Terms this app uses its own way (keep value, stakes, canon, week clock...) -> `.claude/docs/glossary.md`.
Detail: leagues, categories, daily vs weekly lineups -> `.claude/docs/leagues.md`.
Matchup page / Lineup Optimizer (file map, traps, payload, page cache; read before touching `lineup_optimizer.py`, `matchup_view.py`, `week_actuals.py` or `LineupOptimizer.js`) -> `.claude/docs/lineup-optimizer.md`.
Projections (players, rookies, team wins, sources, backtests; the in-season Running Projection, week minutes, quick reads) -> `.claude/docs/projections.md`.
Draft strategy: what the room pays for, price-tier returns, category pairs, anchor builds -> `.claude/docs/draft-strategy.md`.
Silly season (Feb-April): where late breakouts come from, timing, how far to trust a hot stretch -> `.claude/docs/silly-season.md`.
Role alert (free agent with a bigger role, or coming back from a long absence): trigger, the bar and how often it fires -> `.claude/docs/role-alert.md`.
Frontend colour schemes (CSS variables behind the Tailwind classes), logo -> `.claude/docs/frontend.md`.
Trade Finder + offer board (Trades tab: no-scrub x-for-(x-1) offers ranked by title odds, Yahoo points; by expected weekly wins, category leagues) -> `.claude/docs/trade-finder.md`.
Injury return dates: `players.injured_return` (ISO day) + `injured_games_to_miss`, copied from ESPN's feed (`injury_reports`, snapshot every ~3 h by the rotation poller; `apply_to_players`). Status is Yahoo's `injury_status`. Details -> rotation.md "Return dates".
Rotation / injury-minutes model + the live Opp column (lineups JSON, backtest, `nba_rotation.py`, traps) -> `.claude/docs/rotation.md`.
Hosting, tunnel, watchdog, cutover history -> `.claude/docs/ops.md`.
Kanban -> vault `Engineering Wiki/Projects/Fantasy/`.
