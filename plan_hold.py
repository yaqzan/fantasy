"""The week plan's memory: the card keeps the moves it showed until another plan is clearly better.

Two plans are often a tie (2026-12-25: "drop A" and "drop B" 0.01 FPTS apart), so every rebuild could show a different drop with
no news behind it. The held plan is re-priced on today's numbers each time (its IL moves are free), so holding never costs more
than MARGIN. A held plan falls out when a pickup is claimed by a rival, when his game went by, or when the best plan is just part of it.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

MARGIN = 2.0   # FPTS (objective) a new plan must gain: 25 rebuilds with 3% noise on every game flipped a full week's plan 20 times at 0, 10 at 1, 5 at 2; 1% noise 17, 0, 0
STORE = Path(__file__).resolve().parent / '.cache' / 'held_plans.json'
_lock = threading.Lock()


def names(moves):
    """(names added, names dropped) of a plan's moves."""
    return tuple({m['player'] for m in moves if m['type'] == kind} for kind in ('add', 'drop'))


def still_to_do(held, inst):
    """The held ({player added: ISO day}, {player dropped: ISO day}) less the moves already made: an add who is mine now, a drop
    who is no longer mine. Days as the solver counts them, None = any (the day shown has passed)."""
    adds, drops = held
    owned = {p for p, d in inst.players.items() if d.owned}
    when = lambda day: inst.days.index(day) if day in inst.days else None  # noqa: E731
    adds = {p: when(d) for p, d in adds.items() if p not in owned}
    return adds, {p: when(d) for p, d in drops.items() if p in owned or p in adds}


def wasted(inst, moves):
    """A claim on a player who has no game before the plan drops him again (his one game tipped before the add was made)."""
    gone = {m['player']: m['t'] for m in moves if m['type'] == 'drop'}
    return any(m['type'] == 'add' and m['player'] in gone and not any(inst.players[m['player']].game[m['t']:gone[m['player']]])
               for m in moves)


def needless(inst, plan):
    """A drop off the active roster that leaves a spot open from then on: with an open spot a pickup drops nobody (owner 2026-12-26)."""
    from claim_planner import states
    after = states(inst, plan)
    active = [len(owned) - len(il) for owned, il in after]
    il_before = [{p for p, d in inst.players.items() if d.il}] + [il for _, il in after]
    return any(m['type'] == 'drop' and m['player'] not in il_before[m['t']] and max(active[m['t']:]) < inst.N for m in plan.moves)


def choose(inst, best, held, solve):
    """`best`, or the held plan when best gains no more than MARGIN on it: the same players on the same days, else on today's
    best days. solve(who): the solver on `inst`, RuntimeError when those moves are no longer possible. A held drop nobody needs
    any more (a spot opened since) lets the held plan go."""
    if held is None:
        return best
    todo = still_to_do(held, inst)
    new, old = names(best.moves), tuple(map(set, todo))
    if new != old and all(n <= o for n, o in zip(new, old)):   # part of the held plan: no name is swapped
        return best
    for who in (todo, tuple(map(dict.fromkeys, todo))):
        try:
            kept = solve(who)
        except RuntimeError:
            continue
        # a held add who is no longer a candidate (claimed, on waivers past this week) is not in the solver at all
        if names(kept.moves) == old and best.objective - kept.objective <= MARGIN and not wasted(inst, kept.moves) \
                and not needless(inst, kept):
            return kept
    return best


def _read():
    try:
        rows = json.loads(STORE.read_text(encoding='utf-8'))
        return {k: {'week_end': r['week_end'], 'adds': dict(r['adds']), 'drops': dict(r['drops'])} for k, r in rows.items()}
    except (OSError, ValueError, AttributeError, KeyError, TypeError):   # missing or not ours: nothing held
        return {}


def _name(key):
    return '|'.join(map(str, key))


def load(key):
    """({player added: ISO day}, {player dropped: ISO day}) last shown under `key` (claim_planner.cached_week_plan's), or None.
    A week with no plan of its own yet (key's last part, `after`, is None) takes what the next-week card showed for it."""
    with _lock:
        rows = _read()
    row = rows.get(_name(key))
    if row is None and key[-1] is None:
        row = next((r for k, r in rows.items() if k.startswith(_name(key[:-1]) + '|')), None)
    return (row['adds'], row['drops']) if row else None


def save(key, week_end, days):
    """Remember the plan just shown under `key` (its payload's `days`); weeks that are over go."""
    from daily_leaders import nba_today
    today = nba_today().isoformat()   # not the plan's first day: the next-week card's would throw this week's plan away
    adds, drops = ({x['player']: d['date'] for d in days for x in d['transactions'] if x['type'] == kind} for kind in ('add', 'drop'))
    with _lock:
        rows = {k: r for k, r in _read().items() if r['week_end'] >= today}
        rows[_name(key)] = {'week_end': week_end, 'adds': adds, 'drops': drops}
        try:
            STORE.parent.mkdir(exist_ok=True)
            tmp = STORE.with_suffix('.tmp')
            tmp.write_text(json.dumps(rows, indent=1), encoding='utf-8')
            os.replace(tmp, STORE)
        except OSError as e:   # the terminal is reading it: the plan still shows, the next build saves
            print(f'plan hold: {e}')
