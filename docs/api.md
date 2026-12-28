# HTTP API

Everything is under `/api` at `http://127.0.0.1:5001`, except `GET /health`, which answers `{"status": "ok"}`. Any other
path serves the web app. Requests and answers are JSON. Errors are `{"error": "..."}` with a 4xx or 5xx status.

- **Which league.** Send its id in an `X-League` header, or as `?league=<id>`. Without either you get the active league.
- **Who can write.** Only requests made on the computer the app runs on, to `127.0.0.1` or `localhost`. Anything that
  comes through a proxy or tunnel gets a 403, except `roster-sync`, `calculate-zscores` and `calculate-auction-values`,
  which store nothing a visitor could abuse.
- **Size.** A request body over 64 KB is refused with a 413.

## Leagues

| request | what it does |
|---|---|
| `GET /api/leagues` | every league, the active one, the category list, the default settings and every rule with its limits |
| `POST /api/leagues` | create one: `name`, `settings`, optional `copy_teams_from` (a league id; copies names only) |
| `PUT /api/leagues/<id>` | change `name` or `settings`. Send the whole settings object: a missing key goes back to its default |
| `DELETE /api/leagues/<id>` | delete a league and its teams. Refused while any team has players |
| `POST /api/leagues/<id>/activate` | make it the one used when a request or a script names no league |
| `GET /api/leagues/generate-weeks` | matchup weeks from the stored NBA schedule, with the opponents left blank |

## Players

| request | what it does |
|---|---|
| `GET /api/fantasy` | all players with stats, scores and prices for this league, and the league's config |
| `GET /api/player-card?id=<NBA id>` | one player's game log and averages (`?name=` works too) |
| `POST /api/calculate-zscores` | scores with some categories left out |
| `POST /api/calculate-auction-values` | auction prices with another star premium, or with categories left out |

## Teams and rosters

| request | what it does |
|---|---|
| `GET /api/fantasy-teams` | the league's teams |
| `POST /api/fantasy-teams` | add a team: `name`, `abbreviation` |
| `PUT /api/fantasy-teams/<id>` | rename a team |
| `DELETE /api/fantasy-teams/<id>` | remove a team and its roster |
| `POST /api/fantasy-teams/<id>/eliminate`, `/restore` | elimination leagues: knock a team out and release its players, or undo that |
| `GET /api/team-rosters` | every roster, with the slot each starter fills |
| `POST /api/draft-player` | put a player on a team: `player_name`, `fantasy_team_id`, optional `price`. Moves him if another team has him |
| `POST /api/undraft-player` | take a player off his team: `player_name` |
| `PUT /api/undroppable` | mark a player the app must never suggest dropping |
| `POST /api/roster-sync` | refresh your own roster from Yahoo or Fantrax |

## Advice

| request | what it does |
|---|---|
| `GET /api/analyze` | your week against the opponent. `add` and `drop` try a change; `moves=true` adds the best pickups |
| `GET /api/pickups` | free agents by how many more categories they would win you, with the best drop |
| `GET /api/plan` | every add, drop and injured-list move for the rest of the week. Yahoo points leagues with daily lineups |
| `GET /api/start-day` | who to start on a crowded day (`?day=YYYY-MM-DD`) |
| `GET /api/start-day/status` | whether this week has a crowded day |
| `GET /api/stage-plan` | elimination leagues: the pickups for each week left in the stage |
| `GET /api/team-standings` | teams ranked by category totals (`?view=per_game` or `week`), each with its real `record` and its `standing` on it; points leagues: each team's season FPTS `for` / `against` (`season`) and this week's matchup score so far (`week_points`) |
| `GET /api/trade-board` | the best trade offers. A missing or old board is rebuilt in the background, which takes a few minutes |
| `POST /api/trade-board/refresh`, `/search`, `/status` | rebuild the board, look for offers that bring one `player`, or mark an offer sent, declined or open |

## Projections and live scores

| request | what it does |
|---|---|
| `GET /api/projections/players` | each player's projection, by source and blended |
| `PUT /api/projections/players/<id>` | your adjustment: `production` (1.1 is 10% more) and `games` |
| `GET /api/projections/teams` | each NBA team's projected wins, by source |
| `PUT /api/projections/teams` | your adjustment to a team's wins |
| `GET /api/daily-leaders` | a day's box scores, scored by the league (`?date=YYYY-MM-DD`, `refresh=1` to refetch) |

The app also uses `GET /api/draft-day` and `POST /api/cache/after-pull` for itself.
