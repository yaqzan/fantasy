"""Nightly season-stats refresh, driven by the Daily Leaders poller (daily_leaders.poll_once).

Once every regular-season game of an NBA day is final (ESPN), `pull_api_data.py --after-games`
runs in its own process: it exits NOT_YET (75) until stats.nba.com's game log holds the whole
night (it lags the final buzzer), then does the full pull (schedule, standings, rosters, techs,
every player's season / last-5 / last-10). Retried every RETRY_SECONDS, given up GIVE_UP_HOURS after the
night's games ended with a push (owner 2027-01-01), cleared by the next night that works.
Preseason nights never run (they aren't in the regular-season stats).
"""
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(ROOT, 'stats_refresh.log')
RETRY_SECONDS = 30 * 60
GIVE_UP_HOURS = 12
NOT_YET = 75

_runs = {}  # NBA date -> {'proc', 'next', 'since', 'done', 'tries', 'last'}


def _log(msg):
    with open(LOG, 'a', encoding='utf-8') as f:
        f.write(f'{datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n')


def _page(failing):
    """A push when a night's update is given up, an all-clear when a later one works (silent when nothing was open).
    True once nothing is left to send."""
    try:
        import pharos
        result = pharos.incident('nightly-stats', {'Nightly stats': f'no update after {GIVE_UP_HOURS}h'} if failing else {},
                                 source='fantasy', noun='stats update')
        if result is None or pharos.delivered(result.status):
            return True
        _log(f'push not sent: {result.status}')
    except Exception as e:   # never into the poller
        _log(f'pharos: {e}')
    return False


def _counts(g):
    """A game the NBA's regular-season log will hold. Play-in, playoff and NBA Cup final nights are given up every
    time, so they never push."""
    return g.get('season_type') == 2 and not g.get('cup_final')


def _ended(board):
    """When the night's last game could have ended (last tip + 3 h), or None without start times."""
    starts = [datetime.fromisoformat(g['start'].replace('Z', '+00:00')) for g in board if g.get('start')]
    return (max(starts) + timedelta(hours=3)).astimezone() if starts else None


def _finals(board):
    """Regular-season games of the day that ended (postponed games never reach the NBA log)."""
    return [g for g in board if not g.get('preseason') and g['state'] == 'post'
            and str(g.get('detail') or '').startswith('Final')]


def _score(g):
    """'113-112': ESPN's final score, high first (the pull holds the NBA log to it: a half-played late game is not trusted)."""
    return '-'.join(str(s) for s in sorted((int(t['score']) for t in g['teams']), reverse=True))


def _already_refreshed(board, early=timedelta(0)):
    """A pull finished after the night's last game could have ended: a restarted server doesn't redo the night.
    `early`: also count a pull that long before then."""
    from fantasy_database import Player
    from peewee import fn
    ended = _ended(board)
    newest = Player.select(fn.MAX(Player.api_updated_at)).scalar()
    return ended is not None and newest is not None and newest.astimezone() >= ended - early


def tick(day, cur, on_done=None):
    """One poller pass for one NBA date's cached slate."""
    board = cur['scoreboard'] if cur else []
    regular = [g for g in board if not g.get('preseason')]
    if not regular or any(g['state'] != 'post' for g in regular):
        return
    run = _runs.get(day)
    if run is None:
        ended = _ended(board)   # not "first seen": a restart must not start the hours again
        since = min(time.time(), ended.timestamp()) if ended else time.time()
        run = _runs[day] = {'proc': None, 'next': 0.0, 'since': since, 'done': False, 'tries': 0, 'last': None}
        if _already_refreshed(board):
            run.update(done=True, last='already refreshed')
            _page(False)   # e.g. pulled by hand after a give-up, then a restart
    if run['done']:
        return
    proc = run['proc']
    if proc is not None:
        code = proc.poll()
        if code is None:
            return  # still pulling
        run['proc'] = None
        if code == 0:
            run.update(done=True, last='refreshed')
            _log(f'{day}: season stats refreshed (try {run["tries"]})')
            _page(False)
            if on_done:
                on_done()
            return
        run['last'] = 'not in the NBA log yet' if code == NOT_YET else f'exit {code}'
        _log(f'{day}: {run["last"]}; retry in {RETRY_SECONDS // 60} min')
        run['next'] = time.time() + RETRY_SECONDS
    if run['tries'] and time.time() - run['since'] > GIVE_UP_HOURS * 3600:   # always one try first
        run.update(last=f'gave up after {GIVE_UP_HOURS} h', next=time.time() + RETRY_SECONDS)
        _log(f'{day}: {run["last"]} ({run["tries"]} tries); run pull_api_data.py by hand')
        # No push for a night that was pulled before its last game "could have ended" and failed only on a redo after a
        # restart. An unsent push is tried again.
        run['done'] = (not any(_counts(g) for g in regular) or _already_refreshed(board, early=timedelta(hours=1))
                       or _page(True))
        return
    if time.time() >= run['next']:
        run['tries'] += 1
        args = [sys.executable, os.path.join(ROOT, 'pull_api_data.py'),
                '--after-games', day.isoformat(), '--games', str(len(_finals(board))),
                '--scores'] + [_score(g) for g in _finals(board)]
        log = open(LOG, 'a', encoding='utf-8')
        log.write(f'{datetime.now():%Y-%m-%d %H:%M:%S} {day}: try {run["tries"]}: {" ".join(args[1:])}\n')
        log.flush()
        env = {**os.environ, 'PYTHONIOENCODING': 'utf-8'}
        run['proc'] = subprocess.Popen(args, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, env=env,
                                       creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        log.close()


def next_check(day):
    """Epoch the poller should look at this night's refresh again, or None: every 2 minutes while
    the pull runs (to catch its exit), else the retry time."""
    run = _runs.get(day)
    if run is None or run['done']:
        return None
    return time.time() + 120 if run['proc'] is not None else run['next']


def status():
    """{date: last outcome} for the API (what the page can show about season stats)."""
    return {d.isoformat(): {'done': r['done'], 'running': r['proc'] is not None, 'tries': r['tries'], 'last': r['last']}
            for d, r in _runs.items()}
