"""The platform (Yahoo / Fantrax) is the source of truth for my roster; the DB is a cache of it.

Pages load the DB's roster first. The page then calls `/api/roster-sync` (`refresh_my_team`): one platform call
(throttled `TTL` s per league, one at a time) writes Yahoo's / Fantrax's roster (and Yahoo's IL slots and pickups used)
into the DB. Every /api response carries `X-Roster-Version` (`version`: my roster as the DB holds it), and a page whose data
was loaded under another version reloads in place (frontend `useRosterRefresh`, and `App.js` when the owner comes back to the app).

When the platform can't be reached (the home server's login expired, or the site is down) the DB copy stands and the
answer says so (`status`): the page shows a note, and an expired login pushes once through Pharos (`incident`:
re-pushed after 12 h, and "recovered" when a refresh works again). The hourly tasks still run: they cover every other
team, free agents, waivers, positions and the transaction log, and keep the DB warm when nobody has the app open."""
import os
import subprocess
import sys
import threading
import time
import zlib

ROOT = os.path.dirname(os.path.abspath(__file__))
_lock = threading.Lock()
FAIL_BACKOFF = 60   # seconds a failed refresh is not retried
TTL = 15   # seconds between two platform calls for my roster: long enough to stop a burst, short enough to see a pickup just made
_status = {}     # str(league id) -> {'error': None | 'login' | 'down', 'detail': str, 'error_at': epoch}


class SyncFailed(Exception):
    """The platform could not be read (the message is what the platform helper said)."""


def classify(message):
    """'login' when the platform helper says the saved login is no good (Yahoo: 'says not logged in'; Fantrax: a page error,
    which its helper blames on the login, or no Firefox cookies), else 'down'. Any other text, even one that mentions
    'sign in' in a returned HTML page, is 'down'."""
    m = str(message).lower()
    return 'login' if any(w in m for w in ('not logged in', 'log in to fantrax.com')) else 'down'


def version(lg):
    """A number for my roster as the DB holds it now: players, IL slots, pickups used. Read from the rows, not counted here, so a
    pickup the hourly task (another process) wrote first changes it too, and an API restart doesn't."""
    from fantasy_database import FantasyTeamPlayer
    from fantasy_team_helper import get_team_by_abv
    team = get_team_by_abv(lg, lg.my_team)
    if team is None:
        return 0
    rows = FantasyTeamPlayer.select(FantasyTeamPlayer.player_id, FantasyTeamPlayer.il).where(FantasyTeamPlayer.fantasy_team_id == team.id).tuples()
    return zlib.crc32(repr((sorted((pid, bool(il)) for pid, il in rows), team.adds_used, team.adds_week)).encode())


def status(league_id):
    return dict(_status.get(str(league_id)) or {'error': None, 'detail': ''})


def _incident(lg, failing):
    """One Pharos incident per PLATFORM (two Fantrax leagues share the one Firefox login: one page, not one per league).
    Called with failing=True on a login failure and failing=False after every good refresh (Pharos's contract: it can only
    send 'recovered' if it hears the all-clear, and it ignores the call when nothing was failing)."""
    try:   # a push is a courtesy: never let it break a refresh
        import pharos
        pharos.incident(f'{lg.platform}-login', {f'{lg.platform} login': 'saved login expired'} if failing else {},
                        source='fantasy', noun='login')
    except Exception as e:
        print(f'roster refresh: pharos: {e}')


def refresh_my_team(lg):
    """Refresh my roster from the platform, at most once per `TTL` seconds. Returns the change lines ([] = already equal, None = throttled / failed /
    not a Yahoo or Fantrax league); `status(lg.id)` says whether the last attempt failed and why."""
    key = str(lg.id)
    with _lock:   # one platform call at a time: a second caller waits, then hits the throttle
        bad = _status.get(key)
        if bad and bad['error'] and time.time() - bad.get('error_at', 0) < FAIL_BACKOFF:
            return None   # it just failed: don't hammer a dead login on every page open
        try:
            if lg.platform == 'yahoo':
                import pull_yahoo
                changes = pull_yahoo.sync_my_team(lg, TTL)
            elif lg.platform == 'fantrax':
                import pull_fantrax
                changes = pull_fantrax.sync_my_team(lg, TTL)
            else:
                return None
        except SyncFailed as e:
            kind = classify(e)
            _status[key] = {'error': kind, 'detail': str(e)[:200], 'error_at': time.time()}
            if kind == 'login':
                _incident(lg, True)
            return None
        if changes is None:   # throttled, or nothing to compare: no news either way
            return None
        _status[key] = {'error': None, 'detail': ''}
        _incident(lg, False)   # every good refresh: survives a restart or a 'down' between the failure and the recovery
        if changes:
            import page_cache
            page_cache.after_pull('my roster')
        return changes


# ---- the whole league, on the owner's long pull-down (2026-12-26): the hourly task's own command, run now
FULL_EVERY = 600   # seconds between full syncs of a platform started from the site: anyone can pull, and a Yahoo one is ~27 calls
LOGS = os.path.join('ops', 'windows', 'logs')
_full_lock = threading.Lock()
_full = {}   # platform -> {'proc', 'at'}


def league_syncing(lg):
    """A sync of every team in this league's platform is running: ours or the hourly task's."""
    import pulls
    ours = _full.get(lg.platform)
    return bool(ours and ours['proc'].poll() is None) or lg.platform in pulls.running()


def league_failed(lg):
    """No full sync has gone through since the last one started here. The pulls touch their .ok stamp only when every league
    came in; the exit code is no guide (Fantrax down exits 0)."""
    ours = _full.get(lg.platform)
    if not ours or league_syncing(lg):
        return False
    stamp = os.path.join(ROOT, LOGS, f'{lg.platform}.log.ok')
    return not os.path.exists(stamp) or os.path.getmtime(stamp) < ours['at']


def sync_league(lg):
    """Start the full sync (rosters, waivers, statuses, bids) in its own process; it ends by rebuilding the cached pages
    (pulls.pull). Returns whether one is running: False when the last one started under FULL_EVERY ago and is over."""
    command = {'yahoo': ['pull_yahoo.py', 'sync', '--league', str(lg.platform_league_id)],
               'fantrax': ['pull_fantrax.py', 'rosters']}.get(lg.platform)
    if not command or not lg.platform_league_id:
        return False
    with _full_lock:
        if league_syncing(lg):   # two at once would write the same rows
            return True
        if time.time() - _full.get(lg.platform, {'at': 0})['at'] < FULL_EVERY:
            return False
        os.makedirs(os.path.join(ROOT, LOGS), exist_ok=True)
        at = time.time()
        proc = subprocess.Popen([sys.executable, *command, '--apply', '--log', os.path.join(LOGS, f'{lg.platform}.log')], cwd=ROOT,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        _full[lg.platform] = {'proc': proc, 'at': at}
        return True
