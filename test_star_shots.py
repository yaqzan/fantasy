"""A star back from a long absence lowers what his teammates' rates are worth, for more than four games (2026-12-28: the app
listed a player as the best pickup on numbers he put up while his team's top scorer was out)."""
from collections import defaultdict
from datetime import date, timedelta

import numpy as np

import role_minutes as rm

STAR, MATE = 1, 2


def season():
    """20 games: the star (18 FGA) played the first 5 beside his teammate, then sat."""
    s = rm.Season.__new__(rm.Season)
    s.prof_keys, s._shot_ctx, s.prior, s.line_min, s.last_shots = ['fga'], {}, {}, {MATE: 28.0}, {}
    s.lines, s.hist, s.ng, s.cum = {}, defaultdict(list), defaultdict(int), {}
    for i in range(20):
        d = date(2026, 11, 1) + timedelta(i * 2)
        played = {MATE: 11.0, **({STAR: 18.0} if i < 5 else {})}
        s.lines[('AAA', d)] = {p: (30.0, np.array([30.0, fga])) for p, fga in played.items()}
        for p, fga in played.items():
            s.hist[p].append(('AAA', d))
            s.ng[p] += 1
            s.cum[p] = s.cum.get(p, 0) + np.array([30.0, fga])
    return s


def test_a_returning_star_takes_shots_and_a_long_absent_one_frees_few():
    s = season()
    back, still_out = s.star_shots(MATE, {STAR: 0.0, MATE: 0.0}), s.star_shots(MATE, {STAR: 1.0, MATE: 0.0})
    assert back < -rm.SHOT_MIN
    assert 0 < still_out < abs(back)   # his rates already hold most of the games without him


def test_the_cut_outlasts_four_games():
    assert all(rm._step(rm.SHOT_FADE, k) > 0 and rm._step(rm.FADE, k) > 0 for k in range(1, 16))
    assert rm._step(rm.FADE, 16) == rm._step(rm.SHOT_FADE, 16) == 0
