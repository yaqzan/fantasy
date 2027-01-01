# Role alert (`role_alert.py`)

Owner (2026-12-23): year-round push when an injury opens minutes for a free agent who now projects to score a decent
amount; the bar is set by how often it fires. Points leagues with daily lineups (category leagues not covered). Also
pushes a scorer coming back from a long absence ("Return push" below).

- **Trigger** (after one game): free and not out; minutes 8+ above his earlier games for the team (overtime scaled to
  48); a 22+ MPG teammate missed that game, had played one of the 3 before, and has left the team, or is listed Out
  (ESPN) / tagged O, INJ, OFS (Yahoo) with p_out > .5 for the next game. A missed game with no listing is rest (62 of
  67 such players played the next one), so a rest night, blowout or ordinary big night never fires. The injury report
  itself: "Early push" below.
- **Estimate**: projected FPTS per minute x (earlier minutes + `KEEP` 0.45 x the jump). A one-game jump keeps about
  43% over the next 5 games (11,719 such nights, 2019-20..2025-26 without 2020-21, 41-45% every season). Don't use
  `role_minutes.HOLD` here: those rates are for 3-game averages and put the estimate ~10 FPTS too high.
- **Bar**: estimate >= `BAR` 0.95 x the projection of the player ranked teams x starting slots (Courtside: 126th,
  ~31 FPTS/g). Raise BAR for fewer pushes.
- **No spam** (role and early push share it): one push a day, 3 names, the same player not again for 14 days, 8am-11pm only.
- **Wording** (owner 2026-12-23): `<name> stepping up` / `~31 pts, 39 min without <teammate> (out until Jan 4, 2 games)`.
  ESPN's date (or the reported one) and the team's games missed before it; `may be back <next game>` when it falls on
  or before the next game, else `left team`, `out for season`, or nothing without a date. This season 10 of 14 replayed
  pushes were all `may be back`; dropping those would give 8 pushes, 1.1 a week (not done: they are still sent).

## Frequency

| `BAR` | Past seasons: pushes a week | Held 85% of the starter line (next 5) | Next 5 FPTS/g | This season, live code (Nov 3 - Dec 23) |
|---|---|---|---|---|
| 0.85 | | | | 3.3 |
| 0.90 | 2.9 | 53% | 26.0 | 2.9 |
| **0.95** | **1.7** (1.4-2.6 by season) | **61%** | **27.8** | **1.9** |
| 1.00 | 1.0 | 62% | 28.6 | |

- Past seasons (2021-22..2025-26, `.horizon/role-alert/replay.py`, which also measures `KEEP`): season-to-date rate,
  top 190 as rostered, no injury reports, so no "still out" filter.
- This season (`replay_live.py`): the real code, each day's real Courtside rosters and ESPN report, Yahoo tags blanked
  (no history). It uses today's projections, which know who broke out, so only its frequency is quoted.

## Early push (`early`, owner 2027-01-01)

Rivals can claim him before the first game without the regular, so the injury report itself also pushes.

- **Trigger:** a 22+ MPG regular (`Season.H`) who played his team's last game is listed Out, ESPN's date past the next game (Out with no date does not count: the ones found this season were probable, questionable or already back, and all played next);
  `role_minutes.scenario` with him out gives a free agent `GAIN` 2+ minutes over the same night with him in, and his expected
  minutes x FPTS per minute reach `BAR`. Wording: `<name> could step up` / `~31 pts, ~31 min without <teammate> (...)`.
- **Same cap and 14-day cooldown as the role push**, which goes first: the after-game push for the same player is then skipped
  (also when a different teammate's absence causes it).
- **This season as known before each tip-off** (`.horizon/role-alert/replay_early.py`, Nov 3 - Dec 31; draft rosters to Nov 23):
  5 pushes (6 names), 0.6 a week; with the role push 2.1 a week (1.7 without). First game +5.4 min, 4 of 6 up 4+, 2 of 6 up 8+;
  3 of 6 held 85% of the starter line over the next 5. Role push on the same as-of data: 32%. Three names got a role push
  later, 1, 4 and 9 days after (the last for another absence). Live it is later than the replay: ESPN is read every 3 h and the task runs hourly, so a
  late scratch can arrive after the tip (2 of the 6 names came from notes written within 25 minutes of the replay's 7 pm cut).
- **Past seasons** (2023-24..2025-26, `early_past.py`, absences taken as known, so an upper bound): at 0.95 56-59% held, the role push 53-67%.
- **Don't lower the bar for it:** in the wider as-of table (`early_split.py`) 54% held at 0.95, 34-41% at 0.85-0.90. The gain alone does not
  pick the man (this season its correlation with the change that came: 0.08); the bar does. `GAIN` was set for rarity: 1.0 gives 0.9 a week.

## Return push (`returns`, owner 2026-12-25)

DiVincenzo (32.6 FPTS/g in 2025-26) sat 31 games, was moved to questionable on Dec 24 and scored 29 on Dec 25 while
free: the role rule needs 3+ earlier games, and nothing else watched the wire.

- **Trigger:** free; missed `MISSED_MIN` 5+ team games; healthy FPTS/g >= the role bar (this season's 10+ games before
  the absence, else last season's 20+, else the preseason line: the running projection is cut to injury-year minutes and
  would not clear it); ESPN game-time (not doubtful) for a game by tomorrow, or he has just played. A note with no
  probable / questionable word mostly means he still sits (13 of 48 played), so the push then quotes ESPN's date only.
- Sent before the role push, own cooldown, no one-a-day cap. Yahoo out tags don't exclude him.
- **Frequency** (`.horizon/role-alert/replay_return.py`: the live code on each day's snapshot and real rosters, Nov 3 -
  Dec 25): 4 pushes, all 'due', about one a fortnight. Layoff table below: `.horizon/role-alert/ramp.py`.
- **Minutes after a long layoff** (2019-20..2025-26 without 2020-21, players at 22+ MPG, season debut after 20+ team
  games missed, n=32): game 1 60% of old minutes (median), games 2-5 66%, 6-15 77%, 16-30 79%. Opening at 20-28 min
  (n=9): 79%, 81%, 93%, 88%. The projection's part: projections.md "Late debut".

## Why one game

Rivals claim fast (silly-season.md). Waiting for a second game gives a similar hit rate and reaches you a game later.
