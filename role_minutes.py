"""Role-aware minutes: who is available each game, and who inherits an absent teammate's minutes.

NBA-wide (no league specifics). Built from this season's game logs (game_lines), last season's totals (player_seasons)
and the rosters (players.team); fit offline on 2014-15..2025-26 logs (.horizon/role-minutes, role_minutes_model.json;
findings in .claude/docs/rotation.md "Role-aware minutes").

Model, per player i in a game he plays (minutes normalised to 240 team minutes):
    minutes = H + b0 + bH*H + bS*starter + sum_c coef_c(starter) * (X_c - Xemb_c)/10 + sum_j delta_ij * (o_j - w_ij)
  H        his recency-weighted minutes (half-life 10 games, last season's mpg worth 5 games)
  X_c      absent teammates' minutes reaching him through channel c: 'role' (shared out over the players who play,
           weighted by their minutes x stat-profile similarity to the absent player) and 'equal' (equal shares)
  Xemb_c   the same channel's weighted mean over his own past games: what his numbers already contain (dF idea)
  delta_ij learned on/off pair effect (j out -> i), an online ridge on the residual this season; w_ij = the share of
           his recent games j was out. Empirical pairs take over from the similarity prior as games come in.
Future nights: each teammate's chance of being out (o_j -> P_j(d)) from tonight's NBA sheet, ESPN return dates
(injury_reports), Yahoo status and the game-log absence tables (P(out k team games ahead | streak)).

Consumers: `factors()` (per-day minutes multiplier for the optimizer / week plan / player_week_games), `tonight()`
(the live Opp column, nba_rotation).
Everything degrades to "no change" (factor 1.0, delta 0) when a player or team has no data.
"""
import json
import math
import threading
import time
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np

from injury_reports import GTD_MIN_MISSED, GTD_PLAYS, gtd_word

MODEL_PATH = Path(__file__).parent / 'role_minutes_model.json'
NBA_TO_TEAMS_ABV = {'BKN': 'BRK', 'CHA': 'CHO', 'PHX': 'PHO'}
DAY_TO_DAY_CHANCE = {'P': 0.9, 'Q': 0.5, 'DTD': 0.5, 'GTD': 0.5, 'D': 0.2}   # Yahoo status -> chance he plays (optimizer's table)
OUT_STATUSES = ('O', 'INJ', 'OFS')
OUT_FLOOR = 0.9          # Yahoo O/INJ with no usable date: at least this likely out next game
# Return-date slip: P(back by stated + x days) for a "long" ESPN estimate, one curve for everyone (owner 2027-01-02). MEASURED
# on the 2026-27 snapshots (Kaplan-Meier, not-back-yet censored): 1 in 4 is back by the date, half ~12 days after it, and
# 3 in 4 seven weeks after. The assumed curve before it (.40 / .75 / .95) was far too quick. rotation.md "Return dates"
SLIP = [(-4, 0.09), (-1, 0.12), (0, 0.23), (3, 0.35), (7, 0.44), (14, 0.52), (28, 0.60), (50, 0.76)]
SHORT_FLOOR = 0.85       # a "short" ESPN date (placeholder): out at least this likely before it
WT = '_projected'        # the one stats choice factors() serves (MIN_projected)
WEEK = '_week'           # ... on the week clock: MIN_week (inseason.week_minutes) + the delta against that clock's context
FACTOR_MIN, FACTOR_MAX = 0.5, 2.0
DELTA_CAP = 15.0         # minutes, either way
MAX_MIN = 44.0
# A night with no lineup sheet, k team games ahead (rotation.md "Forecast nights"): his own recent minutes count FORM_SHARE x fade(k),
# the teammates' part TEAM_SHARE at any distance (scored to game 30). fade halves every FADE_HALF games; the star shots use it too.
FORM_SHARE, TEAM_SHARE, FADE_HALF = 1.21, 0.48, 8.0
# Back from missing 2+ games he plays less than usual at first (rotation.md "Return ramp"): share of his minutes lost = RAMP x
# sqrt(games missed - 1), fading over RAMP_GAMES games back. With the lineup posted: only players of RAMP_POSTED_MIN+ minutes.
RAMP, RAMP_GAMES, RAMP_POSTED_MIN = 0.8 / 30, 3.0, 25.0
# Star shots (rotation.md "Star shots"): per 10 shots a game his star teammates leave him against what his rates already contain,
# each per-minute stat moves by SHOT_RATES (fit 2019-24, held out 2024-26; AST fit .084, .07 is as good there). REB, STL, BLK and fouls do not move.
SHOT_RATES = {'FGA': .087, 'FGM': .073, 'PTS': .078, 'AST': .07, 'TOV': .108, 'FTA': .131, 'FTM': .136, 'FG3M': .033}
SHOT_PRIOR = 14.0        # games his preseason line is worth in his rates, at 1 + n / inseason.TAU
SHOT_MIN = 2.0           # shots: a smaller change is left alone. A lift (a star out) is served only once tonight's sheet is posted: on
                         # forecast nights it made 2026-27 worse, a cut (a star back) made it better
SHOT_GAMES, SHOT_MPG = 5, 15.0   # the players it was fit on

_lock = threading.Lock()
_cache = {'key': None, 'seasons': {}}


def fade(k):
    """The share of an adjustment still served for the team's k-th game from today: 1 for the next one, halving every FADE_HALF."""
    return 2.0 ** (-(k - 1) / FADE_HALF)


def return_ramp(missed, back=0.0):
    """Share of his minutes a player gives up after `missed` games out, `back` (expected) games since."""
    return RAMP * math.sqrt(missed - 1) * math.exp(-back / RAMP_GAMES) if missed >= 2 else 0.0


def load_model():
    return json.load(open(MODEL_PATH))


def _slip_cdf(x):
    """P(back within x days of the stated return date), piecewise linear through SLIP."""
    pts = SLIP
    if x <= pts[0][0]:
        return pts[0][1] * max(0.0, 1 + (x - pts[0][0]) / 7)
    for (x0, p0), (x1, p1) in zip(pts, pts[1:]):
        if x <= x1:
            return p0 + (p1 - p0) * (x - x0) / (x1 - x0)
    return min(0.99, pts[-1][1] + (x - pts[-1][0]) * 0.002)


class Season:
    """This season's walk: every player's H, embedded context, pair effects, streaks; then scenarios for future days."""

    def __init__(self, model=None, today=None, depth=True):
        from fantasy_database import GameLine, Player, PlayerSeason, Team
        from projections import season_label
        self.m = model or load_model()
        w = self.m['walk']
        self.lam = 0.5 ** (1 / w['half_life_games']); self.K = w['prior_games']; self.out_min = w['out_min']
        self.tau = w['tau']; self.pw = np.array(w['profile_weights']); self.shrink = w['profile_shrink_min']
        self.prof_keys = w['profile']
        self.today = today or date.today()
        season = season_label(self.today)
        prev = f'{int(season[:4]) - 1}-{season[2:4]}'
        abv_of_full = {}
        teams_abv = {v: k for k, v in NBA_TO_TEAMS_ABV.items()}
        for t in Team.select():
            if t.abv:
                abv_of_full[t.name] = teams_abv.get(t.abv, t.abv)
        abv_of_full['LA Clippers'] = abv_of_full.get('Los Angeles Clippers', 'LAC')
        abv_of_full['LA Lakers'] = abv_of_full.get('Los Angeles Lakers', 'LAL')
        self.abv_of_full = abv_of_full
        self.full_of_abv = {v: k for k, v in abv_of_full.items() if not k.startswith('LA ')}
        self.names, self.roster, self.injury = {}, {}, {}
        for p in Player.select(Player.id, Player.name, Player.team, Player.injury_status):
            self.names[p.id] = p.name
            if p.team:
                self.roster[p.id] = abv_of_full.get(p.team)
            if p.injury_status:
                self.injury[p.id] = p.injury_status
        # last season: mpg prior, half-weight stat totals for the profile, z scaling
        self.prior, prev_tot, last = {}, {}, {}
        rates = []
        for r in PlayerSeason.select().where(PlayerSeason.season == prev):
            if not r.min:
                continue
            tot = np.array([r.min] + [float(getattr(r, k) or 0) for k in self.prof_keys])
            prev_tot[r.player_id] = prev_tot.get(r.player_id, 0) + tot * 0.5
            if r.gp:
                a = last.get(r.player_id, (0, 0.0, 0.0))
                last[r.player_id] = (a[0] + r.gp, a[1] + r.min, a[2] + (r.fga or 0))
            if r.gp and r.gp >= w['prior_min_gp']:
                self.prior[r.player_id] = r.min / r.gp
            if r.min >= 500:
                rates.append(tot[1:] / r.min * 36)
        rates = np.array(rates) if rates else np.ones((2, len(self.prof_keys)))
        self.mu, self.sd = rates.mean(0), rates.std(0) + 1e-9
        self.prev_tot = prev_tot
        self.last_shots = {p: (m / gp, fga / gp) for p, (gp, m, fga) in last.items() if gp >= 10}   # last season's (MPG, FGA)
        # this season's lines -> team-games
        lines = defaultdict(dict)       # (team, date) -> {pid: (min_norm, statvec)}
        for r in GameLine.select().where((GameLine.season == season) & (GameLine.game_date < self.today)):
            if (r.min or 0) <= 0 or not r.team:
                continue
            lines[(r.team, r.game_date)][r.player_id] = (float(r.min), np.array([float(r.min)] + [float(getattr(r, k) or 0) for k in self.prof_keys]))
        for key, g in lines.items():
            tot = sum(v[0] for v in g.values())
            if tot >= 236:
                for p in g:
                    g[p] = (g[p][0] * 240.0 / tot, g[p][1])
        self.lines = lines
        # played today already (a final is in): the walk stops at yesterday, but his absence is over (p_out)
        self.played_today = {r.player_id for r in GameLine.select(GameLine.player_id).where(
            (GameLine.season == season) & (GameLine.game_date == self.today) & (GameLine.min > 0))}
        self.key = (len(lines), max((d for _, d in lines), default=None))
        self.depth_on = depth
        try:
            import depth_charts
            self.depth = depth_charts.latest(self.today) if depth else {}
        except Exception as e:
            print(f'role_minutes depth: {e}')
            self.depth = {}
        self._shot_ctx, self._profiles, self._embedded = {}, None, {}   # answers fixed once the walk is done (None: still walking)
        self.line_min = self._line_minutes(season)
        self._walk()
        self._profiles = {}

    @staticmethod
    def _line_minutes(season):
        """{pid: minutes a game of his preseason line}, the prior his projected rates start from."""
        from preseason import adjust, preseason_totals
        from projections import player_lines
        pre = preseason_totals(season)
        return {p: adjust(line, pre.get(p))['min'] for p, line in player_lines(season).items()}

    # ---------------------------------------------------------------- walk
    def _prof(self, p):
        if self._profiles is None:
            return self._profile(p)
        if p not in self._profiles:
            self._profiles[p] = self._profile(p)
        return self._profiles[p]

    def _profile(self, p):
        tot = self.cum.get(p, 0) + self.prev_tot.get(p, 0)
        if isinstance(tot, int) or tot[0] <= 0:
            return np.zeros(len(self.prof_keys))
        m = tot[0]
        return (tot[1:] / m * 36 - self.mu) / self.sd * (m / (m + self.shrink))

    def H(self, p):
        pr = self.prior.get(p)
        if pr is not None:
            return (self.K * pr + self.Sm[p]) / (self.K + self.Sw[p])
        return self.Sm[p] / self.Sw[p] if self.ng[p] >= 3 else None

    def _alloc(self, pool_ids, pool_h, pool_w, j, team=None):
        """(role shares, equal shares) of j's minutes over the pool (j excluded); pool_w = chance each plays. The role
        weight of the first pool player listed behind j on ESPN's depth chart (any position j is listed at) is
        multiplied by 1 + depth_boost."""
        pj = self._prof(j)
        P = np.array([self._prof(p) for p in pool_ids])
        D = ((P - pj) ** 2 * self.pw).sum(1)
        keep = np.array([p != j for p in pool_ids], float) * pool_w
        w1 = np.maximum(pool_h, 1.0) * np.exp(-(D - D.min()) / self.tau) * keep
        boost = self.m.get('depth_boost', 0.0) if self.depth_on else 0.0
        if boost and team in self.depth:
            pos_of = {p: i for i, p in enumerate(pool_ids)}
            for lst in self.depth[team].values():
                if j in lst:
                    nxt = next((pos_of[q] for q in lst[lst.index(j) + 1:] if q in pos_of and keep[pos_of[q]] > 0), None)
                    if nxt is not None:
                        w1[nxt] *= 1 + boost
        w2 = keep.copy()
        s1, s2 = w1.sum(), w2.sum()
        return (w1 / s1 if s1 > 0 else w1), (w2 / s2 if s2 > 0 else w2)

    def _members(self):
        """(team, date) -> member pids: stints from the log, opening night on for a player still on that team's roster
        who has played for no one else, through today for a player still on the roster."""
        seqs = defaultdict(list)
        for (t, d) in self.lines:
            seqs[t].append(d)
        for t in seqs:
            seqs[t].sort()
        stints = defaultdict(list)
        for (t, d) in sorted(self.lines, key=lambda k: k[1]):
            for p in self.lines[(t, d)]:
                s = stints[p]
                if s and s[-1][0] == t:
                    s[-1][2] = d
                else:
                    s.append([t, d, d])
        mem = defaultdict(set)
        for p, s in stints.items():
            for k, (t, a, b) in enumerate(s):
                dates = seqs[t]
                lo, hi = dates.index(a), dates.index(b)
                if k == 0 and len(s) == 1 and self.roster.get(p) == t:
                    lo = 0
                if k == len(s) - 1 and self.roster.get(p) == t:
                    hi = len(dates) - 1
                for d in dates[lo:hi + 1]:
                    mem[(t, d)].add(p)
        for p, t in self.roster.items():   # on a roster, no game yet (out since opening night)
            if p not in stints and t in seqs and p in self.prior:
                for d in seqs[t]:
                    mem[(t, d)].add(p)
        self.seqs = seqs
        return mem

    def _walk(self):
        kp = self.m['pair_kp']; xbar = self.m['xbar']
        self.xbar = np.array([xbar['role'], xbar['equal']])
        self.Sm, self.Sw, self.ng = defaultdict(float), defaultdict(float), defaultdict(int)
        self.SX = defaultdict(lambda: np.zeros(2))
        self.cum = {}
        self.hist = defaultdict(list)     # pid -> [(team, date, X(2), starter, frozenset out j)] played games
        self.pairs = defaultdict(dict)    # (team, i) -> {j: [num, den, so]}
        self.psw = defaultdict(float)     # (team, i) -> decayed games (pair weights)
        self.streak = defaultdict(int)    # (team, p) -> team games missed in a row
        self.last_team = {}
        self.absent = {}                  # (team, date) -> {member who did not play: his H then} (surges())
        mem = self._members()
        self.members_last = {t: mem[(t, d[-1])] for t, d in self.seqs.items() if d}
        for t, d in sorted(((t, d) for (t, d) in self.lines), key=lambda k: (k[1], k[0])):
            g = self.lines[(t, d)]
            M = mem[(t, d)]
            A = [p for p in M if p in g]
            if not A:
                continue
            HA = np.array([self.H(p) if self.H(p) is not None else 8.0 for p in A])
            X = np.zeros((len(A), 2)); outsets = [set() for _ in A]
            top5 = set(np.array(A)[np.argsort(-HA)[:5]])
            absent = self.absent[(t, d)] = {}
            for j in M:
                if j in g:
                    continue
                h = self.H(j)
                if h is None or h < self.out_min:
                    continue
                absent[j] = h
                a1, a2 = self._alloc(A, HA, np.ones(len(A)), j, t)
                X[:, 0] += h * a1; X[:, 1] += h * a2
                for i in np.nonzero(h * a1 >= self.m['walk']['pair_min_alloc'])[0]:
                    outsets[i].add(j)
            for k, p in enumerate(A):
                y = g[p][0]
                Hp = self.H(p)
                st = p in top5
                if Hp is not None and Hp >= 8:
                    keff = self.K if p in self.prior else 0.0
                    emb = (keff * self.xbar + self.SX[p]) / (keff + self.Sw[p]) if keff + self.Sw[p] > 0 else self.xbar
                    lin = Hp + self._lin(Hp, st, (X[k] - emb) / 10)
                    self._pair_update((t, p), outsets[k], y - lin, kp)
                else:
                    self._pair_update((t, p), outsets[k], None, kp)
                self.hist[p].append((t, d, X[k].copy(), st, frozenset(outsets[k])))
            for k, p in enumerate(A):
                y, vec = g[p]
                self.Sm[p] = self.lam * self.Sm[p] + y; self.Sw[p] = self.lam * self.Sw[p] + 1
                self.SX[p] = self.lam * self.SX[p] + X[k]; self.ng[p] += 1
                self.cum[p] = self.cum.get(p, 0) + vec
                self.last_team[p] = t
            for p in M:
                self.streak[(t, p)] = 0 if p in g else self.streak[(t, p)] + 1

    def _lin(self, H, st, dx, c=None):
        c = c or self.m['coef']
        if st:
            return c['b0'] + c['H'] * H + c['starter'] + c['role_starter'] * dx[0] + c['equal_starter'] * dx[1]
        return c['b0'] + c['H'] * H + c['role_bench'] * dx[0] + c['equal_bench'] * dx[1]

    def _pair_update(self, key, out_now, r, kp):
        s = self.pairs[key]
        for j in out_now:
            s.setdefault(j, [0.0, 0.0, 0.0])
        den_w = self.K + self.psw[key]
        for j, v in s.items():
            o = 1.0 if j in out_now else 0.0
            z = o - v[2] / den_w
            if r is not None:
                v[0] += r * z; v[1] += z * z
            v[2] = self.lam * v[2] + o
        self.psw[key] = self.lam * self.psw[key] + 1

    # ---------------------------------------------------------------- embedded context per weighting
    def _weights(self, p, weighting):
        """(prior weight, per-game weights oldest first) of his played games this season."""
        n = len(self.hist.get(p, ()))
        if weighting == 'H':
            return (self.K if p in self.prior else 0.0), self.lam ** np.arange(n - 1, -1, -1)
        if weighting == '_projected':   # THE projection's minutes weights, the one shared definition (inseason.py)
            from inseason import minutes_weights
            k, w = minutes_weights(n)
            return float(k), w
        if weighting == WEEK:          # the week clock factors() serves (inseason.week_minutes_weights)
            from inseason import week_minutes_weights
            k, w = week_minutes_weights(n)
            return float(k), w
        if weighting in ('_5', '_10'):
            w = np.zeros(n); w[max(0, n - int(weighting[1:])):] = 1.0
            return 0.0, w
        if weighting == '':
            return 0.0, np.ones(n)
        return 1.0, np.zeros(n)   # '_proj': the preseason line, typical context

    def embedded(self, p, team, weighting):
        """(Xemb(2), starter share, {j: share of his games j was out}) under `weighting`, over his games for `team`."""
        key = (p, team, weighting)
        if key not in self._embedded:
            self._embedded[key] = self._embed(p, team, weighting)
        return self._embedded[key]

    def _embed(self, p, team, weighting):
        h = [x for x in self.hist.get(p, ()) if x[0] == team]
        k0, w = self._weights(p, weighting)
        w = w[-len(h):] if h else np.zeros(0)
        tot = k0 + w.sum()
        if tot <= 0:
            return self.xbar.copy(), 0.0, {}
        # the prior's context: a typical night (xbar). Not his first games' context: on U's weights that baked one debut
        # night into a 64-game prior (Max Strus -12 min a game) and scored worse on the 2023-26 walk (rotation.md)
        x0 = self.xbar
        X = (k0 * x0 + sum(wi * x[2] for wi, x in zip(w, h))) / tot
        # starter share over his games only (a prior has no starter history): None = no games, no change
        st = sum(wi * x[3] for wi, x in zip(w, h)) / w.sum() if w.sum() > 0 else None
        share = defaultdict(float)
        for wi, x in zip(w, h):
            for j in x[4]:
                share[j] += wi / tot
        return X, st, share

    def delta_pair(self, team, i, j):
        v = self.pairs.get((team, i), {}).get(j)
        return v[0] / (v[1] + self.m['pair_kp']) if v else 0.0

    # ---------------------------------------------------------------- star shots
    def _star_shots(self, j):
        """Teammate j's shots a game that move the others' rates: none up to 8 FGA, all from 16, 20+ MPG only."""
        n = self.ng[j]
        if n >= 5:
            tot = self.cum[j]
            mpg, fga = tot[0] / n, tot[1 + self.prof_keys.index('fga')] / n
        else:
            mpg, fga = self.last_shots.get(j, (0.0, 0.0))
        return fga * min(max((fga - 8) / 8, 0.0), 1.0) if mpg >= 20 else 0.0

    def _shot_context(self, p):
        """(share of his rates that are this season's games, {star: share of them he played beside p}) on the projection's rate
        weights (inseason.rate_weights x minutes, old-team games down). The preseason part assumes nothing. None: too few games."""
        if p not in self._shot_ctx:
            from inseason import OLD_TEAM_RATE, TAU, rate_weights
            h, ctx = self.hist.get(p, ()), None
            n = len(h)
            if n >= SHOT_GAMES and self.cum[p][0] / n >= SHOT_MPG:
                w = rate_weights(n) * np.array([(1.0 if x[0] == h[-1][0] else OLD_TEAM_RATE) * self.lines[(x[0], x[1])][p][1][0] for x in h])
                tot = SHOT_PRIOR / (1 + n / TAU) * (self.line_min.get(p) or self.prior.get(p) or self.cum[p][0] / n) + w.sum()
                beside = defaultdict(float)
                for wi, x in zip(w, h):
                    for j in self.lines[(x[0], x[1])]:
                        if j != p:
                            beside[j] += wi / tot
                ctx = float(w.sum() / tot), dict(beside)
            self._shot_ctx[p] = ctx
        return self._shot_ctx[p]

    def star_shots(self, p, out):
        """Shots a game his star teammates leave him, against what his rates already contain (below 0: a star is back).
        out {pid: chance he sits} for everyone on his team now; a star no longer on it plays none."""
        ctx = self._shot_context(p)
        if ctx is None:
            return 0.0
        mine, beside = ctx
        return sum(self._star_shots(j) * (beside.get(j, 0.0) - (1 - out[j] if j in out else 0.0) * mine)
                   for j in set(beside) | set(out) if j != p)

    # ---------------------------------------------------------------- availability
    def refresh_status(self):
        """Re-read Yahoo statuses and rosters (hourly sync) without rebuilding the walk."""
        from fantasy_database import Player
        rows = list(Player.select(Player.id, Player.team, Player.injury_status))
        self.injury = {p.id: p.injury_status for p in rows if p.injury_status}
        self.roster = {p.id: self.abv_of_full.get(p.team) for p in rows if p.team}

    def members_now(self, team):
        """Current roster of `team` (players.team), plus anyone who played its last game and is on no roster."""
        on = {p for p, t in self.roster.items() if t == team}
        on |= {p for p in self.members_last.get(team, ()) if p not in self.roster}
        return on

    def healthy_out(self, p, k):
        """The base miss rate of a player who has not just been out, k team games ahead (p_out's table at streak 0)."""
        h = self.H(p) or 0.0
        base = self.m['absence']['base'][str(max(b for b in (5, 10, 20, 30) if h >= b) if h >= 5 else 5)]
        return base[max(1, min(k, len(base))) - 1]

    def p_out(self, p, team, d, k, ctx):
        """Chance p sits team game number k (1 = the next one) on day d. ctx: {'reports', 'sheet', 'today'}."""
        sheet = ctx.get('sheet') or {}
        if d == ctx.get('today') and p in sheet:
            active, starter, confirmed = sheet[p]
            if not active:
                return 1.0
            if starter and confirmed:
                return 0.0
            # Absence from ESPN's injury report is inference of "playing" (owner 2026-11-09): an Expected starter with
            # no Yahoo status and not on today's report is treated as in. Not set in stone: a new report that lists him
            # (or a Yahoo tag) drops him straight back to the table below. The report must exist (empty = not ingested).
            if starter and not self.injury.get(p) and ctx.get('reports') and p not in ctx['reports']:
                return 0.0
        h = self.H(p) or 0.0
        streak = 0 if p in self.played_today else self.streak.get((team, p), 0)
        ab = self.m['absence']
        kk = max(1, min(k, len(ab['base']['10'])))

        def table(s):
            if s <= 0:
                return self.healthy_out(p, k)
            lo = max(x for x in (1, 2, 4, 8, 16) if s >= x)
            return ab['out_k'][f'{lo}_{10 if h >= 10 else 5}'][min(k, 30) - 1]

        def back():
            # games after a short tag has run its course: half the 1-game-absence table, half the healthy base. Both
            # tables alone miss: out_k (fit on untagged absences) held a short tag near 60% to play for weeks, the
            # base over-states (2026-27 ESPN snapshots: actual out .22-.24 there, back() .24; rotation.md)
            return (table(1) + table(0)) / 2

        rep = (ctx.get('reports') or {}).get(p)
        status = self.injury.get(p)
        if rep and rep.get('status') == 'Out' and rep.get('return_date'):
            q = rep.get('quality')
            ret = rep['return_date']
            # game-time after a long absence: the streak table read it as ~94% out (DiVincenzo, 2026-12-24)
            plays = GTD_PLAYS.get(gtd_word(rep)) if streak >= GTD_MIN_MISSED else None
            if plays and d >= ret:
                return 1 - plays if d <= next((x for x in self.schedule(team) if x >= ret), d) else back()
            if q == 'long':
                return 1.0 - _slip_cdf((d - ret).days)
            base = table(max(streak, 1))
            if d < ret:
                return max(base, SHORT_FLOOR)
            first = next((x for x in self.schedule(team) if x >= ret), d)   # his first game on/after the date
            return base if d <= first else back()
        if status in OUT_STATUSES:
            v = table(max(streak, 1))
            return max(v, OUT_FLOOR) if k == 1 else v
        if status in DAY_TO_DAY_CHANCE or (rep and rep.get('status') == 'Day-To-Day'):
            if k == 1:
                return 1 - DAY_TO_DAY_CHANCE.get(status, 0.5)
            return back()
        return table(streak)

    def missed(self, p, team):
        """His team's games since he last played, for whoever that was (all of them: no game yet), 0 once he has played today."""
        if p in self.played_today:
            return 0
        last = self.hist[p][-1][1] if self.hist.get(p) else date.min
        return sum(d > last for d in self.seqs.get(team, ()))

    def ramp(self, p, team, k, ctx):
        """return_ramp for the team's k-th game from today: back = the games before it he is expected to have played."""
        n = self.missed(p, team)
        if n < 2:
            return 0.0
        back = ctx.setdefault('back', {}).setdefault((p, team), [0.0])   # running sum, by games ahead
        for i, d in enumerate(self.schedule(team)[len(back) - 1:k - 1], len(back)):
            back.append(back[-1] + 1 - self.p_out(p, team, d, i, ctx))
        return return_ramp(n, back[min(k, len(back)) - 1])

    def schedule(self, team):
        """The team's game dates from today on (sorted); every team's read in one query, once per Season."""
        if not hasattr(self, '_sched'):
            from fantasy_database import Game
            sched = defaultdict(set)
            for home, away, d in Game.select(Game.team_home, Game.team_away, Game.date).where(Game.date >= self.today).tuples():
                for full in (home, away):
                    sched[self.abv_of_full.get(full)].add(d)
            self._sched = {t: sorted(v) for t, v in sched.items() if t}
        return self._sched.get(team, [])

    def team_days(self, team, days):
        """The team's games on `days` (sorted), with k = game number counted from today (1 = next game)."""
        want = set(days)
        return {d: i + 1 for i, d in enumerate(self.schedule(team)) if d in want}

    def scenario(self, team, d, k, ctx, weightings=('H',), known=None):
        """{pid: result} for every likely member of `team` on day d: exp (H-level minutes if he plays), base (H),
        delta[weighting] (minutes vs what that weighting's numbers already contain), p_out, reason [(name, minutes)].
        known {pid: chance he sits}: a what-if over p_out."""
        M = sorted(self.members_now(team))
        if not M:
            return {}
        H = {p: self.H(p) for p in M}
        P = {p: self.p_out(p, team, d, k, ctx) for p in M} | (known or {})
        pool = [p for p in M if H[p] is not None and P[p] < 1.0]
        if not pool:
            return {}
        ph = np.array([H[p] for p in pool]); pw = np.array([1 - P[p] for p in pool])
        sheet = ctx.get('sheet') or {}
        starters = {p for p, v in sheet.items() if v[1] and v[0]} if d == ctx.get('today') else set()
        if len(starters & set(pool)) >= 5:
            top5 = starters & set(pool)
        else:   # the 5 highest H likely to play the team's NEXT game, the same set every forecast night (no flip at k)
            nxt = (self.schedule(team) or [d])[0]
            P1 = P if k == 1 else {p: self.p_out(p, team, nxt, 1, ctx) for p in pool} | (known or {})
            top5 = set(sorted(pool, key=lambda p: (P1[p] >= 0.5, -H[p]))[:5])
        tonight = d == ctx.get('today') and any(p in sheet for p in M)
        # he is projected for the nights he plays: out next game, he still starts later if he is bigger than one of the five
        starts = (lambda p: p in top5) if tonight else (lambda p: p in top5 or H[p] > min(H[q] for q in top5))
        X = np.zeros((len(pool), 2)); contrib = defaultdict(lambda: defaultdict(float))
        for j in M:
            h = H[j]
            if h is None or h < self.out_min or P[j] <= 0:
                continue
            a1, a2 = self._alloc(pool, ph, pw, j, team)
            X[:, 0] += P[j] * h * a1; X[:, 1] += P[j] * h * a2
            for i, p in enumerate(pool):
                contrib[p][j] += P[j] * h * a1[i]
        out = {}
        # tonight with the NBA sheet posted: the next-game fit; any other night only has a forecast of who plays:
        # the fit on forecast availability (future.py). Offsets: the typical night's (X - Xemb), so a typical
        # context is delta 0 (the projection's level is not this model's business).
        c = self.m['coef'] if tonight else self.m['coef_future']
        off = np.array(self.m['offset']['tonight'] if tonight else self.m['offset']['future'][min(k, 4) - 1])
        for i, p in enumerate(pool):
            st = starts(p)
            res = {'base': round(H[p], 1), 'p_out': round(P[p], 3), 'starter': st, 'delta': {}, 'tonight': tonight}
            pairs = self.pairs.get((team, p), {})
            den_w = self.K + self.psw.get((team, p), 0.0)
            pair_share = {j: v[2] / den_w for j, v in pairs.items()}   # the pair state's own embedded share (as fit)
            pair_H = sum(self.delta_pair(team, p, j) * (P.get(j, 0.0) - pair_share[j]) for j in pairs)
            cr = c['role_starter'] if st else c['role_bench']; ce = c['equal_starter'] if st else c['equal_bench']
            for wt in weightings:
                emb, st_emb, share = self.embedded(p, team, wt)
                dx = (X[i] - emb) / 10 - off
                dl = cr * dx[0] + ce * dx[1] + (c['starter'] * (float(st) - st_emb) if st_emb is not None else 0.0)
                dl += pair_H if wt == 'H' else sum(self.delta_pair(team, p, j) * (P.get(j, 0.0) - share.get(j, 0.0)) for j in pairs)
                res['delta'][wt] = float(np.clip(dl, -DELTA_CAP, DELTA_CAP))
            emb, _, _ = self.embedded(p, team, 'H')
            lin = H[p] + self._lin(H[p], st, (X[i] - emb) / 10, c)
            res['exp'] = round(float(np.clip(lin + pair_H, 0, MAX_MIN)), 1)
            top = sorted(((v + self.delta_pair(team, p, j) * P.get(j, 0.0), j) for j, v in contrib[p].items() if P.get(j, 0) >= 0.5),
                         reverse=True)[:2]
            sh = self.star_shots(p, P)
            res['ramp'] = return_ramp(self.missed(p, team)) if tonight else self.ramp(p, team, k, ctx)
            res['shots'] = 0.0 if abs(sh) < SHOT_MIN or (sh > 0 and not tonight) else sh
            res['reason'] = [(self.names.get(j, str(j)), round(v, 1), round(P[j], 2)) for v, j in top if v >= 1.0]
            out[p] = res
        return out


# ---------------------------------------------------------------- cache + public API

def season(today=None):
    """The cached Season for `today` (Eastern date), rebuilt when this season's game lines change (checked
    on every call, 2-4 ms: a page rebuilt right after a final must not store the season without it); Yahoo tags and rosters re-read on every call. One per day: the poller asks for tomorrow after a
    slate ends while web requests ask for today. None on error."""
    from fantasy_database import GameLine
    from projections import season_label
    from daily_leaders import nba_today
    from peewee import fn
    t = today or nba_today()
    with _lock:
        seasons = _cache['seasons']
        try:
            key = (GameLine.select(fn.COUNT(GameLine.player_id)).where(GameLine.season == season_label(t)).scalar(),
                   GameLine.select(fn.MAX(GameLine.game_date)).where(GameLine.season == season_label(t)).scalar())
            if _cache['key'] != key:
                seasons.clear()
                _cache['key'] = key
            if t in seasons:
                seasons[t].refresh_status()   # tags and rosters every call (a page cached on an old tag lives ~1 h)
            else:
                for old in [d for d in seasons if d != t][:-1]:   # keep two days at most
                    del seasons[old]
                seasons[t] = Season(today=t)
        except Exception as e:
            print(f'role_minutes: {e}')
            return seasons.get(t)
        return seasons[t]


def context(today, sheet=None):
    """The availability inputs read at call time: ESPN reports (DB), tonight's sheet {pid: (active, starter, confirmed)}."""
    try:
        import injury_reports
        reports = injury_reports.latest(today)
    except Exception as e:
        print(f'role_minutes reports: {e}')
        reports = {}
    return {'today': today, 'reports': reports, 'sheet': sheet or {}}


def tonight_sheet(today):
    """{pid: (active, starter, confirmed)} from the poller's NBA lineups state when it is fresh and for today, else {}."""
    try:
        import nba_rotation
        st = nba_rotation.get_state()
        players = nba_rotation.current(today, st)
        if not players or st['day'] != today.isoformat():
            return {}
        return {pid: (not v.get('inactive'), bool(v.get('starter')), bool(v.get('confirmed'))) for pid, v in players.items()}
    except Exception:
        return {}


def night_minutes(base, week, delta, k, tonight, ramp):
    """Expected minutes in the team's k-th game from today if he plays: `base` (his projected minutes) moved by his recent form
    (`week` - base, None = no games yet), the teammates' `delta` and his return `ramp`. The optimizer and Tonight share it."""
    form = week - base if week is not None else 0.0
    if not tonight:
        form, delta = FORM_SHARE * fade(k) * form, TEAM_SHARE * delta
    elif base < RAMP_POSTED_MIN:
        ramp = 0.0
    return base * (1 - ramp) + form + delta


def factors(player_stats, days, suffix, today=None, sheet=None, shots=None):
    """{name: {day: minutes factor}} for every player in player_stats whose team plays on `days`: night_minutes
    / MIN{suffix}: his minutes on the week clock (a faster one than THE projection's: it scores better over the next
    games, worse over the season; projections.md "Week minutes") plus the expected change vs what that clock already
    contains, clipped to [FACTOR_MIN, FACTOR_MAX]. No MIN_week (no games yet): MIN{suffix} + the '_projected' delta.
    With no lineup sheet for the night the two parts count FORM_SHARE x fade(k) and TEAM_SHARE; a player back from an absence
    loses return_ramp. Players without data get no entry (factor 1.0). {} if the
    model can't be built. `shots`: a dict filled with {name: {day: star shots / 10}} (Season.star_shots x fade(k)):
    a per-minute stat that day is x (1 + SHOT_RATES[stat] * it)."""
    from daily_leaders import nba_today
    if suffix != WT:
        return {}   # only THE projection carries a minutes line the role model's delta is measured against
    today = today or nba_today()
    s = season(today)
    if s is None:
        return {}
    ctx = context(today, tonight_sheet(today) if sheet is None else sheet)
    pid_of = {v: k for k, v in s.names.items()}
    teams = defaultdict(list)
    for name, st in player_stats.items():
        team = s.abv_of_full.get(st.get('TEAM'))
        pid = pid_of.get(name)
        if team and pid is not None:
            teams[team].append((name, pid, st))
    days = sorted(d for d in days if d >= today)
    scen, ahead = {}, {}
    for team in teams:
        for d, k in s.team_days(team, days).items():
            scen[(team, d)], ahead[(team, d)] = s.scenario(team, d, k, ctx, (WT, WEEK)), k
    center(scen, WT, s)
    center(scen, WEEK, s)
    out = defaultdict(dict)
    for (team, d), sc in scen.items():
        for name, pid, st in teams[team]:
            r = sc.get(pid)
            base = float(st.get(f'MIN{suffix}') or 0)
            if r is None and s.H(pid) is None and pid not in s.hist:   # no game this season and none last: only the ramp is known
                r = {'delta': {WT: 0.0}, 'tonight': d == today and bool(ctx['sheet']), 'ramp': s.ramp(pid, team, ahead[(team, d)], ctx), 'shots': 0.0}
            if r is None or base < 4:
                continue
            week = st.get('MIN_week')
            f = night_minutes(base, week, r['delta'][WT if week is None else WEEK], ahead[(team, d)], r['tonight'], r['ramp']) / base
            f = min(max(f, FACTOR_MIN), FACTOR_MAX)
            if math.isfinite(f) and abs(f - 1) > 0.005:
                out[name][d] = round(f, 3)
            if shots is not None and r['shots']:
                shots.setdefault(name, {})[d] = round(fade(ahead[(team, d)]) * r['shots'] / 10, 4)
    return dict(out)


def center(scen, wt, s):
    """Subtract the centre (model['center'][wt], constants in role_minutes_model.json by tonight/forecast x
    starter/bench). '_projected': the value that makes U's minutes + delta unbiased per group on the 2023-26 season walk
    (`.horizon/review-U/walk_u.py`, then `.horizon/role-minutes/calibrate_center.py --write`; rotation.md). '_week': the
    same on the week clock (`.horizon/running-projection-v2/driver/walk_week.py week`, then calib_week.py). Constants,
    not live slate means: those moved with how many teams had posted a lineup. Mutates `scen` {(team, day): {pid: result}}."""
    c = s.m.get('center', {}).get(wt, {})
    for sc in scen.values():
        for r in sc.values():
            m = c.get(('tonight' if r.get('tonight') else 'future') + ('S' if r['starter'] else 'B'))
            if m:
                r['delta'][wt] -= m
                r['center'] = round(m, 2)


def tonight_day(day, sheet, teams):
    """{pid: scenario result + 'why'/'back'} for `teams` playing on `day`, with the NBA sheet {pid: (active, starter,
    confirmed)}: the live Opp column (nba_rotation.compute_day). delta['H'] = minutes vs his recent numbers (the fit),
    delta['_projected'] = vs what THE projection's minutes carry, delta['_week'] = vs the week clock's (the optimizer's
    factor and, on /api/fantasy, the Tonight numbers: MIN_week + this)."""
    s = season(day)
    if s is None:
        return {}
    ctx = context(day, sheet)
    scen = {}
    for team in teams:
        k = s.team_days(team, [day]).get(day)
        if k:
            scen[(team, day)] = s.scenario(team, day, k, ctx, ('H', WT, WEEK))
    center(scen, 'H', s)
    center(scen, WT, s)
    center(scen, WEEK, s)
    out = {}
    for sc in scen.values():
        for pid, r in sc.items():
            r['why'], r['back'] = reason_text(r, ctx['reports'], s, day)
            out[pid] = r
    return out


def reason_text(r, reports, s, day):
    """('Duren out (back ~Nov 9): +6 min', '2026-11-09') from a scenario result: the absent teammate whose minutes
    reach him most. ('', None) when no single absence explains a minute or more."""
    if not r.get('reason'):
        return '', None
    name, mins, p = r['reason'][0]
    pid = next((k for k, v in s.names.items() if v == name), None)
    rep = reports.get(pid) if pid is not None else None
    back = rep.get('return_date') if rep else None
    # One word for his status, from the chance he sits (Yahoo's labels on the same scale: P .1, Q .5, D .8)
    if p >= 0.95:
        word = 'out' + (f' (back ~{back:%b} {back.day})' if back and back > day else '')
    else:
        word = 'probable' if p <= 0.15 else 'questionable' if p <= 0.7 else 'doubtful'
    return f'{_short(name)} {word}: +{mins:.0f} min', back.isoformat() if back else None


def _back_note(back, day):
    """' (back ~Nov 12)' for a return date after the slate's `day`; ' (could return today)' when ESPN's date is that day
    or earlier (a "back ~today" next to "out" reads as a contradiction: he is questionable, not out for good)."""
    if not back:
        return ''
    return f' (back ~{back:%b} {back.day})' if back > day else ' (could return today)'


def _short(name):
    """'J. Williams': initial + surname (two Williams on one team), suffixes dropped."""
    parts = [w for w in (name or '?').split(' ') if w.rstrip('.').lower() not in ('jr', 'sr', 'ii', 'iii', 'iv')]
    return f'{parts[0][0]}. {parts[-1]}' if len(parts) > 1 else (parts[-1] if parts else name)


# ---------------------------------------------------------------- minutes surge (diagnostic, not in any projection)
# A recent jump in minutes: mean of his last SURGE_GAMES games for his current team minus his earlier games there.
# Cause = a teammate (H >= CAUSE_H then) absent in >= 2 of those games and in at most a third of the earlier ones.
# HOLD = share of the jump he kept the next game he played, by whether the causes were out that game and by how many
# earlier games "before" rests on (few = a noisy, low level, so more of the jump holds); 2013-14..2025-26 game logs,
# surge >= 4, n = 68,176 (.horizon/minutes-surge/review/bt_ne.py 12 1, bucketed by earlier games; rotation.md "Minutes surge").
SURGE_GAMES, SURGE_MIN, CAUSE_H = 3, 4.0, 12.0
LISTED_DAYS = 7         # an absent teammate on no injury report this long (and no Yahoo tag) is benched, not hurt
STALE_GAMES = 2         # he missed the team's last this many games or more: no surge shown (it is history, not a role)
HOLD = {2: {'out': 1.05, 'back': 0.69, 'mixed': 0.87, 'none': 0.88},       # earlier games <= key
        5: {'out': 0.95, 'back': 0.56, 'mixed': 0.74, 'none': 0.68},
        10: {'out': 0.85, 'back': 0.43, 'mixed': 0.72, 'none': 0.70},
        None: {'out': 0.78, 'back': 0.37, 'mixed': 0.61, 'none': 0.58}}


def hold_rates(n_early):
    """HOLD row for a 'before' level resting on n_early games."""
    return next(HOLD[k] for k in (2, 5, 10, None) if k is None or n_early <= k)
_surge_cache = {}


def _label(s, team, j, p):
    """Teammate j's short name beside player p; the full one when the team has two (OKC: Jalen and Jaylin Williams)."""
    full = s.names.get(j, str(j))
    return full if any(_short(s.names.get(q, '')) == _short(full) for q in s.members_now(team) | {p} if q != j) else _short(full)


def ruled_out(j, day, today):
    """Player j is out for his team's game on `day` as far as anyone says now, not questionable: inactive on tonight's sheet (a game
    today only), else Yahoo's status and ESPN's report, read as the Tonight tab does (nba_rotation._apply_espn_status)."""
    from fantasy_team_helper import espn_day_to_day
    if day == today and not tonight_sheet(today).get(j, (True,))[0]:
        return True
    s = season(today)
    status = s and s.injury.get(j)
    if j in espn_day_to_day(today) or status in DAY_TO_DAY_CHANCE:
        return False
    rep = context(today)['reports'].get(j) or {}
    return status in OUT_STATUSES or (rep.get('status') == 'Out' and (rep.get('return_date') or date.max) > day)


COST_MIN, COST_CHANCE = 2.5, 0.25   # minutes a night (about as many FPTS); under this chance to sit he is as good as back


def costly_returns(p, day, today):
    """[(name, minutes, ISO return date or None, player id)], most minutes first: the hurt teammates who may or may not play on `day` and who
    cost player p COST_MIN+ minutes when they do (the model's night with him in against the one with him out). Hurt = on ESPN's
    report in the last LISTED_DAYS days or tagged by Yahoo. [] when his team does not play that day."""
    s = season(today)
    team = s and s.roster.get(p)
    k = s.team_days(team, [day]).get(day) if team else None
    if not k:
        return []
    ctx = context(today, tonight_sheet(today))
    listed, out = _listed(today), []
    for j in s.members_now(team) - {p}:
        if (s.H(j) or 0) < CAUSE_H or not (j in listed or s.injury.get(j)) or not COST_CHANCE <= s.p_out(j, team, day, k, ctx) < 1:
            continue
        plays, sits = (s.scenario(team, day, k, ctx, (WEEK,), {j: chance}).get(p) for chance in (0.0, 1.0))
        cost = sits['delta'][WEEK] - plays['delta'][WEEK] if plays and sits else 0.0
        if cost >= COST_MIN:
            back = (ctx['reports'].get(j) or {}).get('return_date')
            out.append((_label(s, team, j, p), round(cost, 1), back.isoformat() if back else None, j))
    return sorted(out, key=lambda x: -x[1])


def _listed(today):
    """Players ESPN's report named in the last LISTED_DAYS days: it drops a hurt player once he is cleared, before he plays."""
    from fantasy_database import InjuryReport
    return {r.player_id for r in InjuryReport.select(InjuryReport.player_id).distinct().where(
        InjuryReport.snapshot_date >= today - timedelta(days=LISTED_DAYS), InjuryReport.snapshot_date <= today)}


def surges(today=None, fresh=False):
    """{pid: {'min', 'recent', 'before', 'kind', 'hold', 'causes': [{'id', 'name', 'p', 'back', 'benched'}], 'also_out', 'why'}} for players whose
    last SURGE_GAMES games average >= SURGE_MIN minutes more than their earlier games this season. kind: 'out' (every
    cause likely out next game, p >= .5: tonight's sheet, ESPN date, Yahoo status, streak), 'back' (none is), 'mixed',
    'none' (no absence behind it: a role change). also_out: causes-shaped, the regulars who missed 2+ of those games but had missed
    earlier ones too, so no cause. benched (both lists): not hurt, the coach stopped using him. Cached 5 min (fresh: recomputed). {} if the model can't be built. Display only: the
    projection and the optimizer factor never read it."""
    from daily_leaders import nba_today
    today = today or nba_today()
    s = season(today)
    if s is None:
        return {}
    hit = _surge_cache.get(today)
    if hit and not fresh and hit[0] is s and time.time() - hit[1] < 300:
        return hit[2]
    ctx = context(today, tonight_sheet(today))
    listed = _listed(today)
    out = {}
    for p, hist in s.hist.items():
        team = s.roster.get(p)
        games = [x[1] for x in hist if x[0] == team]
        if team is None or len(games) <= SURGE_GAMES:
            continue
        seq = s.seqs.get(team, [])
        if seq and len(seq) - 1 - seq.index(games[-1]) >= STALE_GAMES:
            continue
        mins = [s.lines[(team, d)][p][0] for d in games]
        recent, before = float(np.mean(mins[-SURGE_GAMES:])), float(np.mean(mins[:-SURGE_GAMES]))
        if recent - before < SURGE_MIN:
            continue
        sets = [{j for j, h in s.absent.get((team, d), {}).items() if h >= CAUSE_H} for d in games]
        early, late = sets[:-SURGE_GAMES], sets[-SURGE_GAMES:]
        cands = set().union(*late)
        missing = sorted((j for j in cands if sum(j in x for x in late) >= 2), key=lambda j: -(s.H(j) or 0))
        causes = [j for j in missing if sum(j in x for x in early) <= len(early) / 3]
        nxt = (s.schedule(team) or [None])[0]
        cs, also_out = [], []
        for j in missing:
            rep = ctx['reports'].get(j) or {}
            back = rep.get('return_date')
            pj = s.p_out(j, team, nxt, 1, ctx) if nxt else 1.0
            row = {'id': j, 'name': _label(s, team, j, p),
                   'p': round(pj, 2), 'back': back.isoformat() if back else None,
                   'benched': pj >= 0.5 and j not in listed and not s.injury.get(j)}
            if j in causes:
                cs.append(row)
            else:
                also_out.append(row)
        still = [c['p'] >= 0.5 for c in cs]
        kind = 'none' if not cs else 'out' if all(still) else 'back' if not any(still) else 'mixed'
        rates = hold_rates(len(games) - SURGE_GAMES)
        out[p] = {'min': round(recent - before, 1), 'recent': round(recent, 1), 'before': round(before, 1), 'kind': kind,
                  'hold': min(rates[kind], 1.0), 'causes': cs, 'also_out': also_out, 'why': _surge_why(kind, cs, rates, today)}
    _surge_cache.clear()
    _surge_cache[today] = (s, time.time(), out)
    return out


def _surge_why(kind, cs, rates, today):
    """One line: who is behind the jump and how much of it such jumps keep next game (a HOLD row)."""
    def pct(k):
        return 'all' if rates[k] >= 1.0 else f'~{rates[k]:.0%}'

    def named(c):
        b = date.fromisoformat(c['back']) if c['back'] else None
        return c['name'] + (_back_note(b, today) if b and c['p'] >= 0.5 else '')
    out_now = [named(c) for c in cs if c['p'] >= 0.5][:3]
    back_now = [c['name'] for c in cs if c['p'] < 0.5][:3]
    if kind == 'none':
        return f"No teammate absence behind it: a role change. Such jumps keep {pct('none')} next game"
    if kind == 'out':
        return (f"{', '.join(out_now)} out. Such jumps keep {pct('out')} while the absence lasts, "
                f"{pct('back')} once back")
    if kind == 'back':
        return f"{', '.join(back_now)} back. Such jumps keep {pct('back')} next game"
    return f"{', '.join(out_now)} still out, {', '.join(back_now)} back. Such jumps keep {pct('mixed')} next game"


if __name__ == '__main__':
    import sys
    from daily_leaders import nba_today
    t = nba_today()
    s = season(t)
    team = sys.argv[1] if len(sys.argv) > 1 else 'DET'
    ctx = context(t, tonight_sheet(t))
    days = [t + timedelta(days=i) for i in range(14)]
    for d, k in s.team_days(team, days).items():
        sc = s.scenario(team, d, k, ctx, ('H', '_projected'))
        print(d, f'game {k}')
        for p, r in sorted(sc.items(), key=lambda x: -x[1]['exp']):
            if r['exp'] >= 8:
                print(f"   {s.names.get(p, p):24s} exp {r['exp']:5.1f}  H {r['base']:5.1f}  dH {r['delta']['H']:+5.1f}  dProj {r['delta']['_projected']:+5.1f}"
                      f"  out {r['p_out']:.2f}  {'S' if r['starter'] else ' '}  {r['reason']}")
