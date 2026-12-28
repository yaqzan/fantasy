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


def test_the_cut_fades_smoothly_and_outlasts_four_games():
    steps = [rm.fade(k) / rm.fade(k + 1) for k in range(1, 60)]
    assert rm.fade(1) == 1 and max(steps) - min(steps) < 1e-9   # no step at any game


def test_a_starter_out_next_game_still_starts_the_nights_he_is_back():
    """The five starters are the ones likely to play the next game; he used to read as a bench player on every night after it."""
    s = rm.Season.__new__(rm.Season)
    s.m = rm.load_model()
    s.out_min, s.xbar, s.K = 5.0, np.zeros(2), 5
    minutes = {1: 34.0, 2: 32.0, 3: 30.0, 4: 28.0, 5: 26.0, 6: 14.0, 7: 12.0}
    nights = [date(2026, 12, 1), date(2026, 12, 3)]
    s.members_now, s.H, s.schedule = lambda t: set(minutes), minutes.get, lambda t: nights
    s.p_out = lambda p, t, d, k, ctx: (1.0 if k == 1 else 0.1) if p == 1 else 0.05
    s._alloc = lambda ids, h, w, j, t: (np.zeros(len(ids)), np.zeros(len(ids)))
    s.embedded = lambda p, t, wt: (np.zeros(2), 1.0 if minutes[p] > 20 else 0.0, {})
    s.pairs, s.psw, s.names, s._shot_ctx = {}, {}, {}, {p: None for p in minutes}
    s.hist, s.seqs, s.played_today = {p: [('AAA', date(2026, 11, 28 if p != 1 else 26))] for p in minutes}, {'AAA': [date(2026, 11, 26), date(2026, 11, 28)]}, set()
    night = s.scenario('AAA', nights[1], 2, {'today': date(2026, 11, 30)})
    assert [p for p in minutes if night[p]['starter']] == [1, 2, 3, 4, 5, 6]   # nobody else's label moves
