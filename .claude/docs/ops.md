# Ops

- **Port** 5001, `127.0.0.1` only. server.ps1 runs `fantasy-api` through a generated
  `.server\runtime\fantasy_api_server.py` (binds 127.0.0.1) and `fantasy-tunnel` via
  `cloudflared tunnel --config ops\cloudflared-config.yml run fantasy`. Alias `fantasy` = both.
- **Tunnel** `fantasy` (created 2026-09-24), config `ops/cloudflared-config.yml` (gitignored; UUID
  there). Hostnames: `fantasy.yaqzan.dev` (the app) and `fantasy-api.yaqzan.dev` (legacy alias,
  same app; root-level API paths from before 2026-09-24 no longer exist, only `/api/*`).
  Route DNS with `--config <that file>` and the tunnel UUID (the name argument is ignored when
  `~/.cloudflared/config.yml` names a tunnel).
- **Public request limits** (`backend/app.py`; the read-only guard itself: AGENTS.md "Public and read-only"): bodies over 64 KB
  get 413 (`MAX_CONTENT_LENGTH`), and a refused write's log reads only the 2000 bytes it prints. `/api/plan` and `/api/analyze`
  answer 400 to an unknown `timeframe` or `add`/`drop` name, since those go into cache keys. A `PUBLIC_WRITES` call needs no `Origin`
  or the site's own. `_security_headers` goes on every response (HSTS through the tunnel only; the CSP has no script/style/img/connect
  rules: never browser-tested). No CORS origin unless `FANTASY_CORS_ORIGINS` lists one; the deployed build has no source map.
- **Tailscale** (submit a pickup from the phone; lineup-optimizer.md "Add links"): `tailscale serve --bg --https=8444 http://127.0.0.1:5001`
  and `.env` `FANTASY_TAILNET_HOST=<machine>.<tailnet>.ts.net:8444`, then restart `fantasy`. Unset = off. That page is the whole app, but
  `_tailnet_submit` opens one write more than the public site has: exact Host and Origin, and no `Cf-*` header, which is what tells serve from
  Cloudflare (both add `X-Forwarded-For`; a visitor can forge `Tailscale-*`). Port 8444 because Funnel can't publish it (443, 8443 and 10000 only).
  No HSTS there: it would cover every port of the machine's name.
- **Watchdog**: on this machine the shared "Sites Watchdog" task (`C:\Development\Spore\ops\sites_watchdog.ps1`, every 5 min),
  stale-roster push included. The repo's own `ops/windows/watchdog.ps1` (via the bundled `hidden_run.vbs`) is for anyone
  running this app alone: don't register it here. With `-Controller` it calls `server.ps1 start -Service fantasy-api|fantasy-tunnel`;
  without, it starts `python backend\app.py` / cloudflared itself. Logs in `ops/windows/logs/`.
- **Fantrax rosters task** "Fantasy Fantrax Rosters", hourly, current user (`ops/windows/install-fantrax-task.ps1`):
  `pull_fantrax.py rosters --apply` for every Fantrax league with a `platform_league_id`, log
  `ops/windows/logs/fantrax.log`. Needs Firefox logged in to fantrax.com (the login is re-read from it).
- **Yahoo rosters task** "Fantasy Yahoo Rosters", hourly, current user (`ops/windows/install-yahoo-task.ps1 -League <n>`):
  `pull_yahoo.py sync --league <n> --apply`, log `ops/windows/logs/yahoo.log`. Yahoo has no transaction feed here, so each run
  makes rosters, positions, can't-cut flags, injured-list slots (`fantasy_team_players.il`), the weekly pickups used (`fantasy_teams.adds_used` / `adds_week`, Yahoo's `roster_adds`), the waiver rules, FAAB balances, waiver priority and winning bids Yahoo's (the Fantrax task does the same for its waiver data). Needs the Yahoo app keys or Firefox signed in to Yahoo.
- **Lineup alert task** "Fantasy Lineup Alert", every 15 min, current user (`ops/windows/install-lineup-alert-task.ps1`):
  `lineup_alert.py --apply --log ops/windows/logs/lineup_alert.log` for every Yahoo daily-lineup league. Pharos push (source
  fantasy, channel digest) when a player whose game tips within 90 min sits on the bench while a max matching on Yahoo's
  eligibility starts more of today's players (starters claim slots first, so only added starts are named), or sits in IL/IL+
  without an O/INJ tag. Once per finding per day (`.cache/lineup_alert.json`). Returns before any Yahoo call when nothing tips
  within the lead. The same run sends the weekly-reset push for one-pickup leagues (`rush`: within 30 min of the reset, once
  per reset, names from the running API; lineup-optimizer.md "The weekly race"). Why (owner 2026-11-22): Courtside weeks 1-5 lost ~214 FPTS benched and ~157 FPTS scored from IL. Not on the watchdog.
- **Role alert task** "Fantasy Role Alert", hourly, current user (`ops/windows/install-role-alert-task.ps1`):
  `role_alert.py --apply --log ops/windows/logs/role_alert.log`; rule and bar in role-alert.md. Not on the watchdog.
- **Roster-sync watchdog.** Both roster tasks catch up missed runs, run on battery and die after 10 min (installers set it). A
  good `--apply --log X` run touches `X.ok`; the watchdog (every 5 min) pushes once via Pharos when a stamp is over 3 h old
  (a lapsed Firefox login, usually) and re-arms when it recovers (`X.ok.alerted` flag).
  Live drafts: run `pull_yahoo.py draft --watch 20` by hand (or a one-off task) and kill it after; one ran 3 days past its draft until 2026-10-20.
- **Data pulls, and the page rebuild each one ends with** (lineup-optimizer.md "Page cache"; `pulls.py` keeps overlaps to one rebuild):
  | Pull | When | Runs in |
  |---|---|---|
  | Yahoo and Fantrax rosters | hourly, both at :07 (~10-40 s) | own process |
  | Nightly NBA stats | once the night is final, retried every 30 min | own process |
  | ESPN injuries / depth charts / tonight's lineups | every 3 h / 20 h / 10 min, and at server start | API, rotation poller (rebuilds only if one changed) |
  | Tip-offs, final box scores, corrections | as games start and end; +30 min, +3 h, 9 am ET | API, Daily Leaders poller |
  | My roster | when a page opens, on coming back to the app, on the pull-down (all: 15 s throttle per league) | API |
  | Whole league, on the pull-down (`live_roster.sync_league`) | the hourly task's own command, at most every 10 min per platform, never beside a running one: visitors can start it too, and a Yahoo one is ~27 calls | own process |
  | `pull_api_data.py`, `pull_projections.py`, `import_projections.py` by hand | - | own process |

  Lineup alert (every 15 min) and role alert (:17) only read. A new NBA day and a server start rebuild too.
- **No other cron jobs for data.** The API process runs a poller thread (`daily_leaders.start_poller`,
  started in `backend/app.py`; sleeps until the next thing is due, see leagues.md "Daily Leaders"):
  ESPN every 5 min while games are on; **ESPN fold**: when ESPN calls a regular-season game final, its
  lines go into `game_lines` and those players' season / last-3 / last-5 / last-10 totals (Player `*_3` columns; the stats dropdown's Last 3 Games; `blka_nba_3` is seeded from L5 x 3/5 until the next NBA pull) are recomputed at
  once (`game_log.py`; same `apply_game_stats` as the NBA pull. 2026-04-10 sandbox: 321 folded
  players equal the official totals, times blocked excepted, which is approximate between pulls; 2026-12-23, 5 games replayed: 108 of 108 folded, 105
  equal to the NBA pull, 3 off by one rebound, block or shot).
  A fold never builds on a gap: it skips a night if `game_lines` lacks an earlier game night, and a
  player whose stored GP doesn't match his stored games. And the **nightly stats refresh** (`nightly_stats.py`): once a
  night's regular-season games are all final it runs `pull_api_data.py --after-games <date>
  --games <n>` in its own process, which exits 75 until stats.nba.com's game log has all n games
  (it lags the buzzer), then does the full pull: the official log replaces every ESPN row (stat
  corrections included) and drops ESPN rows the NBA doesn't count. Retried every 30 min, given up 12 h after the
  last game could have ended, after at least one try (then run it by hand), with a Pharos incident `nightly-stats` (owner
  2027-01-01), cleared by the next night that works. No push for play-in, playoff or NBA Cup final nights (given up every
  time). A full pull with no player game log exits 1, not 0; a restarted server skips a night already pulled (newest `api_updated_at` after
  last tip + 3 h). Log: `stats_refresh.log` (gitignored). Preseason nights never run. Edge: a
  night ESPN counts but the NBA's regular-season log doesn't (the NBA Cup final) retries 12 h.
- **History:** until 2026-09-24 the frontend was a Cloudflare Pages project (`fantasy`, built from
  the repo now called `fantasy-archive`) and the API rode the dashboard-managed `trading-api`
  tunnel as `fantasy-api.yaqzan.dev`. That tunnel may still list a stale `fantasy-api` ingress
  rule in the dashboard; harmless, DNS points at the `fantasy` tunnel.
- Backend `.py` changes need a `fantasy` restart (workbench `service` tool, name=fantasy, confirm=fantasy). Never `server.ps1` from Git Bash: it starts the API on whatever `python` is first on PATH, there one without Flask (5 min down, 2027-01-01). `claim_planner` is imported lazily, so a stale api process runs the new planner against an old `Week` and fails with `'Week' object has no attribute ...` (2026-11-07).
