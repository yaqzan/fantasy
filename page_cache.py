"""Lineup Optimizer page cache. /api/analyze (the matchup and the what-if previews), /api/pickups, /api/plan (the week plan and
next-week plan), /api/stage-plan and the Start tab's badge serve a stored response until something the answer depends on changes (`fingerprint`):
the NBA date, every shared table's last write in MySQL (injuries, Yahoo statuses, lines, depth charts, stats, projections) bar
SKIP_TABLES, this league's own rows (rosters, IL, flags, waivers, bids, results) and rules,
tonight's NBA lineup sheet, and which games of today and yesterday have tipped off or have their final box score in.

A game's live score doesn't count (owner 2026-12-24: "keep the cache even during live games and it gets busted when a new game
boxscore is added"): a page built mid-game holds that moment's score until the next tip-off, final or other change.

Refilled as the last step of whatever changed the data, never by a watcher: `after_pull` (pulls.py says who calls it).

`players()` is the app's opening request (/api/fantasy's player list, 1-2 s to build): it has no live part of its own, so an
exact key (`players_key`) is enough. `keep_players_warm()` rebuilds it in the background.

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
import weakref
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median_low

MAX_ENTRIES = 300                 # what-if previews pile up; oldest dropped
# Written all day and read by neither page: the offer board's table; tonight's NBA lineups (every 10 min while a slate is on;
# the model reads tonight through the in-memory sheet below, past days as history) and the rotation prediction log.
# `leagues`: every league switch writes it (is_active), so the league's own rules go into the key instead of its write time.
SKIP_TABLES = ('trade_offers', 'nba_lineups', 'rotation_picks', 'leagues')
# Every row belongs to one league: the key holds that league's rows, not the table's write time
LEAGUE_TABLES = ('fantasy_teams', 'fantasy_team_players', 'league_player_flags', 'waiver_bids', 'matchup_results')
SETTLE = 3                        # seconds from a pull's end to its rebuild, and between looks at a pull still writing
_store = {}                       # key -> (fingerprint, epoch, (body, status))
_building = weakref.WeakValueDictionary()   # key -> the lock its build holds
_league_hash = {}                 # league id -> (LEAGUE_TABLES' last writes, hash of its rows)
_lock = threading.Lock()
serving = False                   # True in the API process (backend/app.py): a CLI run that loads box scores must not rebuild its pages
_warmed_for = None                # the NBA date maybe_warm() last asked for
_pending, _warming = set(), False   # pulls that finished since the last rebuild began; a rebuild thread is alive


def _table_times():
    """({table: last write}, tables written in the last 2 s) of this database bar SKIP_TABLES. MySQL stamps writes to the
    second, so a write later in the same second would not show."""
    from fantasy_database import DB
    rows = DB.execute_sql('SELECT TABLE_NAME, UPDATE_TIME, NOW() FROM information_schema.tables WHERE table_schema = DATABASE()').fetchall()
    return ({t: u for t, u, _ in rows if t not in SKIP_TABLES},
            {t for t, u, now in rows if t not in SKIP_TABLES and u is not None and (now - u).total_seconds() < 2})


def _league_rows(league, stamp, settled):
    """Hash of this league's own rows in LEAGUE_TABLES, so a drop in one league leaves the others' pages alone. Read again
    only when one of those tables was written (`stamp`)."""
    from fantasy_database import DB
    hit = _league_hash.get(league.id)
    if hit and settled and hit[0] == stamp:
        return hit[1]
    rows = []
    for table in LEAGUE_TABLES:
        where = ('fantasy_team_id IN (SELECT id FROM fantasy_teams WHERE league_id = %s)' if table == 'fantasy_team_players'
                 else 'league_id = %s')
        rows.append(sorted(map(repr, DB.execute_sql(f'SELECT * FROM {table} WHERE {where}', (league.id,)).fetchall())))
    value = hashlib.sha1(json.dumps(rows).encode('utf-8')).hexdigest()
    if settled:
        _league_hash[league.id] = (stamp, value)
    return value


def _stored_inputs(league):
    """(what MySQL holds for this league's pages: every shared table's last write, the league's own rows, its rules; settled).
    Not settled: a shared table was written this same second, so a later write in it would leave the key unchanged and
    nothing built now may be stored under it."""
    times, recent = _table_times()
    own = {t: str(times.get(t)) for t in LEAGUE_TABLES}
    return ({'tables': sorted((t, str(u)) for t, u in times.items() if t not in LEAGUE_TABLES),
             'league': _league_rows(league, own, not recent & set(LEAGUE_TABLES)), 'rules': (league.name, league.settings)},
            not recent - set(LEAGUE_TABLES))


def fingerprint(league):
    """(hash, settled): everything outside the request that the matchup, pickups and week plan read (see the module note)."""
    import daily_leaders
    import role_minutes
    today = daily_leaders.nba_today()
    stored, settled = _stored_inputs(league)
    parts = {**stored, 'today': today.isoformat(),
             'sheet': sorted((str(k), v) for k, v in role_minutes.tonight_sheet(today).items()),
             'games': daily_leaders.game_marks()}
    return hashlib.sha1(json.dumps(parts, default=str).encode('utf-8')).hexdigest(), settled


def serve(league, key, build, cacheable=None):
    """build() -> (jsonable body, HTTP status). A stored answer when it still holds, else build() (stored unless an error, the
    inputs changed while it ran, a shared table was written in the 2 s before, or cacheable(body) is False: a degraded body lives only until the next
    call). One build per answer at a time: a visitor who arrives during the after-pull rebuild waits for it."""
    full = (league.id,) + tuple(key)
    with _lock:
        building = _building.get(full)
        if building is None:
            building = _building[full] = threading.Lock()
    with building:
        fp, settled = fingerprint(league)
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
        if settled and status == 200 and not degraded and (cacheable is None or cacheable(body)) and fingerprint(league)[0] == fp:
            with _lock:
                _store[full] = (fp, time.time(), (body, status))
                if len(_store) > MAX_ENTRIES:
                    for k in sorted(_store, key=lambda k: _store[k][1])[:len(_store) - MAX_ENTRIES]:
                        _store.pop(k, None)
        return body, status


def _log(league, key, result, seconds=None):
    """One miss-log line in the service's stdout. result: hit, miss (nothing stored) or stale (stored, inputs changed; `live`
    in logs before 2026-12-25: a game night, never cached). kind: the key's page, analyze split into matchup and preview (a what-if or moves=true); warm() asking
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


PLAYERS_MAX_AGE = 15 * 60          # rebuilt at least this often: bounds what players_key can't see (the
                                  # stored schedule, re-read from MySQL every 10 min)
WARM_EVERY = 10                   # seconds between the background checks that rebuild it when something changed
_players = {}                     # league id -> (key, epoch, (list as JSON bytes, number of players, hash of the bytes))
_players_locks = {}


def players_key(league):
    """(key, settled): everything /api/fantasy's player list is built from: the dates, what MySQL holds for this league, the
    rotation poller's state (nba_rotation, in memory) and the minutes surges (recomputed every 5 min)."""
    import nba_rotation
    import role_minutes
    from datetime import date
    from daily_leaders import nba_today
    today = nba_today()
    stored, settled = _stored_inputs(league)
    try:
        surges = role_minutes.surges(today)
    except Exception:
        surges = {}
    parts = {**stored, 'today': (today.isoformat(), date.today().isoformat()),
             'rotation': (nba_rotation.get_state()['as_of'], bool(nba_rotation.current(today) or nba_rotation.current(today, key='estimates'))),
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
    """Each poller pass (daily_leaders.poll_once): rebuild once per NBA date (the date is in the fingerprint, so entries from
    before midnight are dead) and after a server start."""
    global _warmed_for
    import daily_leaders
    today = daily_leaders.nba_today()
    if _warmed_for != today:
        _warmed_for = today
        after_pull('new day')


def after_pull(source):
    """A pull finished writing: rebuild the pages, SETTLE seconds from now (never blocks, never raises into the pull). Calls
    that arrive meanwhile share one rebuild, or get one more after it. Another pull still writing: the rebuild waits for it
    (pulls.py). Nothing changed: every page is a hit and the pass costs nothing."""
    global _warming
    if not serving:
        return
    with _lock:
        _pending.add(source)
        if _warming:
            return
        _warming = True
    threading.Thread(target=_rebuild, name='page-cache-warm', daemon=True).start()


def _rebuild():
    global _warming
    import pulls
    waiting = None
    while True:
        time.sleep(SETTLE)
        with _lock:
            sources = ', '.join(sorted(_pending))
            _pending.clear()
            if not sources:
                _warming = False
                return
        try:
            busy = pulls.running()
            if busy:
                with _lock:
                    _pending.add(sources)
                if waiting != busy:
                    print(f'page cache: after {sources}: waiting for {", ".join(busy)} to finish writing', flush=True)
                waiting = busy
                continue
            waiting = None
            for _ in range(20):   # that pull may have written a moment ago: `serve` would store nothing yet
                if not _table_times()[1]:
                    break
                time.sleep(0.5)
            print(f'page cache: rebuilding after {sources}', flush=True)
            warm()
        except Exception as e:
            print(f'page cache: rebuild after {sources}: {e}', flush=True)


def warm():
    """Ask for every page of every league with a team set as mine (current week, its default stats), the league in use first."""
    import urllib.request
    from datetime import date
    from fantasy_database import DB
    from fantasy_team_helper import get_next_week_dates
    from leagues import get_league, list_leagues
    port = os.getenv('FANTASY_PORT', '5001')
    for _ in range(60):   # at server start the poller runs before Flask listens
        try:
            urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=5).close()
            break
        except Exception:
            time.sleep(2)
    try:
        active = get_league(None).id
        for lg in sorted(list_leagues(), key=lambda lg: lg.id != active):
            if not lg.my_team:
                continue
            t0 = time.time()
            try:
                now = _get('/analyze', lg.id)
                nxt, _ = get_next_week_dates(lg, date.fromisoformat(now['week_start']))
                later = [('week_start', nxt.isoformat())] if nxt else None   # the page asks for both weeks by date
                if later:
                    _get('/analyze', lg.id, later)
                _get('/start-day/status', lg.id)   # asked on every open
                if lg.is_points:
                    plan = _get('/plan', lg.id)   # the week's moves, then next week's from where they end
                    if plan.get('supported') and later:
                        _get('/plan', lg.id, later + [('after', 'previous')])
                else:   # the claim still to make: this week's while one is left, else next week's
                    when = later if later and not now.get('claims_left') else [('week_start', now['week_start'])]
                    card = _get('/pickups', lg.id, when).get('claims') or {}
                    if lg.capabilities().get('guillotine'):   # its card is the stage plan's pick
                        plan = _get('/stage-plan', lg.id)
                        card = (plan.get('cards') or {}).get(when[0][1]) or card
                        for w in (plan.get('weeks') or [])[2:]:   # the page shows every matchup left in the stage
                            _get('/analyze', lg.id, [('week_start', w['start'])])
                    claims = card.get('claims') or []   # the top pick, and in a race the first free agent
                    for c in {c['add']: c for c in claims[:1] + [c for c in claims if not c.get('on_waivers')][:1]}.values():
                        drop = c['drops'][0]['drop'] if c['drops'] else None
                        _get('/analyze', lg.id, when + [('add', c['add'])] + ([('drop', drop)] if drop else []) + [('day', c['date'])])
                print(f'page cache: warmed {lg.id} in {time.time() - t0:.0f} s', flush=True)
            except Exception as e:   # one league failing must not stop the rest
                print(f'page cache: warm {lg.id}: {e}', flush=True)
    finally:
        if not DB.is_closed():
            DB.close()


if __name__ == '__main__':
    if sys.argv[1:2] != ['misses']:
        sys.exit('usage: py -3.11 page_cache.py misses [log ...]')
    misses(sys.argv[2:])
