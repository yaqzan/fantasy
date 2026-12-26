"""Title chance per move of the week plan: what each add and drop does to my title odds over the rest of the season
(season_odds.SeasonOdds; owner 2026-12-26: a pickup can help this week and cost the title).

A season model takes ~40 s and season_odds changes a module constant, so the API (`ask`) starts
`python title_odds.py <league>` hidden and reads what it wrote (.cache/title_odds_<league>.json). Each priced week plan
(not next week's) also goes to .cache/title_odds_history.jsonl.

    python title_odds.py <league>          price the job the API wrote
    python title_odds.py <league> --now    price this week's plan and print it
"""
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime

ROOT = os.path.dirname(os.path.abspath(__file__))
STALE_LOCK = 600     # a run older than this died with an earlier server process
SIMS = 100_000
KEPT = 20            # priced plans remembered
_procs = {}
_tried = {}          # (league, key): when a run for it was last started
_lock = threading.Lock()


def path(league_id, ext):
    return os.path.join(ROOT, '.cache', f'title_odds_{league_id}.{ext}')


def moves_of(plan):
    """[{add, drop, date}] in plan order: the pairs the page shows (`view.moves`: an add and the drop that makes its room),
    then a drop no add goes with. Without a view, every add and drop on its own."""
    rows = [(x['type'], x['player'], d['date']) for d in plan['days'] for x in d['transactions'] if x['type'] in ('add', 'drop')]
    pairs = [{'add': m.get('add'), 'drop': m.get('drop'), 'date': m.get('date')} for m in (plan.get('view') or {}).get('moves') or []]
    paired = {(t, p) for m in pairs for t, p in (('add', m['add']), ('drop', m['drop'])) if p}
    lone = [{'add': p if t == 'add' else None, 'drop': p if t == 'drop' else None, 'date': d}
            for t, p, d in rows if (t, p) not in paired]
    return sorted(pairs + lone, key=lambda m: str(m['date']))


def streamed(plan):
    """Players the plan both adds and drops: a one-week stream says nothing about the season."""
    rows = [(x['type'], x['player']) for d in plan['days'] for x in d['transactions']]
    return {p for t, p in rows if t == 'add'} & {p for t, p in rows if t == 'drop'}


def start_roster(plan):
    """My players, IL included, before the plan's moves (next week's plan starts where this week's ends)."""
    skip = streamed(plan)
    rows = [(x['type'], x['player']) for d in plan['days'] for x in d['transactions'] if x['player'] not in skip]
    end = set(plan['end_roster']['roster']) | set(plan['end_roster']['il'])
    return sorted((end - {p for t, p in rows if t == 'add'}) | {p for t, p in rows if t == 'drop'})


def price(lg, roster, moves, skip=(), so=None, sims=SIMS):
    """{'base': title chance with `roster`, 'after': with every move made, 'moves': each with 'title', the change from
    making that move alone (None: only streamed players, `skip`)}. For the rest of the season; the week under way is not
    touched (its plan shows its own win chance)."""
    from season_odds import SeasonOdds
    so = so or SeasonOdds(lg, log=lambda *_: None)
    me = lg.my_team
    weeks = [w for w in so.wk if w not in so.so_far]

    def title(players):
        deltas = {w: {me: so.team_week(w, me, players)[0] - so.mw[w][me][0]} for w in weeks}
        return float(so.run(deltas, sims=sims)['title'][so.ix[me]])
    def swap(players, m):
        drop, add = (p if p not in skip else None for p in (m['drop'], m['add']))
        return [p for p in players if p != drop] + ([add] if add and add not in players else [])
    base = title(list(roster))
    out, after = [], list(roster)
    for m in moves:
        alone = swap(roster, m)
        out.append({**m, 'title': None if sorted(alone) == sorted(roster) else round(title(alone) - base, 4)})
        after = swap(after, m)
    return {'base': round(base, 4), 'after': round(title(after), 4), 'moves': out}


# ---------------------------------------------------------------- the API side

def _read(file, default):
    try:
        with open(file, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write(file, data):
    os.makedirs(os.path.dirname(file), exist_ok=True)
    tmp = file + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, file)


def running(league_id):
    proc = _procs.get(league_id)
    if proc is not None:
        if proc.poll() is None:
            return True
        _procs.pop(league_id, None)
    lock = path(league_id, 'lock')
    return os.path.exists(lock) and time.time() - os.path.getmtime(lock) < STALE_LOCK


def ask(lg, plan):
    """The title odds of `plan` (a /api/plan payload): {'supported', 'running', 'base', 'after', 'moves'}. Not priced
    yet: starts the run and says running (one at a time per league). A run that failed is not retried for the same plan."""
    if lg.missing('season_odds') or not plan.get('supported'):
        return {'supported': False}
    moves = moves_of(plan)
    if not moves:
        return {'supported': True, 'running': False, 'moves': []}
    from trade_board import roster_fingerprint
    job = {'roster': start_roster(plan), 'moves': moves, 'skip': sorted(streamed(plan))}
    raw = json.dumps([datetime.now().date().isoformat(), roster_fingerprint(lg), job], sort_keys=True)
    job['key'] = hashlib.sha1(raw.encode('utf-8')).hexdigest()[:20]
    job['week'], job['log'] = plan['week_start'], not plan.get('continues_from')
    with _lock:   # requests run side by side: one writes the job and starts the run
        done = _read(path(lg.id, 'json'), {})
        if job['key'] in done:
            return {'supported': True, 'running': False, **done[job['key']]}
        if running(lg.id):
            return {'supported': True, 'running': True}
        # a run that failed, or died before writing anything, is not started again for STALE_LOCK
        if time.time() - _tried.get((lg.id, job['key']), 0) < STALE_LOCK:
            return {'supported': True, 'running': False, 'moves': []}
        _tried[(lg.id, job['key'])] = time.time()
        _write(path(lg.id, 'job.json'), job)
        with open(path(lg.id, 'log'), 'w', encoding='utf-8') as log:
            _procs[lg.id] = subprocess.Popen([sys.executable, os.path.abspath(__file__), lg.id], cwd=ROOT, stdout=log,
                                             stderr=subprocess.STDOUT, env={**os.environ, 'PYTHONIOENCODING': 'utf-8'},
                                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return {'supported': True, 'running': True}


# ---------------------------------------------------------------- the run

def run_job(lg):
    lock = path(lg.id, 'lock')
    job = _read(path(lg.id, 'job.json'), None)
    if job is None:
        return
    with open(lock, 'w'):
        pass
    try:   # a failure (a lapsed Yahoo login too) stores nothing: `ask` tries the plan again after STALE_LOCK
        out = price(lg, job['roster'], job['moves'], job['skip'])
        done = _read(path(lg.id, 'json'), {})
        done[job['key']] = out
        _write(path(lg.id, 'json'), dict(list(done.items())[-KEPT:]))
        if job['log']:
            with open(os.path.join(ROOT, '.cache', 'title_odds_history.jsonl'), 'a', encoding='utf-8') as f:
                f.write(json.dumps({'at': datetime.now().isoformat(timespec='seconds'), 'league': lg.id, 'week': job['week'], **out}) + '\n')
    finally:
        os.remove(lock)


def main():
    import leagues
    lg = leagues.get_league(sys.argv[1])
    if '--now' not in sys.argv:
        run_job(lg)
        return
    from claim_planner import week_plan
    from fantasy_team_helper import get_current_fantasy_week_dates
    plan = week_plan(lg, None, *get_current_fantasy_week_dates(lg))
    out = price(lg, start_roster(plan), moves_of(plan), streamed(plan))
    print(f"title {out['base']:.1%} -> {out['after']:.1%}")
    for m in out['moves']:
        tag = '-' if m['title'] is None else f"{m['title'] * 100:+.1f}"
        print(f"  {str(m['date'])[5:]} add {m['add'] or '-':<22} drop {m['drop'] or '-':<22} title {tag}")


if __name__ == '__main__':
    main()
