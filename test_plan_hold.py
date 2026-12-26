"""Rules (owner 2026-12-25): the week plan keeps the moves it showed until another plan is clearly better (two drops 0.01 FPTS apart
swapped on a rebuild), and an add says when: a real role change at once, a short-term fill-in by the last tip-off that costs nothing."""
from datetime import date

import claim_planner as cp
import claim_timing
import daily_leaders
import plan_hold

DAYS = ['2026-12-25', '2026-12-26', '2026-12-27']


def instance(drop_a=10.0, drop_b=10.01, pickup=25.0):
    def player(v, **k):
        return cp.PlayerData(fpts=max(v), elig=['UTIL'], v=v, game=[x > 0 for x in v], **k)
    players = {'A': player([0, 0, drop_a], owned=True, team='a'), 'B': player([0, 0, drop_b], owned=True, team='b'),
               'New': player([0, pickup, pickup], first_add=0, team='n')}
    return cp.Instance(days=DAYS, slots=['UTIL', 'UTIL'], open_slots=[['UTIL'] * 2] * 3, n_slots=[2] * 3, players=players,
                       claims_left=1, N=2, K=0, opp_var=1.0)


def show(inst, held):
    best = cp.solve(inst)
    moves = plan_hold.choose(inst, best, held, lambda who: cp.solve(inst, who=who)).moves
    return tuple({m['player']: DAYS[m['t']] for m in moves if m['type'] == kind} for kind in ('add', 'drop'))


def test_a_tie_does_not_swap_the_plan_but_a_real_gain_does():
    shown = show(instance(), None)
    now = DAYS[0]
    assert shown == ({'New': now}, {'A': now})
    assert show(instance(drop_a=10.02), None) == ({'New': now}, {'B': now})    # on its own the tie flips
    assert show(instance(drop_a=10.02), shown) == shown
    assert show(instance(drop_a=20.0), shown) == ({'New': now}, {'B': now})
    hurt = instance(drop_a=0.0)                                      # a free drop: the wasted claim is under the margin
    hurt.players['New'].v = [0, 0, 0]
    assert show(hurt, shown) == ({}, {})                             # the pickup is out: the held plan has no point
    gone = instance()
    del gone.players['New']                                          # a rival claimed him
    assert show(gone, shown) == ({}, {})
    one_day = [{'t': 0, 'type': 'add', 'player': 'New'}, {'t': 1, 'type': 'drop', 'player': 'New'}]
    assert plan_hold.wasted(instance(), one_day)                     # dropped before his first game: the claim buys nothing
    assert not plan_hold.wasted(instance(), [one_day[0], {**one_day[1], 't': 2}])
    done = instance()
    done.players['New'].owned = True                                 # I made the add: only the drop is left to do
    assert plan_hold.still_to_do(shown, done) == ({}, {'A': 0})
    later = {'New': DAYS[1]}, {'A': DAYS[1]}                         # the days hold too: two adds with the same first game swapped days
    assert show(instance(), later) == later
    assert show(instance(), ({'New': '2026-12-24'}, {'A': '2026-12-24'})) == shown   # the day shown has passed


def test_a_role_change_goes_early_and_a_fill_in_waits_for_the_news():
    inst = instance()
    moves = [{'t': 0, 'type': 'drop', 'player': 'A'}, {'t': 0, 'type': 'add', 'player': 'New'}]
    tips = {('n', DAYS[1]): '2026-12-27T03:30:00+00:00', ('a', DAYS[1]): '2026-12-27T00:00:00+00:00'}
    tag = lambda surge, waivers=(), returns=(): claim_timing.tags(inst, moves, lambda p: surge, waivers, date(2026, 12, 25),  # noqa: E731
                                                      lambda team, day: tips.get((team, day)), lambda p, day: returns, lambda j, day: j == 1).get('New')
    star = lambda back: [{'id': 1, 'name': 'Star', 'p': 0.5, 'back': back, 'benched': False}]  # noqa: E731
    fill_in = lambda back: {'kind': 'out', 'causes': star(back), 'also_out': []}  # noqa: E731
    late = {'early': False, 'day': DAYS[1], 'by': tips['n', DAYS[1]], 'check': [{'name': 'Star', 'out': True}]}
    assert tag(fill_in('2026-12-26')) == late
    assert tag(fill_in(None)) == late                               # no date: not known to be long
    assert tag(fill_in('2027-02-01'))['early']
    jumped = tag({'kind': 'none', 'causes': [], 'also_out': []}, returns=[('Star', 4.0, '2026-12-27', 1)])
    assert jumped['early'] and not jumped['check']                  # his minutes jumped with Star playing
    assert tag({'kind': 'none', 'causes': [], 'also_out': star('2026-12-27')}) == late   # out for long, back in two days (Okorie)
    back = [{'id': 1, 'name': 'Star', 'p': 0.05, 'back': None, 'benched': False}]
    for kind, causes, also_out in (('none', [], back), ('back', back, [])):   # he returned: the fill-in is over, not lasting
        assert tag({'kind': kind, 'causes': causes, 'also_out': also_out}) == {**late, 'check': []}
    assert tag({'kind': 'out', 'causes': [{**star(None)[0], 'benched': True}], 'also_out': []})['early']   # the coach's choice, not an injury
    assert tag(None) == {**late, 'check': []}
    assert tag(None, returns=[('Star', 4.0, '2026-12-27', 1), ('Gone', 4.0, '2027-02-01', 2)]) == late   # hurt last night: no jump in his minutes yet
    assert tag(None, {'New'}) is None                               # a waiver claim settles the day he clears
    inst.players['A'].game = [False, True, True]                    # the drop plays that day, earlier: locked at his tip-off
    assert tag(None)['by'] == tips['a', DAYS[1]]
    inst.players['New'].game = [False] * 3                          # added for later weeks: still before the drop's last game
    tips['a', DAYS[2]] = '2026-12-27T18:00:00+00:00'
    assert tag(None)['by'] == tips['a', DAYS[2]]


def test_the_held_plan_survives_a_restart_and_old_weeks_go(monkeypatch, tmp_path):
    monkeypatch.setattr(plan_hold, 'STORE', tmp_path / 'c' / 'held.json')
    monkeypatch.setattr(daily_leaders, 'nba_today', lambda: today)
    today = date(2026, 12, 25)
    days = [{'date': DAYS[1], 'transactions': [{'type': 'add', 'player': 'New'}, {'type': 'drop', 'player': 'A'}, {'type': 'il_in', 'player': 'B'}]}]
    assert plan_hold.load(('x', 1)) is None
    plan_hold.save(('x', 1), '2026-12-27', days)
    plan_hold.save(('x', 2), '2027-01-03', [])                       # the next-week card, built right after this week's
    assert plan_hold.load(('x', 1)) == ({'New': DAYS[1]}, {'A': DAYS[1]})
    today = date(2026, 12, 28)
    plan_hold.save(('x', 2), '2027-01-03', [])
    assert plan_hold.load(('x', 1)) is None and plan_hold.load(('x', 2)) == ({}, {})


def test_last_nights_live_game_counts_for_me_after_midnight():
    """Incident 2026-12-26: from midnight Eastern to a late game's final the plan left out what my players had still to score in it but
    counted the opponent's, so the win chance on the page read 41% where the matchup model had 52%."""
    from types import SimpleNamespace as NS
    inst = instance()
    late = date(2026, 12, 24)

    class Week:
        league = NS(is_points=True, categories=['FPTS'], inverse_categories=[], settings={})
        stats, doubtful = {p: {'TEAM': d.team} for p, d in inst.players.items()}, {}
        remaining = {'a': {late: 0.5, date(2026, 12, 27): 0.5}, 'b': {date(2026, 12, 27): 0.5}}

        def team(self, roster, suffix, owned=None):
            points = sum(10.0 for p in roster for d in self.remaining.get(self.stats[p]['TEAM'], ()))
            return NS(totals={'FPTS': (100.0 + points, 1.0)}, carried={'FPTS': 100.0})
    judged = cp.score_judge(inst, cp.Plan(), Week())
    assert judged['late'] == {late: 10.0} and judged['fpts'] == 130.0 and sum(judged['per_day']) == 20.0
