# Installing Fantasy

Written so that a coding agent can follow it from top to bottom, and a person can too. Each step ends with a check.
Don't go on until it passes.

**If you are an agent, first:**

- Work in the folder you cloned. Logins belong in `.env`, which is gitignored. League rules, teams and rosters go into
  the database through the app. Don't put the user's details in tracked files.
- `AGENTS.md` is for changing the code. Its commands and paths describe the author's own computer, so don't run them
  here.
- **Ask user** marks a step that needs their login, their choice or their hands. Do the rest without asking.
- Never ask for a password in chat, and never print `.env`. The user types passwords into `.env` themselves.
- Never set `FANTASY_HOST` or `FLASK_DEBUG`. The app has no login, so it must only listen on this computer.

Commands are for PowerShell, from the repo folder. Steps 1 to 7 give a working app. The rest are optional.

## 1. Check what's there

| need | check | if it's missing |
|---|---|---|
| Windows 10 or 11 | | The app is plain Python and Node, but I have only run it on Windows |
| Python 3.11 or newer | `python --version` | https://www.python.org/downloads/ |
| Node 20 or newer | `node --version` | https://nodejs.org |
| Git | `git --version` | https://git-scm.com/download/win |
| MySQL server, running | `Test-NetConnection 127.0.0.1 -Port 3306 -InformationLevel Quiet` prints `True` | https://dev.mysql.com/downloads/mysql/. **Ask user** to install it: it asks them to choose a password |

I run it on MySQL 5.7. On MySQL 8, **ask user** to run `SET PERSIST information_schema_stats_expiry = 0;` as root. The
app looks at when a table last changed to know that a page is out of date, and MySQL 8 otherwise remembers that for a
day.

## 2. Install

```powershell
git clone https://github.com/yaqzan/fantasy
cd fantasy
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r backend\requirements.txt cryptography browser_cookie3
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
Copy-Item .env.example .env
```

This takes a few minutes. npm reports vulnerabilities in the tools that build the page. Leave them: its suggested fix
changes versions the build depends on.

**Check:** `.\.venv\Scripts\python.exe -m pip check` says `No broken requirements found.`, and
`Test-Path frontend\build\index.html` says `True`.

## 3. Create the database

**Ask user** to open `.env` and put their MySQL password on the `FANTASY_DB_PASSWORD=` line, without the `#` in front. A
password with a `#` or a space in it needs single quotes around it. If they don't use the `root` user, they set
`FANTASY_DB_USER` too. An empty password needs no change.

If they already have a database called `fantasy` for something else, set `FANTASY_DB_NAME` to another name first.

```powershell
.\.venv\Scripts\python.exe init_db.py
```

**Check:** the last line starts with ``database `fantasy` ready:`` and lists the tables. `Access denied` means the login
in `.env` is wrong.

## 4. Prepare the tables

A new database needs two things that `init_db.py` leaves out: numbering for games and teams, and the list of the 30 NBA
teams. Paste this whole block. It is safe to run twice.

```powershell
@'
from fantasy_config import TEAMNAMES
from fantasy_database import DB, Team
DB.execute_sql('SET FOREIGN_KEY_CHECKS=0')
for table in ('games', 'fantasy_teams'):
    DB.execute_sql(f'ALTER TABLE {table} MODIFY id INT NOT NULL AUTO_INCREMENT')
DB.execute_sql('SET FOREIGN_KEY_CHECKS=1')
for abv, name in TEAMNAMES.items():
    Team.get_or_create(name=name, defaults={'abv': abv})
print(Team.select().count(), 'NBA teams')
'@ | .\.venv\Scripts\python.exe -
```

**Check:** it prints `30 NBA teams`.

## 5. Load the NBA data

```powershell
.\.venv\Scripts\python.exe pull_api_data.py --skip-techs
.\.venv\Scripts\python.exe pull_history.py
.\.venv\Scripts\python.exe pull_projections.py
```

Run them in this order, and let each one finish. stats.nba.com is slow and limits how fast you can ask, so the first two
wait between requests and try again by themselves. `site not told to rebuild its pages` is normal while the app is off.

Between 21 April and 14 October the first command leaves the stats empty. Add last season's by running it again with
`--season 2025-26 --force` (use the season that just ended).

**Check:** the first command ends with `players updated successfully!`, the last one prints a `model:` line and an `espn:`
line with a few hundred players each, and this prints two numbers in the hundreds or more:

```powershell
.\.venv\Scripts\python.exe -c "from fantasy_database import Player, PlayerProjection as P; print(Player.select().count(), P.select().count())"
```

If the NBA site keeps timing out, wait an hour and run the same command again. Some VPNs and cloud servers are blocked.

## 6. Start it

```powershell
.\.venv\Scripts\python.exe backend\app.py
```

This keeps running: it is the server. Leave it open, or start it in the background. Port 5001 taken? Put
`FANTASY_PORT=5055` (or any free port) in `.env` and use that port below.

**Check:** `Invoke-RestMethod http://127.0.0.1:5001/health` answers `ok`, and http://127.0.0.1:5001 shows the app with "No
league yet".

## 7. Add your league

**Ask user** for the league's rules: name, number of teams, points or categories (and which), roster and active spots,
daily or weekly lineups, auction or snake draft, pickups per week, and a short abbreviation for each team. They can also
fill it in themselves with **Create your first league** in the app.

Change this to match, and run it in a second window:

```powershell
$api = 'http://127.0.0.1:5001/api'
$settings = @{
  season = '2026-27'; num_teams = 12; my_team = 'ME'
  categories = @('PTS', 'REB', 'AST', 'STL', 'BLK', 'FG3M', 'TOV', 'FG%', 'FT%')
  roster = @{ size = 13; active = 10; daily_lineups = $true }
  draft = @{ type = 'auction'; budget = 200 }
  waivers = @{ claims_per_week = 3 }
}
# One line per matchup week: its first day, and the opponent's abbreviation (blank until you know it)
$settings.schedule = @((Invoke-RestMethod "$api/leagues/generate-weeks").weeks)
$body = @{ name = 'My league'; settings = $settings } | ConvertTo-Json -Depth 6
$league = Invoke-RestMethod "$api/leagues" -Method Post -ContentType application/json -Body $body

$teams = [ordered]@{ ME = 'My team'; OPP = 'Another team' }     # every team in the league
foreach ($abv in $teams.Keys) {
  $body = @{ name = $teams[$abv]; abbreviation = $abv } | ConvertTo-Json
  Invoke-RestMethod "$api/fantasy-teams" -Method Post -ContentType application/json -Body $body -Headers @{ 'X-League' = $league.id }
}
```

For a points league, leave out `categories` and add `scoring = @{ type = 'points'; points = @{ PTS = 1; REB = 1.2; AST = 1.5 } }`
with every stat it scores. `Invoke-RestMethod "$api/leagues"` lists every category (`category_catalog`), point stat
(`point_stats`) and rule (`rules`). The app only offers **Create your first league** when there is none, so a second
league is made this way too.

**Check:** `(Invoke-RestMethod "$api/fantasy-teams").teams.Count` is the number of teams, and
`(Invoke-RestMethod "$api/fantasy").players.Count` is in the hundreds.

Then the rosters. If the league is on Fantrax or Yahoo, step 8 fills them. Otherwise, **ask user** for each team's
players and add them one at a time, with the price if there was an auction:

```powershell
$body = @{ player_name = 'Nikola Jokic'; fantasy_team_id = 1; price = 70 } | ConvertTo-Json
Invoke-RestMethod "$api/draft-player" -Method Post -ContentType application/json -Body $body
```

Names have no accents. Team ids are in `(Invoke-RestMethod "$api/fantasy-teams").teams`. The opponents of each week go in
**Settings**, in the app's header.

**Check:** with players on their team, the Matchup tab shows a chance of winning for each category, and so does
`.\.venv\Scripts\python.exe lineup_optimizer.py`.

## 8. Optional: sync a Fantrax or Yahoo league

**Ask user** first. This reads their league login from Firefox and saves it in the repo folder, in a gitignored file
that is as good as their password. The scripts only read from Fantrax and Yahoo.

Before either one:

1. In the app's **Settings**, choose the platform and enter the league's id from its web address.
2. Give every team in the app exactly the name it has there. That is how the first sync matches them.

**Fantrax.** **Ask user** to sign in to https://www.fantrax.com in Firefox. The `FANTRAX_` lines in `.env` can stay
empty. Then:

```powershell
.\.venv\Scripts\python.exe -c "import pull_fantrax; pull_fantrax.refresh_cookie()"
.\.venv\Scripts\python.exe pull_fantrax.py teams --league <id> --apply
.\.venv\Scripts\python.exe pull_fantrax.py schedule --league <id> --apply
.\.venv\Scripts\python.exe pull_fantrax.py rosters --league <id>
```

**Yahoo.** **Ask user** to sign in to Yahoo in Firefox, with "stay signed in" on. Then:

```powershell
.\.venv\Scripts\python.exe pull_yahoo.py sync --league <number>
```

Read what the last command would change. If it looks right, run it again with `--apply`. For Yahoo, then run
`pull_yahoo.py schedule --league <number> --apply`.

Yahoo also gives out app keys, which last longer than a Firefox login. If the user wants that, they create an app at
https://developer.yahoo.com/apps/ and put `YAHOO_CLIENT_ID=` and `YAHOO_CLIENT_SECRET=` in `.env` themselves. The steps
are at the top of [`pull_yahoo.py`](pull_yahoo.py).

**Check:** running the roster command again without `--apply` lists no roster changes.

## 9. Optional: keep it running

**Ask user** first: these add scheduled tasks to Windows. The first starts the app when it is down and checks every
five minutes. The other two refresh the rosters every hour, and only make sense after step 8.

```powershell
$python = (Resolve-Path .venv\Scripts\python.exe).Path
powershell -ExecutionPolicy Bypass -File ops\windows\install-tasks.ps1 -Python $python
powershell -ExecutionPolicy Bypass -File ops\windows\install-fantrax-task.ps1 -Python $python
powershell -ExecutionPolicy Bypass -File ops\windows\install-yahoo-task.ps1 -Python $python -League <number>
```

If you changed the port, add `-Port <n>` to the first one.

`install-lineup-alert-task.ps1` and `install-role-alert-task.ps1` send phone alerts through
[Pharos](https://github.com/yaqzan/pharos), a separate project of mine. Skip them unless it is set up.

**Check:** `Get-ScheduledTask -TaskName 'Fantasy*'` lists the ones you added. Stop the app, wait five minutes, and
`Invoke-RestMethod http://127.0.0.1:5001/health` answers `ok` again.

## 10. Optional: put it online

**Ask user** first. Anyone with the address can see everything in the app, including team names, rosters and, on Yahoo,
the managers' names. They can't change anything, though opening the page can make the app refresh the user's own roster
from Yahoo or Fantrax. It needs a domain on Cloudflare and `cloudflared`.

1. Check the lock before the app is reachable. This pretends to be a visitor, and must print `403`:

   ```powershell
   curl.exe -s -o NUL -w "%{http_code}" -X POST -H "Cf-Ray: test" http://127.0.0.1:5001/api/leagues
   ```
2. `cloudflared tunnel login`, then `cloudflared tunnel create fantasy`.
3. Copy `ops\cloudflared-config.example.yml` to `ops\cloudflared-config.yml` and fill in the tunnel id, the path to its
   credentials file, and your address, such as `fantasy.example.com`.
4. `cloudflared tunnel --config ops\cloudflared-config.yml route dns <tunnel-id> fantasy.example.com`
5. `cloudflared tunnel --config ops\cloudflared-config.yml run fantasy`. This keeps running. The task from step 9 starts it
   too, once the config file exists.

**Check:** `https://fantasy.example.com` opens on a phone, and has no **Settings** button.

## Updating

Stop the app, then:

```powershell
git pull
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r backend\requirements.txt
.\.venv\Scripts\python.exe init_db.py
npm.cmd --prefix frontend ci
powershell -ExecutionPolicy Bypass -File ops\windows\build-frontend.ps1
```

Start it again. The last command builds beside the running site and swaps the new one in, and a failed build changes
nothing.

**Check:** the build ends with `updated`, and `/health` answers `ok`.

## Removing it

1. The tasks, if you added them: `Get-ScheduledTask -TaskName 'Fantasy*' | Unregister-ScheduledTask`. Look at the list
   first.
2. The tunnel, if you made one: `cloudflared tunnel delete fantasy`, and its DNS record in Cloudflare.
3. **Ask user** before deleting the database. It holds their leagues, teams and rosters, and there is no other copy.
   In MySQL, drop the one named in `FANTASY_DB_NAME` in `.env`. Only if that line isn't set is it `fantasy`. Have the
   user confirm the name first.
4. Delete the folder. The saved logins go with it.
