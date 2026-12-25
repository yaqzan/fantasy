# Data

Where the numbers come from, the scripts that fetch them, and the tables they go into. Run the scripts from the repo
folder with `.\.venv\Scripts\python.exe <script>`. All of them can be run again safely.

## NBA stats

`pull_api_data.py` gets the schedule, standings, rosters and every player's stats from stats.nba.com. The running app
starts it by itself once the last regular-season game of the night is over, so you need it by hand only for the first
load, or when the app was off.

| command | what it does |
|---|---|
| `pull_api_data.py` | the full pull. Players already updated today are skipped |
| `pull_api_data.py --skip-techs` | the same without scanning for technical fouls |
| `pull_api_data.py --season 2025-26 --force` | another season's stats, also in the summer |
| `pull_api_data.py --rosters --season 2026-27` | only which team each player is on |
| `pull_api_data.py --trade "<player>" "<NBA team>"` | a reported trade the NBA's rosters don't show yet, kept until they do |
| `pull_api_data.py --return "<player>" 2027-01-15` | a return date later than ESPN's. `clear` instead of a date removes it |

From 21 April to 14 October the full pull updates the schedule and rosters and leaves the stats alone, unless you add
`--force`.

**Technical fouls** aren't in any bulk download, so `pull_technical_fouls.py` reads the play-by-play of each game once,
at about 3 seconds a game. A whole season takes about an hour. The nightly pull scans whatever is missing, so the first
one after `--skip-techs` takes longer. `--limit 100` does it in pieces.

## Projections

`pull_history.py` stores past seasons' totals back to 2010-11, one request a season. `pull_projections.py` then builds my
model's projections from them and fetches ESPN's. The app blends the two. The Players page needs at least one source.

You can add other sources from a CSV file. Each load replaces that source's rows for the season:

| command | columns |
|---|---|
| `import_projections.py players <csv> --source <name>` | `player`, `team`, `basis` (`per_game` or `total`), `gp`, `min`, `pts`, `reb`, `ast`, `stl`, `blk`, `fg3m`, `tov`, `fgm`, `fga`, `ftm`, `fta` |
| `import_projections.py teams <csv>` | `season`, `source`, `team`, `projected_wins`, optional `url` |

It prints the names it couldn't match. Teams go by their full name, such as `Los Angeles Clippers`.

## Live scores, injuries and lineups

The running app fetches these by itself: box scores from ESPN every five minutes while games are on, injuries and depth
charts from ESPN a few times a day, and tonight's lineups from the NBA. When ESPN calls a game final, its numbers count
at once, and the official NBA log replaces them that night.

## Fantrax and Yahoo

Setup is in [INSTALL.md](../INSTALL.md#7-optional-sync-a-fantrax-or-yahoo-league). Commands that take `--apply` print
what they would change and write nothing without it. Nothing is ever written to Fantrax or Yahoo.

| Fantrax | Yahoo | what it does |
|---|---|---|
| `pull_fantrax.py teams --league <id>` | part of `sync` | link the teams here to theirs, and follow name changes |
| `pull_fantrax.py rosters --league <id>` | `pull_yahoo.py sync --league <n>` | rosters, waiver rules, budgets and results |
| `pull_fantrax.py schedule --league <id>` | `pull_yahoo.py schedule --league <n>` | matchup weeks and your opponents |
| `pull_fantrax.py draft --league <id> --watch 60` | `pull_yahoo.py draft --league <n> --watch 20` | live picks onto the draft board, until you stop it |
| `pull_fantrax.py projections --league <id>` | | Fantrax's projections as another source |
| `pull_fantrax.py trades --league <id>` | | past trades, which tell the Trades tab what your league accepts |
| | `pull_yahoo.py adp --league <n>` | Yahoo's rank and average draft position |

## Tables

`init_db.py` creates and upgrades them. It only ever adds.

| table | what's in it |
|---|---|
| `teams`, `players`, `games` | NBA teams, players with their season totals, and the schedule |
| `game_lines`, `preseason_lines` | one row per player per game |
| `technical_fouls`, `pbp_scanned_games` | technicals per game, and which games have been read |
| `player_seasons` | past seasons' totals |
| `player_projections`, `team_projections`, `projection_adjustments` | projections by source, and your adjustments |
| `injury_reports`, `reported_returns`, `depth_charts`, `nba_lineups`, `rotation_picks` | injuries, return dates, depth charts, lineups and expected minutes |
| `leagues` | each league's rules, as JSON |
| `fantasy_teams`, `fantasy_team_players`, `league_player_flags` | a league's teams, rosters, and per-player flags such as undroppable |
| `waiver_bids`, `matchup_results`, `trade_offers` | winning bids, weekly results, and the offers you've marked |
| `daily_player_stats` | no longer used |

`python league_rules.py [league id]` prints every rule a league has in force, and what each feature still needs.
