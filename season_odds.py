"""Season odds for a head-to-head points league (league_rules 'season_odds'): playoff and title chances for every team from where the season stands,
and what a trade does to them. The offer board (trade_board.py) ranks trades by it. Read-only.

Strength = the app's weekly model (lineup_optimizer.Week, today's rosters, no claims) x the team's real/model ratio, plus what
its expected pickups add (claim_planner.pickup_points: mine every claim, the others their own habits). The model assumes perfect lineups, so real scores
run a little under it and an inactive manager far under (leagues.md "Courtside playoffs"); the ratio (real FPTS per day over
the finished weeks, less what its pickups added, / model FPTS per day over the regular weeks left) is shrunk halfway to the
league median. A team holds only what the league allows (`held`): `roster.size` active spots plus the IL spots for
players out that week, so a returning player costs a bench spot (the week under way is the platform's own roster).
Each week is normal around that mean with the model's variance x NOISE_X^2, plus one per-season draw per team
(TEAM_SD of its rate: injuries, trades, form). Standings ties go to points for. Playoffs: the top `playoffs.teams` seeds,
best left against worst left each round (`playoffs.reseed`; else a fixed bracket), the top `playoffs.byes` seeds skipping
round 1; one round per playoff week, so teams + byes must be 2^rounds.

Long horizon, so a returning player is counted at every chance of playing (Week.returning drops games under
RETURN_MIN_CHANCE, right for one week's lineup, wrong here: it zeroed March returners in the playoff weeks). That constant is
lowered for the whole process: only run this in its own process (trade_board.py runs as a subprocess).
"""
from __future__ import annotations

import copy
from datetime import date

import numpy as np

from player_stats import AVAILABILITY

SHRINK, TEAM_SD, NOISE_X = 0.5, 0.05, 1.1
SIMS = 40_000


class Unsupported(Exception):
    pass


def _scoreboards(lg, last_week):
    """{week: [(abv, points or None), (abv, points or None)] per matchup} and {week: status} from Yahoo."""
    import pull_yahoo
    from fantasy_database import FantasyTeam
    abv = {str(t.platform_team_id): t.abv for t in FantasyTeam.select().where(FantasyTeam.league == lg.id) if t.platform_team_id}
    games, status = {}, {}
    for wk in range(1, last_week + 1):
        rows = []
        for m in pull_yahoo.parse_scoreboard(pull_yahoo.fetch(f'league/nba.l.{lg.platform_league_id}/scoreboard;week={wk}')):
            status[wk] = m['status']
            pair = []
            for tid, pts in m['teams']:
                if tid not in abv:
                    raise Unsupported(f'Yahoo team {tid} has no team here (pull_yahoo.py sync)')
                pair.append((abv[tid], pts))
            rows.append(pair)
        games[wk] = rows
    return games, status


class SeasonOdds:
    def __init__(self, lg, log=print):
        import lineup_optimizer as lo
        from claim_planner import claim_value, pickup_points
        from fantasy_database import FantasyTeam
        if lg.missing('season_odds'):
            raise Unsupported(lg.missing('season_odds'))
        lo.RETURN_MIN_CHANCE = 0.0   # see the module note: this process only
        self.lg = lg
        self.weeks = {w['week']: w for w in lg.weeks()}
        po = lg.playoffs
        self.first_po, self.n_po, self.byes, self.reseed = po['first_week'], po['teams'], po['byes'], po['reseed']
        self.po_weeks = [w for w in sorted(self.weeks) if w >= self.first_po]
        if 2 ** len(self.po_weeks) != self.n_po + self.byes:
            raise Unsupported(f'{self.n_po} playoff teams and {self.byes} byes do not fit {len(self.po_weeks)} playoff weeks (League settings)')
        self.teams = sorted(t.abv for t in FantasyTeam.select().where(FantasyTeam.league == lg.id) if t.eliminated_stage is None)
        self.ix = {t: i for i, t in enumerate(self.teams)}
        n = len(self.teams)
        games, status = _scoreboards(lg, self.first_po - 1)
        done = [w for w in games if status.get(w) == 'postevent']
        live = [w for w in games if status.get(w) == 'midevent']
        self.future = [w for w in games if w not in done]
        self.matchups = {w: [(self.ix[a[0]], self.ix[b[0]]) for a, b in games[w]] for w in self.future}
        self.W, self.PF = np.zeros(n), np.zeros(n)
        per_day = {t: [] for t in self.teams}
        for w in done:
            for (a, pa), (b, pb) in games[w]:
                self.W[self.ix[a]] += pa > pb
                self.W[self.ix[b]] += pb > pa
                self.PF[self.ix[a]] += pa
                self.PF[self.ix[b]] += pb
                per_day[a].append(pa / self.weeks[w]['days'])
                per_day[b].append(pb / self.weeks[w]['days'])
        self.so_far = {w: {t: p or 0.0 for pair in games[w] for t, p in pair} for w in live}
        # the app's model for every week left, playoffs included
        self.wk = {}
        today = date.today()
        import availability   # each player's own games-played rate and back-to-back rest, not the flat 0.86 (owner 2026-12-08)
        avail = availability.rates(today, lo.AVAILABILITY, lg)
        b2b = availability.second_nights(availability.team_days(date.fromisoformat(self.weeks[min(self.weeks)]['start'])))
        for w in self.future + self.po_weeks:
            info = self.weeks[w]
            week = lo.Week(lg, date.fromisoformat(info['start']), date.fromisoformat(info['end']))
            if date.fromisoformat(info['start']) > today:
                week.doubtful = {}   # a day-to-day tag says nothing about a later week
            week.use_rates(avail, b2b, season=True)
            self.wk[w] = week
            log(f'  model week {w}')
        self.rosters = {t.abv: lo._roster(t) for t in FantasyTeam.select().where(FantasyTeam.league == lg.id)}
        self.canon = {t.abv: t.platform_team_id or False for t in FantasyTeam.select().where(FantasyTeam.league == lg.id)}
        self._cache, self._bench = {}, {}
        self.mw = {w: {t: self.team_week(w, t, self.rosters[t]) for t in self.teams} for w in self.wk}
        reg = [w for w in self.future if w not in live] or self.future
        model_day = {t: np.mean([self.mw[w][t][0] / self.weeks[w]['days'] for w in reg]) for t in self.teams}
        # the finished weeks' scores include what their pickups added: take it out, or the pickups added below count twice
        past = {t.abv: (t.season_adds or 0) - (0 if t.adds_week in done else t.adds_used or 0)   # not this week's
                for t in FantasyTeam.select().where(FantasyTeam.league == lg.id)}
        days = max(sum(self.weeks[w]['days'] for w in done), 1)
        raw = np.array([(np.mean(per_day[t]) - past[t] * claim_value(lg, t) / days) / model_day[t]
                        if per_day[t] and model_day[t] else 1.0 for t in self.teams])
        med = float(np.median(raw))
        self.ratio = med + SHRINK * (raw - med)
        self.raw_ratio = raw
        self.pickups = {w: {t: pickup_points(lg, t, date.fromisoformat(self.weeks[w]['start']),
                                             date.fromisoformat(self.weeks[w]['end']), today)
                            for t in self.teams} for w in self.wk}

    def bench(self, players, depth, weeks):
        """The first `depth` of `players` to sit when the roster is too big: each time the one whose loss costs the fewest
        FPTS over `weeks`, those in which someone has to sit. Not projection x availability (2026-12-26): a player whose
        games collide with his teammates' adds less than one on quiet nights, and keeping him could cost 40 points a
        week. Not every week left either: the weeks a long absentee is out would count him as worthless."""
        key = tuple(sorted(players))
        order = self._bench.setdefault((key, weeks), [])
        weeks = [self.wk[w] for w in weeks]
        rest = [p for p in key if p not in order]
        total = lambda who: sum(week.team(who, '_projected', canon=False).totals['FPTS'][0] for week in weeks)  # noqa: E731
        while len(order) < depth and rest:
            sit = max(rest, key=lambda c: total([p for p in rest if p != c]))
            rest.remove(sit)
            order.append(sit)
        return order[:depth]

    def on_il(self, w, players):
        """(`players` in the league's IL spots in week w: out all week, best first; the others, best first)."""
        week = self.wk[w]
        worth = lambda p: (week.stats.get(p, {}).get('FPTS_projected') or 0.0) * (week.avail or {}).get(p, (AVAILABILITY,))[0]  # noqa: E731
        out = lambda p: p in week.injured and max(week.returning.get(p, {}).values(), default=0.0) < 0.5  # noqa: E731
        il, hurt, rest = self.lg.il_slots, [], []
        for p in sorted(players, key=lambda p: (-worth(p), p)):
            if il and out(p):
                il -= 1
                hurt.append(p)
            else:
                rest.append(p)
        return hurt, rest

    def held(self, w, players, size):
        """`players` cut to what a team can hold in week w: `size` active spots, plus the league's IL spots for players
        out all week (no return chance of 0.5 or better). Who sits is one order for the season (`bench`), not week by
        week: a manager does not cut a star for a two-game week. Without the limit every IL returner was extra depth
        (2026-12-22: 16-man teams, so 2-for-1 trades and streaming spots read far too low)."""
        hurt, keep = self.on_il(w, players)
        over = len(keep) - max(size, 0)
        if over > 0:   # IL takes at most il_slots of the order's names, so this depth always holds `over` of `keep`
            tight = tuple(v for v in self.wk if v not in self.so_far and len(self.on_il(v, players)[1]) > size)
            sit = [p for p in self.bench(players, over + self.lg.il_slots, tight) if p in keep][:over]
            keep = [p for p in keep if p not in sit]
        return hurt + keep

    def team_week(self, w, abv, players, free=0):
        """[mean, variance] of a roster's model FPTS in week w (the played part of a week under way is the platform's).
        `free`: active spots kept empty (a trade's freed spots, streamed: trade_deltas)."""
        key = (w, abv, tuple(sorted(players)), free)
        if key not in self._cache:
            canon = self.canon.get(abv, False) if sorted(players) == sorted(self.rosters.get(abv, [])) else False
            if w not in self.so_far:
                players = self.held(w, players, self.lg.roster_size - free)
            self._cache[key] = list(self.wk[w].team(players, '_projected', canon=canon).totals['FPTS'])
        return self._cache[key]

    def run(self, deltas=None, sims=SIMS, seed=1):
        """deltas: {week: {abv: model FPTS added}}. -> {'playoff': [n], 'title': [n]} shares per team (self.teams order)."""
        mw = self.mw
        if deltas:
            mw = copy.deepcopy(self.mw)
            for w, row in deltas.items():
                for t, d in row.items():
                    if w in mw:
                        mw[w][t][0] += d
        n = len(self.teams)
        rng = np.random.default_rng(seed)
        rows = np.arange(sims)
        eff = 1 + rng.normal(0, TEAM_SD, (sims, n))
        r = self.ratio

        def score(w, who):
            mean = np.array([mw[w][t][0] for t in self.teams])
            sd = np.sqrt([max(mw[w][t][1], 0.0) for t in self.teams]) * NOISE_X
            picked = np.array([self.pickups[w][t] for t in self.teams])   # actual FPTS already: no ratio on them
            if w in self.so_far:   # the played part is real; only the rest is projected
                done = np.array([self.so_far[w][t] for t in self.teams])
                rem = np.maximum(mean - done, 0.0)
                mu = done[who] + rem[who] * r[who] * eff[rows, who] + picked[who]
                s = sd[who] * np.sqrt(np.clip(rem[who] / np.maximum(mean[who], 1e-9), 0, 1))
            else:
                mu, s = mean[who] * r[who] * eff[rows, who] + picked[who], sd[who]
            return mu + rng.normal(0, 1, sims) * s

        wins, pf = np.tile(self.W, (sims, 1)), np.tile(self.PF, (sims, 1))
        for w in self.future:
            for i, j in self.matchups[w]:
                a, b = np.full(sims, i), np.full(sims, j)
                sa, sb = score(w, a), score(w, b)
                wins[:, i] += sa > sb
                wins[:, j] += sb > sa
                pf[:, i] += sa
                pf[:, j] += sb
        order = np.argsort(-(wins * 1e7 + pf), axis=1)   # seed -> team
        seed_of = np.argsort(order, axis=1)
        # seeds from n_po up are empty places: whoever meets one (the top seeds) has the bye
        alive = np.tile(np.arange(self.n_po + self.byes), (sims, 1))
        for w in self.po_weeks:
            alive = np.sort(alive, axis=1) if self.reseed else alive   # fixed: winners keep their place in the bracket
            k = alive.shape[1] // 2
            nxt = []
            for p in range(k):
                sa_, sb_ = alive[:, p], alive[:, 2 * k - 1 - p]
                xa, xb = score(w, order[rows, sa_]), score(w, order[rows, np.minimum(sb_, self.n_po - 1)])
                nxt.append(np.where((xa > xb) | (sb_ >= self.n_po), sa_, sb_))
            alive = np.stack(nxt, axis=1)
        champ = order[rows, alive[:, 0]]
        return {'playoff': (seed_of < self.n_po).mean(axis=0), 'title': np.bincount(champ, minlength=n) / sims}

    def trade_deltas(self, me, partner, give, get, cut=(), spot_value=0.0):
        """{week: {abv: delta}} for a trade: both rosters re-projected, each cut to what it can hold (`held`). For each roster
        spot I gain I do whichever is worth more that week: fill it with the next player the limit left out, or keep it empty
        and stream it (`spot_value` model FPTS per 7 days, from the trade finder)."""
        mine = [p for p in self.rosters[me] if p not in give] + list(get)
        theirs = [p for p in self.rosters[partner] if p not in get and p not in cut] + list(give)
        spots = max(len(give) - len(get), 0)   # taking more players costs spots through the limit, not through spot_value
        out = {}
        for w in self.wk:
            if w in self.so_far:   # a trade lands after the week under way (and its played part is real)
                continue
            filled = self.team_week(w, me, mine)[0]
            streamed = self.team_week(w, me, mine, free=spots)[0] + spots * spot_value * self.weeks[w]['days'] / 7
            a = max(filled, streamed) - self.mw[w][me][0]
            b = self.team_week(w, partner, theirs)[0] - self.mw[w][partner][0]
            out[w] = {me: a, partner: b}
        return out
