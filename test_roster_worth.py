from datetime import date, timedelta
from types import SimpleNamespace

import numpy as np

from player_stats import AVAILABILITY, player_week_games
from roster_worth import RosterWorth, WeekPoints

DAYS = [date(2027, 1, 4) + timedelta(days=i) for i in range(7)]


def _league(seed, n=22, size=8, slots=5, weeks=3):
    """A season model of random players: each on his own NBA team with his own nights, some out and coming back."""
    rng = np.random.default_rng(seed)
    names = [f'p{i:02d}' for i in range(n)]
    lg = SimpleNamespace(my_team='me', roster_size=size, il_slots=1, claims_per_week=3, slots=['UTIL'] * slots, daily_lineups=True,
                         is_points=True)
    stats = {p: {'TEAM': p, 'FPTS_projected': f, 'Z-SCORE_projected': (f - 25) / 8} for p, f in zip(names, rng.uniform(12, 45, n).round(1))}
    wk = {}
    for w in range(1, weeks + 1):
        remaining = {p: {d: .5 for d in DAYS if rng.random() < .5} for p in names}
        out = {names[int(rng.integers(8))]}
        wk[w] = SimpleNamespace(
            league=lg, stats=stats, remaining=remaining, injured=out, avail={}, returning={p: {d: .6 for d in DAYS[4:]} for p in out if rng.random() < .5},
            avail_scale={p: {d: rng.uniform(.6, 1.1) for d in DAYS} for p in names}, factor={p: {d: rng.uniform(.7, 1.3) for d in DAYS} for p in names[::3]})
        wk[w].points_factor = lambda suffix, week=wk[w]: week.factor
    weight = {1: .1, 2: .2, 3: 2.7}   # the last week decides the title
    so = SimpleNamespace(lg=lg, wk=wk, so_far={}, ix={'me': 0}, rosters={'me': names[:10]},
                         run=lambda d, sims: {'title': [sum(weight[w] * x['me'] for w, x in d.items())]})

    def on_il(w, players):
        il = [p for p in players if p in wk[w].injured and p not in wk[w].returning][:1]
        return il, [p for p in players if p not in il]
    so.on_il = on_il
    return so, names


def test_week_points_are_the_lineup_models():
    """roster_worth counts a week's points its own way, for speed: a change to the lineup model it misses would silently misprice
    every player."""
    for seed in range(5):
        so, names = _league(seed)
        week, effective = so.wk[1], {}
        player_week_games(names[:9], week.stats, week.remaining, week.league, '_projected', week.injured - set(week.returning),
                          availability=AVAILABILITY, variance=True, minutes_factor=week.factor, effective=effective,
                          play_chance=week.returning, avail_scale=week.avail_scale)
        points = WeekPoints.of(week, names)
        assert abs(points.points(points.mask(names[:9]))[0] - sum(week.stats[p]['FPTS_projected'] * g for p, g in effective.items())) < 1e-9


def test_prices_a_manager_could_really_get():
    """2026-12-29: adding a free agent and dropping nobody read -1.7 points of title (he can always just sit); then, in review, swapping
    out a man who already sat read +15 (14 held against a limit of 13), and a drop could raise the title. An add is worth 0 or more, a
    drop 0 or less, a swap no more than the add alone."""
    for seed in (1, 2):   # both broke all three rules at some point
        so, names = _league(seed)
        for mine in (names[:8], names[:10]):   # a full roster, and one with two too many
            so.rosters['me'] = mine
            worth = RosterWorth(so, names[10:])
            title = lambda roster, gone=(): so.run(worth.deltas(roster, gone), 0)['title'][0]
            assert all(title([q for q in mine if q != p]) < .1 for p in mine)   # .1: FLOOR's tie-break
            for p in names[10:13]:
                add = title(mine + [p], {p})
                assert add > -.1
                assert all(title([q for q in mine if q != d] + [p], {p}) < add + .1 for d in mine[::2])
