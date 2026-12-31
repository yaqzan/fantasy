"""Title chance per player and per move of the week plan: what each add and drop does to my title odds over the rest of
the season (season_odds.SeasonOdds; owner 2026-12-26: a pickup can help this week and cost the title). `values` is what
the week plan weighs past this week; `ask` is the page's title chance and the number on each of its swaps. A player counts for what
the team scores with him after the week's pickups, less what it scores without him (roster_worth.py).

A season model takes ~40 s and season_odds changes a module constant, so the API (`ask`) starts
`python title_odds.py <league>` hidden and reads what it wrote (.cache/title_odds_<league>.json). Each priced week plan
(not next week's) also goes to .cache/title_odds_history.jsonl, which the page's week-on-week ticker reads (`last_week`).

    python title_odds.py <league>                  price the plan the API wrote down
    python title_odds.py <league> --values <stamp>   price every player the plan could hold or add
    python title_odds.py <league> --now            price this week's plan and print it
    python title_odds.py <league> --swap "<add>" "<drop>"   price a swap the plan did not pick (repeatable; "-" = nobody)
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
HISTORY = os.path.join(ROOT, '.cache', 'title_odds_history.jsonl')
STALE_LOCK = 600     # a run older than this died with an earlier server process
SIMS = 100_000
KEPT = 20            # priced plans remembered
TITLE_FPTS = 100     # this week's points that move the title about 1 point of chance (+20 = +0.24, +40 = +0.38, 2026-12-26)
NEXT_BUMP = 40       # points added to and taken from next week to read what one is worth in title chance
NEXT_FPTS = (50, 500)   # limits on that: a decided week would make every point past it worth more than any game in it
VALUE_POOL = 60      # best free agents priced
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


def _worth(lg, so):
    """(roster_worth.RosterWorth of my team, the free agents worth pricing, best first)."""
    from fantasy_team_helper import get_available_players
    from player_stats import AVAILABILITY
    from roster_worth import POOL, RosterWorth
    week = next((week for w, week in so.wk.items() if w not in so.so_far), None)
    if week is None:   # the final under way or played: no move changes the title past this week
        return RosterWorth(so, []), []
    fpts = lambda p: (week.stats[p].get('FPTS_projected') or 0.0) * (week.avail or {}).get(p, (AVAILABILITY,))[0]  # noqa: E731
    free = sorted(get_available_players(lg, week.stats), key=lambda p: (-fpts(p), p))[:POOL]
    return RosterWorth(so, free), free[:VALUE_POOL]


def price(lg, roster, moves, skip=(), so=None, sims=SIMS, worth=None):
    """{'base': title chance with `roster`, 'after': with every move made, 'teams': every team's then ({abv: chance}), 'moves': each with 'title', the change from
    making that move alone (None: only streamed players, `skip`)}. For the rest of the season; the week under way is not
    touched (its plan shows its own win chance)."""
    from season_odds import SeasonOdds
    so = so or SeasonOdds(lg, log=lambda *_: None)
    worth = worth or _worth(lg, so)[0]
    me = lg.my_team

    def shares(players, gone):
        return so.run(worth.deltas(players, gone), sims=sims)['title']

    def title(players, gone):
        return float(shares(players, gone)[so.ix[me]])

    def swap(players, m):
        drop, add = (p if p not in skip else None for p in (m['drop'], m['add']))
        return [p for p in players if p != drop] + ([add] if add and add not in players else [])
    adds = {m['add'] for m in moves if m['add'] and m['add'] not in skip}
    base = title(list(roster), ())
    out, after = [], list(roster)
    for m in moves:
        alone = swap(roster, m)
        gone = {m['add']} & adds   # with him against never having him: without the swap someone else has him
        out.append({**m, 'title': None if sorted(alone) == sorted(roster) else round(title(alone, gone) - title(list(roster), gone), 4)})
        after = swap(after, m)
    end = shares(after, adds)
    return {'base': round(base, 4), 'after': round(float(end[so.ix[me]]), 4), 'moves': out,
            'teams': {t: round(float(end[i]), 4) for t, i in so.ix.items()}}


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


def running(league_id, lock='lock'):
    proc = _procs.get((league_id, lock))
    if proc is not None:
        if proc.poll() is None:
            return True
        _procs.pop((league_id, lock), None)
    file = path(league_id, lock)
    return os.path.exists(file) and time.time() - os.path.getmtime(file) < STALE_LOCK


def _start(lg, key, args, lock, log_ext, job=None):
    """Start this file in its own hidden process for `key`, one at a time per league and `lock`. True = one is running;
    False = a run for this key failed or died lately (not started again for STALE_LOCK). Call with `_lock` held."""
    if running(lg.id, lock):
        return True
    if time.time() - _tried.get((lg.id, key), 0) < STALE_LOCK:
        return False
    _tried[(lg.id, key)] = time.time()
    if job is not None:
        _write(path(lg.id, 'job.json'), job)
    os.makedirs(os.path.join(ROOT, '.cache'), exist_ok=True)
    with open(path(lg.id, log_ext), 'w', encoding='utf-8') as log:
        _procs[(lg.id, lock)] = subprocess.Popen([sys.executable, os.path.abspath(__file__), lg.id, *args], cwd=ROOT,
                                                 stdout=log, stderr=subprocess.STDOUT, env={**os.environ, 'PYTHONIOENCODING': 'utf-8'},
                                                 creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return True


def held_stamp(league_id):
    """Which values are stored: the plan's caches key on it, so new ones rebuild the plan."""
    return _read(path(league_id, 'values.json'), {}).get('stamp')


def values(lg):
    """({player: share of title chance he is worth}, nothing to plan with yet): mine = what I lose dropping him, a free
    agent = what I gain adding him. Priced for today's rosters in the background (~3 min); until then, or if that fails,
    the last values stored. (None, True) while the first run ever goes; (None, False) when the league has no season odds
    or no run has worked: the plan then weighs its own four weeks."""
    if lg.missing('season_odds'):
        return None, False
    from trade_board import roster_fingerprint
    stamp = f'4:{datetime.now().date().isoformat()}:{roster_fingerprint(lg)}'   # 4 = the file's layout and the model behind it: an older one is priced again
    cached = _read(path(lg.id, 'values.json'), {})
    held = cached.get('values')
    if cached.get('stamp') == stamp:
        return held, False
    with _lock:
        started = _start(lg, stamp, ['--values', stamp], 'values.lock', 'values.log')
    return held, held is None and started


def next_start(lg, today):
    """The first day (ISO) of the week after the one under way, None in the season's last week."""
    return min((w['start'] for w in lg.weeks() if w['start'] > today.isoformat()), default=None)


def next_values(lg, week_start):
    """(values with the week starting `week_start` left out, that week's points per point of title chance) for a plan of the week
    after this one, or (None, None): not priced for that week (a later one, or the first run is not done). Priced by `values`' run."""
    held = _read(path(lg.id, 'values.json'), {}).get('next') or {}
    return (held['values'], held['fpts']) if held.get('start') == str(week_start) else (None, None)


def last_week(lg, today=None):
    """My title chance where last week left it: the last one priced during the fantasy week before today's, whichever week's
    plan it was (no-move plans of two weeks share one reading). `base`, the roster as it stood: not moves only planned then.
    None = the page was not opened that week."""
    today = (today or datetime.now().date()).isoformat()
    starts = sorted(w['start'] for w in lg.weeks() if w['start'] <= today)
    if len(starts) < 2:
        return None
    prev, cur = starts[-2:]
    out = None
    try:
        with open(HISTORY, encoding='utf-8') as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:   # a line cut short by a killed run
                    continue
                if r['league'] == lg.id and prev <= r['at'][:10] < cur:
                    out = r['base']
    except OSError:
        return None
    return out


def ask(lg, plan):
    """The title odds of `plan` (a /api/plan payload): {'supported', 'running', 'base', 'after', 'teams', 'moves', 'last_week'}. Not priced
    yet: starts the run and says running (one at a time per league). A run that failed is not retried for the same plan."""
    if lg.missing('season_odds') or not plan.get('supported'):
        return {'supported': False}
    moves = moves_of(plan)   # none: the title chance alone
    from trade_board import roster_fingerprint
    job = {'roster': start_roster(plan), 'moves': moves, 'skip': sorted(streamed(plan))}
    raw = json.dumps([3, datetime.now().date().isoformat(), roster_fingerprint(lg), job], sort_keys=True)   # 3 = what `price` stores: an older reading is priced again
    job['key'] = hashlib.sha1(raw.encode('utf-8')).hexdigest()[:20]
    job['week'], job['log'] = plan['week_start'], not plan.get('continues_from')
    with _lock:   # requests run side by side: one writes the job and starts the run
        done = _read(path(lg.id, 'json'), {})
        if job['key'] in done:
            return {'supported': True, 'running': False, **done[job['key']], 'last_week': last_week(lg)}
        if _start(lg, job['key'], [], 'lock', 'log', job):
            return {'supported': True, 'running': True}
    return {'supported': True, 'running': False, 'moves': []}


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
            with open(HISTORY, 'a', encoding='utf-8') as f:
                f.write(json.dumps({'at': datetime.now().isoformat(timespec='seconds'), 'league': lg.id, 'week': job['week'], **out}) + '\n')
    finally:
        os.remove(lock)


def value_players(lg, so=None, after=0, worth=None):
    """`values`' numbers, computed. after: only the weeks past this one (a plan of week `after` counts its own games). worth: _worth()."""
    from season_odds import SeasonOdds
    so = so or SeasonOdds(lg, log=lambda *_: None)
    worth, free = worth or _worth(lg, so)
    weeks = [w for w in worth.weeks if w > after]   # not only `after` itself: a week whose first game is still to come is not in so_far
    mine = list(so.rosters[lg.my_team])
    done = {}

    def title(players, gone=()):
        d = worth.deltas(players, gone, weeks)
        key = tuple(round(x[lg.my_team], 6) for x in d.values())   # most free agents change nothing: one simulation for them all
        if key not in done:
            done[key] = float(so.run(d, sims=SIMS)['title'][so.ix[lg.my_team]])
        return done[key]
    base = title(mine)
    out = {p: title(mine + [p], {p}) - base for p in free}
    # pickups overlap (with DiVincenzo in, Strus added nothing, though alone he added 1.6 points): the plan adds these up,
    # so everyone but the best is priced with the best already on the roster
    if out:
        best = max(out, key=out.get)
        out.update({p: title(mine + [best, p], {best, p}) - title(mine + [best], {best, p}) for p in free if p != best and out[p] > 0})
    out.update({p: base - title([q for q in mine if q != p]) for p in mine})
    return {p: round(v, 4) for p, v in out.items()}


def next_week(lg, so, worth=None):
    """`next_values`' numbers, computed: {'start', 'values', 'fpts'}, or None in the season's last week."""
    from daily_leaders import nba_today
    start = next_start(lg, nba_today())
    wk = next((w for w in so.wk if so.weeks[w]['start'] == start), None)
    if wk is None:
        return None
    low, high = (float(so.run({wk: {lg.my_team: d}}, sims=SIMS)['title'][so.ix[lg.my_team]]) for d in (-NEXT_BUMP, NEXT_BUMP))
    fpts = 2 * NEXT_BUMP / max((high - low) * 100, 1e-9)
    return {'start': start, 'values': value_players(lg, so, after=wk, worth=worth), 'fpts': round(min(max(fpts, NEXT_FPTS[0]), NEXT_FPTS[1]))}


def run_values(lg, stamp):
    lock = path(lg.id, 'values.lock')
    with open(lock, 'w'):
        pass
    try:
        from season_odds import SeasonOdds
        so = SeasonOdds(lg, log=lambda *_: None)
        worth = _worth(lg, so)
        _write(path(lg.id, 'values.json'), {'stamp': stamp, 'values': value_players(lg, so, worth=worth), 'next': next_week(lg, so, worth)})
    finally:
        os.remove(lock)


def price_swaps(lg, swaps):
    """Print the title change of each (add, drop) alone, from today's roster."""
    from season_odds import SeasonOdds
    so = SeasonOdds(lg, log=lambda *_: None)
    mine, known = so.rosters[lg.my_team], next(iter(so.wk.values())).stats
    moves = [{'add': add if add != '-' else None, 'drop': drop if drop != '-' else None} for add, drop in swaps]
    for m in moves:
        if m['add'] and (m['add'] not in known or m['add'] in mine):
            raise SystemExit(f"{m['add']}: {'already mine' if m['add'] in mine else 'no such player'}")
        if m['drop'] and m['drop'] not in mine:
            raise SystemExit(f"{m['drop']}: not on my roster")
    out = price(lg, mine, moves, so=so)
    print(f"title {out['base']:.1%}")
    for m in out['moves']:
        print(f"  add {m['add'] or '-':<22} drop {m['drop'] or '-':<22} title {m['title'] * 100:+.1f}")


def main():
    import leagues
    lg = leagues.get_league(sys.argv[1])
    if '--values' in sys.argv:
        run_values(lg, sys.argv[sys.argv.index('--values') + 1])
        return
    if '--swap' in sys.argv:
        args = sys.argv[2:]
        swaps = [args[i + 1:i + 3] for i, a in enumerate(args) if a == '--swap']
        if any(len(s) < 2 for s in swaps):
            raise SystemExit('--swap "<add>" "<drop>" ("-" = nobody)')
        price_swaps(lg, swaps)
        return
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
