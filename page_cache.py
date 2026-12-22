"""Lineup Optimizer page cache (owner 2026-12-08: "cache it on nightly and use it until the games start that night, then it's
calculated real time"). /api/analyze (the matchup and the what-if previews), /api/pickups and /api/plan (the week plan and
next-week cards, owner 2026-12-10) serve a stored response when:

- no NBA night is live: live = from a day's first tip-off until that night's season-stats refresh is done (nightly_stats),
  for yesterday and today; then every request computes as before. Nothing computed while live is stored.
- nothing the answer depends on changed since it was computed (`fingerprint`): the NBA date, every table's last write in
  MySQL (rosters, IL, flags, waivers, injuries, Yahoo statuses, lines, depth charts, stats, projections) bar
  the offer board's own table, this league's rules, my roster version (live_roster) and tonight's NBA lineup sheet (in memory, role_minutes).
  A change costs one live computation (~2-5 s), which is stored again.

`maybe_warm()` runs on every poller pass and warms once per NBA date as soon as no night is live (after the nightly refresh,
again after midnight, after a restart): the current week's matchup, pickups, the two previews the page asks first and both
plan cards, for
every league with a team set as mine, through the API itself (same code path). A body built while a platform was backed off
(canon: played part and claims guessed) is not stored.

`players()` is the app's opening request (/api/fantasy's player list, 1-2 s to build), cached at all hours, games on or not: it
has no live part of its own, so an exact key (`players_key`) is enough. `keep_players_warm()` rebuilds it in the background.

`serve` prints one line per request (the miss log); `py -3.11 page_cache.py misses [log ...]` counts them.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median_low

MAX_ENTRIES = 300                 # what-if previews pile up; oldest dropped
# Written all day and read by neither page: the offer board's table; tonight's NBA lineups (every 10 min while a slate is on;
# the model reads tonight through the in-memory sheet below, past days as history) and the rotation prediction log.
# `leagues`: every league switch writes it (is_active), so the league's own rules go into the key instead of its write time.
SKIP_TABLES = ('trade_offers', 'nba_lineups', 'rotation_picks', 'leagues')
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


def _table_times():
    """({table: last write}, settled) of this database bar SKIP_TABLES. MySQL stamps writes to the second, so a write later in
    the same second would not show: settled = nothing was written in the last 2 s."""
    from fantasy_database import DB
    rows = DB.execute_sql('SELECT TABLE_NAME, UPDATE_TIME, NOW() FROM information_schema.tables WHERE table_schema = DATABASE()').fetchall()
    times = {t: u for t, u, _ in rows if t not in SKIP_TABLES}
    return times, all(u is None or (now - u).total_seconds() >= 2 for t, u, now in rows if t in times)


def fingerprint(league):
    """(hash, settled): everything outside the request that the matchup, pickups and week plan read (see the module note).
    Not settled: a write this same second would leave the hash unchanged, so nothing built now may be stored under it."""
    import daily_leaders
    import live_roster
    import role_minutes
    today = daily_leaders.nba_today()
    tables, settled = _table_times()
    parts = {'today': today.isoformat(), 'roster': live_roster.version(league.id),
             'tables': sorted((t, str(u)) for t, u in tables.items()), 'rules': (league.name, league.settings),
             'sheet': sorted((str(k), v) for k, v in role_minutes.tonight_sheet(today).items()),
             # ESPN box-score corrections after a final (+30 min, +3 h, next morning) land in memory, not MySQL
             'rechecks': sorted((d.isoformat(), r.get('done')) for d, r in daily_leaders._rechecks.items())}
    return hashlib.sha1(json.dumps(parts, default=str).encode('utf-8')).hexdigest(), settled


def serve(league, key, build, cacheable=None):
    """build() -> (jsonable body, HTTP status). A stored answer when it still holds, else build() (stored unless live,
    an error, the inputs changed while it ran or in the 2 s before, or cacheable(body) is False: a degraded body lives only
    until the next call)."""
    if live():
        t0 = time.time()
        answer = build()
        _log(league, key, 'live', time.time() - t0)
        return answer
    fp, settled = fingerprint(league)
    full = (league.id,) + tuple(key)
    with _lock:
        hit = _store.get(full)
    if hit and hit[0] == fp:
        _log(league, key, 'hit')
        return hit[2]
    t0 = time.time()
    body, status = build()
    _log(league, key, 'stale' if hit else 'miss', time.time() - t0)
    import canon
    degraded = canon.backed_off(league.platform, league.settings.get('platform_league_id'))   # played part / claims guessed
    if settled and status == 200 and not degraded and (cacheable is None or cacheable(body)) and \
            fingerprint(league)[0] == fp and not live():
        with _lock:
            _store[full] = (fp, time.time(), (body, status))
            if len(_store) > MAX_ENTRIES:
                for k in sorted(_store, key=lambda k: _store[k][1])[:len(_store) - MAX_ENTRIES]:
                    _store.pop(k, None)
    return body, status


def _log(league, key, result, seconds=None):
    """One miss-log line in the service's stdout. result: hit, miss (nothing stored), stale (stored, inputs changed) or live
    (never cached). kind: the key's page, analyze split into matchup and preview (a what-if or moves=true); warm() asking
    gets a `warm-` prefix, so its builds don't count as a visitor's."""
    from flask import has_request_context, request
    kind = key[0]
    if kind == 'analyze':
        kind = 'preview' if any(key[4:7]) else 'matchup'
    if has_request_context() and request.headers.get('X-Warm'):
        kind = 'warm-' + kind
    took = '' if seconds is None else f' {seconds:.1f}s'
    print(f'page cache req: {datetime.now():%Y-%m-%dT%H:%M:%S} {kind} {league.id} {result}{took}', flush=True)


def misses(paths=()):
    """Print the miss log per page and league: requests by result, the cold share (miss + stale of the cached requests)
    and the median and longest cold build. No paths: every fantasy-api stdout log server.ps1 kept."""
    paths = paths or sorted((Path(__file__).resolve().parent.parent / '.server' / 'logs').glob('fantasy-api-*.out.log'))
    line = re.compile(r'page cache req: (\S+) (\S+) (\S+) (hit|miss|stale|live)(?: ([\d.]+)s)?\s*$')
    rows, first, last = {}, None, None
    for path in paths:
        with open(path, encoding='utf-8', errors='replace') as f:
            for text in f:
                m = line.search(text)
                if not m:
                    continue
                at, kind, league, result, seconds = m.groups()
                first, last = min(first or at, at), max(last or at, at)
                row = rows.setdefault((kind, league), {'hit': 0, 'miss': 0, 'stale': 0, 'live': 0, 'secs': []})
                row[result] += 1
                if result in ('miss', 'stale'):
                    row['secs'].append(float(seconds))
    if not rows:
        print(f'no miss-log lines in {len(paths)} file(s)')
        return
    print(f'{first} to {last}')
    print(f"{'page':<16}{'league':<16}{'hit':>6}{'miss':>6}{'stale':>6}{'live':>6}{'cold':>6}{'median':>8}{'max':>8}")
    for (kind, league), r in sorted(rows.items()):
        secs = sorted(r['secs'])
        cached = r['hit'] + len(secs)
        cold = f'{len(secs) / cached:.0%}' if cached else '-'
        median, worst = (f'{median_low(secs):.1f}s', f'{secs[-1]:.1f}s') if secs else ('-', '-')
        print(f"{kind:<16}{league:<16}{r['hit']:>6}{r['miss']:>6}{r['stale']:>6}{r['live']:>6}{cold:>6}{median:>8}{worst:>8}")


PLAYERS_MAX_AGE = 15 * 60          # rebuilt at least this often: bounds what players_key can't see (role_minutes' season walk, the
                                  # stored schedule: in-process caches that re-read MySQL every 10-15 min)
WARM_EVERY = 10                   # seconds between the background checks that rebuild it when something changed
_players = {}                     # league id -> (key, epoch, (list as JSON bytes, number of players, hash of the bytes))
_players_locks = {}


def players_key(league):
    """(key, settled): everything /api/fantasy's player list is built from: the dates, every table's last write, this league's
    rules, the rotation poller's state (nba_rotation, in memory) and the minutes surges (recomputed every 5 min)."""
    import nba_rotation
    import role_minutes
    from datetime import date
    from daily_leaders import nba_today
    today = nba_today()
    tables, settled = _table_times()
    try:
        surges = role_minutes.surges(today)
    except Exception:
        surges = {}
    parts = {'today': (today.isoformat(), date.today().isoformat()), 'tables': sorted((t, str(u)) for t, u in tables.items()),
             'rules': league.settings, 'rotation': (nba_rotation.get_state()['as_of'], bool(nba_rotation.current(today))),
             'surges': sorted((pid, json.dumps(s, sort_keys=True, default=str)) for pid, s in surges.items())}
    return hashlib.sha1(json.dumps(parts, default=str).encode('utf-8')).hexdigest(), settled


def players(league, build):
    """(player list as JSON bytes, number of players, hash of the bytes): the stored list while its key holds, else build() -> (bytes, n). One
    build per league at a time: a request that arrives during a background rebuild waits for it."""
    with _lock:
        lock = _players_locks.setdefault(league.id, threading.Lock())
    with lock:
        key, settled = players_key(league)
        hit = _players.get(league.id)
        if hit and hit[0] == key and time.time() - hit[1] < PLAYERS_MAX_AGE:
            return hit[2]
        body, n = build()
        answer = (body, n, hashlib.sha1(body).hexdigest())
        if settled:
            _players[league.id] = (key, time.time(), answer)
        return answer


def keep_players_warm(build):
    """Daemon thread: build(league) for every league whenever its key changed (a roster sync, a final, a new lineup sheet), so
    opening the app waits for a build (1-3 s) only in the seconds right after a change."""
    def run():
        from fantasy_database import DB
        from leagues import list_leagues
        while True:
            try:
                for lg in list_leagues():
                    players(lg, lambda: build(lg))
            except Exception as e:
                print(f'page cache: players: {e}')
            finally:
                if not DB.is_closed():
                    DB.close()   # reconnects next pass: a MySQL restart must not kill the thread
            time.sleep(WARM_EVERY)
    threading.Thread(target=run, name='players-warm', daemon=True).start()


def _get(path, league_id, params=()):
    import urllib.parse
    import urllib.request
    port = os.getenv('FANTASY_PORT', '5001')
    url = f'http://127.0.0.1:{port}/api{path}' + ('?' + urllib.parse.urlencode(list(params)) if params else '')
    req = urllib.request.Request(url, headers={'X-League': league_id, 'X-Warm': '1'})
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
                _get('/start-day/status', lg.id)   # asked on every open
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


if __name__ == '__main__':
    if sys.argv[1:2] != ['misses']:
        sys.exit('usage: py -3.11 page_cache.py misses [log ...]')
    misses(sys.argv[2:])
