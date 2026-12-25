# Fantasy

Fantasy is a dashboard for your NBA fantasy basketball leagues. It knows each league's scoring and roster rules, and
uses them to tell you who to start, who to pick up and what a player is worth. Mine is at
[fantasy.yaqzan.dev](https://fantasy.yaqzan.dev), which is read-only for visitors.

- **Decide who to start.** When more of your players have a game than you have active spots, the Tonight tab says who
  should sit.
- **Plan the week.** The Matchup tab gives your chance of winning each category against this week's opponent, and the
  free agents who would add the most, with the best player to drop for each.
- **Rank players by your league's rules.** Points or categories, with auction prices for your budget and team count.
  Projections blend ESPN's with my own model, and move as games are played.
- **Watch the night live.** Every box score of the day, refetched from ESPN every five minutes while games are on and
  scored the way your league scores.
- **Look for trades.** In leagues with daily lineups, the Trades tab ranks offers by how much they help you.
- **Run several leagues side by side**, each with its own rules, teams and rosters. Fantrax and Yahoo leagues can be
  kept in sync.

It runs on your own computer and needs Python, Node and MySQL. The NBA and ESPN data is free and needs no account.

## Install

**Have an agent do it.** Give this to Claude Code, or any coding agent that can run commands on your PC:

```text
Install Fantasy from https://github.com/yaqzan/fantasy on this computer. Clone it, then follow
INSTALL.md from the top. Run the check at the end of each step, and stop to ask me where it says to.
```

**Or do it yourself.** You need Python 3.11 or newer, Node 20 or newer, and a running MySQL server. On Windows:

```powershell
git clone https://github.com/yaqzan/fantasy
cd fantasy
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r backend\requirements.txt cryptography browser_cookie3
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
Copy-Item .env.example .env                          # then put your MySQL password in it
.\.venv\Scripts\python.exe init_db.py
```

Then carry on from [step 4 of INSTALL.md](INSTALL.md#4-prepare-the-tables), which prepares the tables, loads the NBA
data, starts the app and creates your first league.

## Using it

Open http://127.0.0.1:5001. The menu in the header switches between leagues.

| tab | what it's for |
|---|---|
| Tonight | who to start on a crowded day, tonight's expected minutes and pickups, live box scores |
| Matchup | this week against your opponent, the best pickups, and what a pickup and drop would change |
| Players | rankings and projections, over the season, the last 3, 5 or 10 games, or the rest of the year |
| Standings | every team ranked by the strength of its roster (this is not your league's official table) |
| Trades | trade offers worth making |

**Draft mode** appears from 30 days before opening day. It turns the Players tab into a draft board with prices, where
you mark who bought each player.

While the app runs, it updates the season's stats by itself once a night's games are over. You can also ask for this
week's matchup in the terminal:

```powershell
.\.venv\Scripts\python.exe lineup_optimizer.py
```

[docs/data.md](docs/data.md) lists the other scripts: reported trades, return dates, your own projections, and the
Fantrax and Yahoo syncs.

## Your data

| where | what's in it |
|---|---|
| the MySQL database `fantasy` | NBA stats, and your leagues, teams, rosters and adjustments |
| `.env` | your MySQL login, and Yahoo app keys if you use them |
| `fantraxloggedin.cookie`, `yahoo_web.cookie`, `yahoo_token.json` | your Fantrax and Yahoo logins, if you use the syncs |
| `ops/cloudflared-config.yml` | your tunnel, if you have one |

None of it is in git. The three login files are as good as your password, so keep them to yourself.

The app has no login. It listens on 127.0.0.1 only, and you change things from the computer it runs on. If you put it
online through a tunnel, visitors can look at everything, including team names and rosters. They can't change anything,
though opening the page can make the app refresh your own roster from Yahoo or Fantrax.

## Settings

A league's rules are in the app, under **Settings** in the header: categories or point values, roster spots, daily or
weekly lineups, draft, waivers, playoffs, eliminations and the matchup schedule. The button only shows on the computer
the app runs on.

Everything else is optional, in `.env`:

| key | default | what it does |
|---|---|---|
| `FANTASY_DB_NAME`, `FANTASY_DB_USER`, `FANTASY_DB_PASSWORD`, `FANTASY_DB_HOST` | `fantasy`, `root`, none, this computer | the MySQL connection, always on port 3306 |
| `FANTASY_PORT` | `5001` | the app's port |
| `YAHOO_CLIENT_ID`, `YAHOO_CLIENT_SECRET` | none | your own Yahoo app, for the Yahoo sync |
| `FANTASY_CORS_ORIGINS` | none | other web addresses allowed to call the API, for frontend development |

## Troubleshooting

- **`Can't connect to MySQL server`**: MySQL isn't running, or `FANTASY_DB_HOST` is wrong.
- **`Access denied for user`**: the MySQL login in `.env` is wrong.
- **`'cryptography' package is required`**: MySQL 8 needs it. `.\.venv\Scripts\python.exe -m pip install cryptography`.
- **`Duplicate entry '0' for key 'PRIMARY'`**: step 4 of [INSTALL.md](INSTALL.md#4-prepare-the-tables) was skipped.
- **`'VALUE_projected'` on the page**: there are players but no projections. Run `pull_history.py`, then
  `pull_projections.py`.
- **`frontend not built`**: run `npm.cmd --prefix frontend run build`.
- **NBA downloads hang or time out**: stats.nba.com limits how fast you can ask and sometimes stops answering. The
  scripts wait and try again. If it goes on, update the client with
  `.\.venv\Scripts\python.exe -m pip install -U nba_api`.
- **"This site is read-only for visitors"**: open the app at http://127.0.0.1:5001 on the computer it runs on.

## Layout

```text
backend/app.py          the server: the API under /api, and the built frontend
frontend/               the React app
*.py                    the stats, projections, optimizer and trade code, and the scripts that fetch data
ops/                    a Cloudflare tunnel example, and Windows scheduled tasks
docs/api.md             the HTTP API
docs/data.md            the data scripts and the database tables
```

I build this with coding agents. [AGENTS.md](AGENTS.md) is where they start, and the docs in `.claude/docs/` are the
project's memory.

## License

MIT
