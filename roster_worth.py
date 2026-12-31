"""What a roster is worth over the season's remaining weeks once the week's pickups are made (title_odds prices players with it, trade_board
both sides of an offer).

A bench player is worth little next to a waiver wire: most of what he adds, a pickup would have added. On 112 real team-weeks of 2026-27
a team lost ~57 points a week without its 11th-13th man, and under 10 once pickups filled in; until 2026-12-29 he was priced at the 57.
So a player's worth = the team's points after pickups with him, less the same without him (.claude/docs/lineup-optimizer.md
"Title values", research .horizon/title-bench-2026-12):
- a free agent counts for less than his projection (FREE_SHARE), added or streamed.
- a roster spot is held by a player or streamed: up to PICKUPS spots stay open and take the best free agents of each week. A player is
  worth holding only if he beats streaming his spot.
- who is held is chosen on the number that is priced, each week weighed by what a point there adds to my title chance (a playoff week
  ~10x a regular one). Chosen on plain points, an extra player could lower the title.
Only differences between two rosters mean anything here: the season model's own weekly strength (season_odds) is untouched."""
from __future__ import annotations

import copy
from concurrent.futures import ThreadPoolExecutor
from math import ceil

import numpy as np

from player_stats import AVAILABILITY, _lineup_chance

SUFFIX = '_projected'
PICKUPS = 3         # spots streamed at most, one pickup each a week (more fits real weeks worse, even with 5 claims)
# Measured on real weeks 2-9 of 2026-27 against the projection of each Monday (.horizon/title-bench-2026-12: fa_ratio.py, val_free.py):
FREE_SHARE = 0.9    # of his projection a free agent makes a game, against rostered players: .904 [.85,.97] (.916 / 1.014)
PICKUP_SHARE = 0.85   # after that, a week's pickups land .84 [.78,.90] of what they promise
POOL = 80           # best free agents the pickups choose from
WEIGH_STEP, WEIGH_SIMS = 60, 100_000   # model points moved to read a week's weight (20 at 40k sims misread a week 10-fold)
FLOOR = 0.001       # added to every week's weight: only breaks ties between weeks that decide nothing
NO_HOPE = 1e-4      # title chance added to every week's reading: a team that never wins weighs its weeks alike, not by one lucky simulation


class WeekPoints:
    """One week's lineup points for many rosters at once: each night the players rank by value and the one at rank r is in with
    _lineup_chance(r), as player_week_games does for the season view (seats=False). Equal to Week.team (test_roster_worth.py)."""

    def __init__(self, names, nights, slots):
        """nights: [(names best first, FPTS each adds that night if surely in the lineup)]."""
        self.names = list(names)
        self.at = {p: i for i, p in enumerate(self.names)}
        self.lineup = np.array([_lineup_chance(r, slots, AVAILABILITY) for r in range(len(self.names) + 1)])
        nobody, longest = len(self.names), max((len(ps) for ps, _ in nights), default=0)   # one row a night, filled up with nobody
        self.who = np.array([[self.at[p] for p in ps] + [nobody] * (longest - len(ps)) for ps, _ in nights], int).reshape(len(nights), longest)
        self.value = np.array([[*c] + [0.0] * (longest - len(c)) for _, c in nights], float).reshape(len(nights), longest)

    @classmethod
    def of(cls, week, names, share=None):
        """From a lineup_optimizer.Week set up for the season view (Week.use_rates(season=True), a week not under way).
        share {name: part of his projection that counts} (default all of it)."""
        stats, out, factor, nights = week.stats, week.injured - set(week.returning), week.points_factor(SUFFIX), {}
        for p in names:
            if p not in stats or p in out:
                continue
            score, fpts = stats[p].get(f'Z-SCORE{SUFFIX}') or 0, stats[p].get(f'FPTS{SUFFIX}') or 0.0
            for d in week.remaining.get(stats[p]['TEAM'], {}):
                plays = (week.returning[p].get(d, 0.0) if p in week.returning else 1.0) * week.avail_scale.get(p, {}).get(d, 1.0)
                if plays > 0:
                    f = factor.get(p, {}).get(d, 1.0)
                    nights.setdefault(d, []).append((-(score + (f - 1) * abs(score)), -score, p, plays * f * fpts * (share or {}).get(p, 1.0)))
        ranked = [sorted(v) for _, v in sorted(nights.items())]
        return cls(names, [([x[2] for x in v], [x[3] for x in v]) for v in ranked], len(week.league.slots))

    def mask(self, who):
        m = np.zeros(len(self.names) + 1, bool)   # the last is nobody
        m[[self.at[p] for p in who if p in self.at]] = True
        return m

    def points(self, masks):
        """[points] of each roster (rows of `masks`)."""
        m = np.atleast_2d(masks)[:, self.who]
        return (m * self.lineup[np.maximum(m.cumsum(2) - 1, 0)] * self.value).sum((1, 2))

    def add_gains(self, m):
        """[names] points gained by adding each to roster m: at rank r he plays with lineup[r] and pushes everyone below him down one."""
        k = m[self.who]
        r = k.cumsum(1)
        now = self.lineup[r]
        pushed = k * (self.lineup[np.maximum(r - 1, 0)] - now) * self.value
        gain = now * self.value - (pushed.sum(1, keepdims=True) - pushed.cumsum(1))
        return np.bincount(self.who.ravel(), gain.ravel(), len(self.names) + 1)[:-1]

    def pickups(self, m, pool, spots):
        """Points up to `spots` free agents add to roster m, the best one first (1.4 spots: the second one's at .4)."""
        m, pool, total = m.copy(), np.array(pool, int), 0.0
        for n in range(min(ceil(spots), len(pool))):
            gain = self.add_gains(m)[pool]
            i = int(gain.argmax())
            total += float(gain[i]) * min(spots - n, 1)
            m[pool[i]] = True
            pool = np.delete(pool, i)
        return total


class RosterWorth:
    def __init__(self, so, free):
        """so: a season_odds.SeasonOdds; free: the free agents, best first."""
        self.so, self.me, self.free = so, so.lg.my_team, list(free)[:POOL]
        self.weeks = [w for w in so.wk if w not in so.so_far]
        self.claims = min(so.lg.claims_per_week, PICKUPS)
        self.points, self._week, self._plan, self._il, self.weight = {}, {}, {}, {}, {}
        if not self.weeks:   # the final under way or played: no week left to price, every delta is {}
            return
        first = so.wk[self.weeks[0]]
        everyone = sorted({p for r in so.rosters.values() for p in r if p in first.stats} | set(self.free))
        share = dict.fromkeys(self.free, FREE_SHARE)
        fpts = lambda p: (first.stats[p].get(f'FPTS{SUFFIX}') or 0.0) * (first.avail or {}).get(p, (AVAILABILITY,))[0]  # noqa: E731
        self.value = {p: share.get(p, 1.0) * fpts(p) for p in everyone}
        self.points = {w: WeekPoints.of(so.wk[w], everyone, share) for w in self.weeks}
        self.weight = self._weights()

    def of(self, team, claims):
        """The same for another team: its own roster and title weights, and the pickups a week it is known to make (`claims`, a rate)."""
        other = copy.copy(self)
        other.me, other.claims, other._week, other._plan = team, min(claims, PICKUPS), {}, {}
        other.weight = other._weights()
        return other

    def _weights(self):
        """{week: what a point of mine there adds to my title chance, mean 1}."""
        i = self.so.ix[self.me]
        title = lambda w, d: self.so.run({w: {self.me: d}}, sims=WEIGH_SIMS)['title'][i]  # noqa: E731
        with ThreadPoolExecutor(max_workers=4) as pool:
            up, down = (list(pool.map(lambda w, d=d: title(w, d), self.weeks)) for d in (WEIGH_STEP, -WEIGH_STEP))
        g = np.maximum(np.subtract(up, down), 0.0) + NO_HOPE
        return dict(zip(self.weeks, (g / g.mean() + FLOOR) / (1 + FLOOR)))

    def _split(self, w, players):
        key = (w, tuple(players))
        if key not in self._il:
            self._il[key] = self.so.on_il(w, players)
        return self._il[key]

    def _after_pickups(self, w, il, active, gone):
        key = (w, frozenset(il), frozenset(active), gone)
        if key not in self._week:
            points, spots = self.points[w], min(self.claims, self.so.lg.roster_size - len(active))
            m = points.mask([*il, *active])
            self._week[key] = float(points.points(m)[0])
            if spots > 0:
                self._week[key] += PICKUP_SHARE * points.pickups(m, [points.at[p] for p in self.free if p not in gone], spots)
        return self._week[key]

    def plan(self, roster, gone=(), weeks=None, hints=()):
        """({week: points after pickups}, {spots streamed: who leaves, first to last}) for the best way to hold `roster` over `weeks`
        (default: all left). Who leaves is one order for the season, as season_odds.held: a manager does not cut a star for a
        two-game week. gone: free agents nobody can pick up (the ones being priced: with someone else otherwise). hints: more
        orders to start from, in that second shape."""
        roster = sorted(roster)
        gone, weeks = frozenset(self.free) & {*gone, *roster}, tuple(self.weeks if weeks is None else weeks)
        if not weeks:
            return {}, {}
        key = (tuple(roster), gone, weeks)
        if key in self._plan:
            return self._plan[key]
        size = self.so.lg.roster_size
        over = {w: max(len(self._split(w, roster)[1]) - size, 0) for w in weeks}
        ranked = len(set(over.values())) > 1   # some weeks fit more players: the order counts, not only who is in it
        depth = max(over.values())
        if depth and any(self._split(w, roster)[0] for w in weeks):
            depth += self.so.lg.il_slots   # one who leaves an IL spot may free no active one
        low = sorted(roster, key=lambda p: (self.value.get(p, 0.0), p))[:depth + 7]   # nobody better ever leaves

        def points(order, streamed):
            """{week: points}: `order` leaves, first to last, until the rest fit with `streamed` spots open."""
            out = {}
            for w in weeks:
                here = roster
                for p in order:
                    if len(self._split(w, here)[1]) <= size - streamed:
                        break
                    here = [q for q in here if q != p]
                out[w] = self._after_pickups(w, *self._split(w, here), gone)
            return out
        worth = lambda order, streamed: self._worth(points(order, streamed))  # noqa: E731

        def longer(order, n, streamed):
            """`order` with the names added that cost the least, one at a time, to n."""
            while len(order) < min(n, len(low)):
                at = range(len(order) + 1) if ranked else [len(order)]
                order = max((order[:i] + [p] + order[i:] for i in at for p in low if p not in order), key=lambda t: worth(t, streamed))
            return order

        def improved(order, streamed):
            """(worth, order) after swapping one name, or two places, until nothing helps."""
            have = worth(order, streamed)
            while True:
                tries = [order[:i] + [p] + order[i + 1:] for i in range(len(order)) for p in low if p not in order]
                if ranked:
                    tries += [[order[j] if k == i else order[i] if k == j else p for k, p in enumerate(order)]
                              for i in range(len(order)) for j in range(i)]
                top, new = max(((worth(t, streamed), t) for t in tries), key=lambda x: x[0], default=(have, order))
                if top <= have + 1e-6:
                    return have, order
                have, order = top, new
        best, leave, orders = None, [], {}
        for streamed in range(ceil(self.claims) + 1):
            starts = [longer(leave, depth + streamed, streamed)]
            starts += [longer([p for p in h[streamed] if p in roster][:depth + streamed], depth + streamed, streamed) for h in hints if streamed in h]
            have, leave = max((improved(o, streamed) for o in starts), key=lambda x: x[0])
            orders[streamed] = leave
            if best is None or have > best[0] + 1e-6:
                best = have, points(leave, streamed)
        self._plan[key] = best[1], orders
        return self._plan[key]

    def _worth(self, points):
        return sum(self.weight[w] * x for w, x in points.items())

    def deltas(self, roster, gone=(), weeks=None):
        """{week: {me: points `roster` adds over today's}} for SeasonOdds.run. What a smaller roster can do, a bigger one can too: the
        search is not exhaustive, so where it finds the smaller one more, that counts for both."""
        today = self.so.rosters[self.me]
        new = [p for p in roster if p not in today]
        base, orders = self.plan(today, set(gone) - set(today), weeks)
        hints = [{n: new + o for n, o in orders.items()}, orders] if new else ()
        now = self.plan(roster, gone, weeks, hints)[0]
        if not new:
            base = max(base, now, key=self._worth)
        elif set(today) <= set(roster):
            now = max(now, base, key=self._worth)
        else:   # a swap is worth no more than the add alone
            most = max(self.plan([*today, *new], gone, weeks, hints)[0], base, key=self._worth)
            now = min(now, most, key=self._worth)
        return {w: {self.me: now[w] - base[w]} for w in now}
