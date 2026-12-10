"""Lineup Optimizer page cache (owner 2026-12-08: "cache it on nightly and use it until the games start that night, then it's
calculated real time"). /api/analyze (the matchup and the what-if previews), /api/pickups and /api/plan (the week plan and
next-week cards, owner 2026-12-10) serve a stored response when:

- no NBA night is live: live = from a day's first tip-off until that night's season-stats refresh is done (nightly_stats),
  for yesterday and today; then every request computes as before. Nothing computed while live is stored.
- nothing the answer depends on changed since it was computed (`fingerprint`): the NBA date, every table's last write in
  MySQL (rosters, IL, flags, waivers, injuries, Yahoo statuses, lines, depth charts, stats, projections, league rules) bar
  the offer board's own table, my roster version (live_roster) and tonight's NBA lineup sheet (in memory, role_minutes).
  A change costs one live computation (~2-5 s), which is stored again.

`maybe_warm()` runs on every poller pass and warms once per NBA date as soon as no night is live (after the nightly refresh,
again after midnight, after a restart): the current week's matchup, pickups, the two previews the page asks first and both
plan cards, for
every league with a team set as mine, through the API itself (same code path). A body built while a platform was backed off
(canon: played part and claims guessed) is not stored.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from datetime import datetime, timedelta

MAX_ENTRIES = 300                 # what-if previews pile up; oldest dropped
# Written all day and read by neither page: the offer board's table; tonight's NBA lineups (every 10 min while a slate is on;
# the model reads tonight through the in-memory sheet below, past days as history) and the rotation prediction log.
SKIP_TABLES = ('trade_offers', 'nba_lineups', 'rotation_picks')
_store = {}                       # key -> (fingerprint, epoch, (body, status))
_lock = threading.Lock()
_warmed_for = None                # the NBA date the last warm() ran for


def live():
    """True from the NBA day's first tip-off (yesterday's or today's) until that night's stats refresh is done. Unknown
    (ESPN unreachable) counts as live: computing is always safe."""
    try:
        import daily_leaders
        import nightly_stats
        today = daily_leaders.nba_today()
        runs = nightly_stats.status()
        now = datetime.now().astimezone()
        for day in (today - timedelta(days=1), today):
            board = [g for g in daily_leaders.slate(day)['scoreboard'] if not g.get('preseason')]
            # on, final, or past its tip time (a postponed game reads 'post' all day without being played: not on its own)
            started = any(g['state'] == 'in' or str(g.get('detail') or '').startswith('Final')
                          or (g.get('start') and datetime.fromisoformat(g['start'].replace('Z', '+00:00')) <= now)
                          for g in board)
            if started and not runs.get(day.isoformat(), {}).get('done'):
                return True
        return False
    except Exception as e:
        print(f'page cache: live check failed ({e}); computing')
        return True


def fingerprint(league):
    """Everything outside the request that the matchup, pickups and week plan read, hashed (see the module note)."""
    import daily_leaders
    import live_roster
    import role_minutes
    from fantasy_database import DB
    today = daily_leaders.nba_today()
    tables = DB.execute_sql('SELECT TABLE_NAME, UPDATE_TIME FROM information_schema.tables WHERE table_schema = DATABASE()').fetchall()
    parts = {'today': today.isoformat(), 'roster': live_roster.version(league.id),
             'tables': sorted((t, str(u)) for t, u in tables if t not in SKIP_TABLES),
             'sheet': sorted((str(k), v) for k, v in role_minutes.tonight_sheet(today).items()),
             # ESPN box-score corrections after a final (+30 min, +3 h, next morning) land in memory, not MySQL
             'rechecks': sorted((d.isoformat(), r.get('done')) for d, r in daily_leaders._rechecks.items())}
    return hashlib.sha1(json.dumps(parts, default=str).encode('utf-8')).hexdigest()


def serve(league, key, build, cacheable=None):
    """build() -> (jsonable body, HTTP status). A stored answer when it still holds, else build() (stored unless live,
    an error, the inputs changed while it ran, or cacheable(body) is False: a degraded body lives only until the next call)."""
    if live():
        return build()
    fp = fingerprint(league)
    full = (league.id,) + tuple(key)
    with _lock:
        hit = _store.get(full)
    if hit and hit[0] == fp:
        return hit[2]
    body, status = build()
    import canon
    degraded = canon.backed_off(league.platform, league.settings.get('platform_league_id'))   # played part / claims guessed
    if status == 200 and not degraded and (cacheable is None or cacheable(body)) and fingerprint(league) == fp and not live():
        with _lock:
            _store[full] = (fp, time.time(), (body, status))
            if len(_store) > MAX_ENTRIES:
                for k in sorted(_store, key=lambda k: _store[k][1])[:len(_store) - MAX_ENTRIES]:
                    _store.pop(k, None)
    return body, status


def _get(path, league_id, params=()):
    import urllib.parse
    import urllib.request
    port = os.getenv('FANTASY_PORT', '5001')
    url = f'http://127.0.0.1:{port}/api{path}' + ('?' + urllib.parse.urlencode(list(params)) if params else '')
    req = urllib.request.Request(url, headers={'X-League': league_id})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.load(r)


def maybe_warm():
    """Each poller pass (daily_leaders.poll_once): warm once per NBA date, as soon as no night is live. So the first pass after
    the nightly refresh, and again after midnight (the date is in the fingerprint, so entries from before it are dead), and
    after a server restart. Never raises."""
    global _warmed_for
    try:
        import daily_leaders
        today = daily_leaders.nba_today()
        if _warmed_for != today and not live():
            _warmed_for = today
            warm()
    except Exception as e:
        print(f'page cache: maybe_warm: {e}')


def warm():
    """Fill the cache for every league with a team set as mine (current week, its default stats). Runs in a thread
    (the poller must not wait); never raises."""
    def run():
        import urllib.request
        from leagues import list_leagues
        port = os.getenv('FANTASY_PORT', '5001')
        for _ in range(60):   # at server start the poller runs before Flask listens
            try:
                urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=5).close()
                break
            except Exception:
                time.sleep(2)
        for lg in list_leagues():
            if not lg.my_team:
                continue
            t0 = time.time()
            try:
                _get('/analyze', lg.id)
                picks = _get('/pickups', lg.id).get('candidates') or []
                for c in picks[:2]:   # the page previews the best two first
                    params = [('add', c['name'])] + ([('drop', c['drop'])] if c.get('drop') else []) + \
                             ([('day', c['day'])] if c.get('day') else [])
                    _get('/analyze', lg.id, params)
                plan = _get('/plan', lg.id)   # the week plan card, then the next-week card that continues from it
                if plan.get('supported'):
                    from fantasy_team_helper import get_next_week_dates
                    from datetime import date
                    nxt, _ = get_next_week_dates(lg, date.fromisoformat(plan['week_start']))
                    if nxt:
                        _get('/plan', lg.id, [('week_start', nxt.isoformat()), ('after', 'previous')])
                print(f'page cache: warmed {lg.id} in {time.time() - t0:.0f} s')
            except Exception as e:   # one league failing must not stop the rest
                print(f'page cache: warm {lg.id}: {e}')
    threading.Thread(target=run, name='page-cache-warm', daemon=True).start()
