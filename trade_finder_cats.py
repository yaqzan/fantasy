"""Trade finder for a category league (one win a week, daily lineups, few claims): x-for-(x-1) trades (2 for 1, 3 for 2)
where the roster spot the trade frees is rented to a streamer. trade_finder.find_trades / evaluate_trade hand off here
when the league is not points.

Value = all-play expected weekly wins: each of the sample weeks (trade_finder.sample_weeks), my roster against every
alive team (a partner on its post-trade roster), category_win_chances -> week_win_chance, averaged over opponents and
weeks. Expected categories break near-ties at lineup_optimizer.STAGE_TIEBREAK (the key plan_stage uses).
  my side      swap = what the trade does with no claims; slot = what the week's claim is worth to the roster after the
               trade (open spot, rank_moves over the baseline's best SHORTLIST free agents) minus what it is worth today,
               minus swap; slot counts at STREAM_CAPTURE.
  their side   the room's value (season and last-10 z-value above the line of rostered players) of what they get, less
               what they give and the player they cut, must beat what they give by `min_market` of it; and their own
               all-play may not drop (`min_lineup`).
  funnel       (A) additive totals (each player's weekly stat components at his games on today's team, no crowding),
               every room-accepted combination -> (B) exact Week.team sides of both rosters, the room-cheapest cut, no
               claims -> (C) streamer + the partner's best cut.
Read-only. Weeks independent: a claimed player kept in later weeks is not modelled (on either side).
Fit 2026-12-22 (.horizon/trade-cats-t3): STREAM_CAPTURE measured on 146 Fantrax claims (WSOP 57 + Guillotine 89); the room
line is NOT fitted: 0 Fantrax trades after the season's first two weeks (WSOP 2, both preseason; Guillotine 0), stand-in kept.

    python trade_finder_cats.py [league] [give player ...]
"""
from __future__ import annotations

import itertools
import threading
import time

import numpy as np
from scipy.special import ndtr

STAGE_A_KEEP = (300, 800)   # combinations (2 for 1, 3 for 2) that get exact sides
STAGE_C = (24, 48)          # combinations that get the streamer and the partner's best cut
SHORTLIST = 15              # the baseline claim's best adds: the streamer pool after a trade
CTX_TTL = 120
# Share of a claim's projected gain that lands on Fantrax (net of the drop, linear categories in SD units), 2026-12-22, 146
# claims in WSOP + Guillotine: .64 (90% .51-.76; WSOP alone .55 over 57). .horizon/trade-cats-t3/streaming_capture_fantrax.py
STREAM_CAPTURE = 0.64
RATIO_PARTS = {'TS%': ('PTS', 'FGA', 'FTA'), 'EFG%': ('FGM', 'FG3M', 'FGA'), 'FG%': ('FGM', 'FGA'),
               'FT%': ('FTM', 'FTA'), 'PPS': ('PTS', 'FGA'), 'NFT': ('FTM', 'FTA')}


# ---------------------------------------------------------------- additive totals (stage A)

def parts_of(categories):
    """The raw weekly components the categories are built from (calculate_team_totals' formulas); 'WIN%' = expected wins."""
    out = []
    for c in categories:
        for s in RATIO_PARTS.get(c, (c,)):
            if s not in out:
                out.append(s)
    return out


def player_parts(stats, games, wins, parts, suffix):
    """One player's weekly component vector: his per-game numbers x his games (wins as given)."""
    return np.array([wins if s == 'WIN%' else (stats.get(f'{s}{suffix}') or 0.0) * games for s in parts], dtype=float)


def totals_of(M, parts, categories):
    """Category totals from summed component vectors M (..., parts) -> (..., categories), as calculate_team_totals."""
    M = np.asarray(M, dtype=float)
    col = {s: M[..., i] for i, s in enumerate(parts)}

    def div(a, b):
        return np.divide(a, b, out=np.zeros(np.broadcast(a, b).shape), where=b != 0)
    out = []
    for c in categories:
        if c == 'TS%':
            out.append(div(col['PTS'], 2 * (col['FGA'] + 0.44 * col['FTA'])))
        elif c == 'EFG%':
            out.append(div(col['FGM'] + 0.5 * col['FG3M'], col['FGA']))
        elif c == 'FG%':
            out.append(div(col['FGM'], col['FGA']))
        elif c == 'FT%':
            out.append(div(col['FTM'], col['FTA']))
        elif c == 'PPS':
            out.append(div(col['PTS'], col['FGA']))
        elif c == 'NFT':
            out.append(2 * col['FTM'] - col['FTA'])
        else:
            out.append(col[c])
    return np.stack(out, axis=-1)


def _win_more(p):
    """week_win_chance over the last axis of an array of category chances."""
    k = p.shape[-1]
    dist = np.zeros(p.shape[:-1] + (k + 1,))
    dist[..., 0] = 1.0
    for i in range(k):
        q = p[..., i:i + 1]
        nxt = dist * (1 - q)
        nxt[..., 1:] += dist[..., :-1] * q
        dist = nxt
    won = dist[..., k // 2 + 1:].sum(axis=-1)
    return won + (dist[..., k // 2] / 2 if k % 2 == 0 else 0.0)


def allplay_arrays(T, VT, O, VO, sign):
    """(expected wins, expected categories) of totals T (variances VT) against O (VO), broadcast over leading axes."""
    from player_stats import SD_SCALE
    sd = SD_SCALE * np.sqrt(VT + VO)
    p = ndtr(sign * (T - O) / np.where(sd > 0, sd, 1e-12))
    return _win_more(p), p.sum(axis=-1)


# ---------------------------------------------------------------- exact all-play

def _arrays(lg, totals):
    """team_week_totals {category: (total, variance)} -> (totals, variances) in league category order."""
    return (np.array([totals[c][0] for c in lg.categories], dtype=float),
            np.array([totals[c][1] for c in lg.categories], dtype=float))


def allplay(lg, mine, others):
    """(expected weekly wins, expected categories) of week totals `mine` against each of `others`, averaged
    (category_win_chances -> week_win_chance per opponent)."""
    if not others:
        return 0.0, 0.0
    T, VT = _arrays(lg, mine)
    O, VO = zip(*(_arrays(lg, t) for t in others))
    sign = np.array([-1.0 if c in lg.inverse_categories else 1.0 for c in lg.categories])
    wins, cats = allplay_arrays(T, VT, np.stack(O), np.stack(VO), sign)
    return float(wins.mean()), float(cats.mean())


def key_of(wins, cats):
    from lineup_optimizer import STAGE_TIEBREAK
    return wins + STAGE_TIEBREAK * cats


# ---------------------------------------------------------------- context

class CatCtx:
    """Per sample week: one Week, every alive team's base Side, league-average totals, my claim; plus the room's values."""

    def __init__(self, lg, weeks, suffix):
        import lineup_optimizer as lo
        import keepers
        from player_stats import average_week_totals
        from fantasy_team_helper import get_undroppable_players
        import trade_finder as tf
        self.lg, self.weeks, self.suffix = lg, weeks, suffix
        self.cats = list(lg.categories)
        self.sign = np.array([-1.0 if c in lg.inverse_categories else 1.0 for c in self.cats])
        self.parts = parts_of(self.cats)
        self.rosters = tf.team_rosters(lg)
        self.me = lg.my_team
        self.flags = set(get_undroppable_players(lg))
        self.keep_mine = set(keepers.undroppable(lg))
        self.adds_used = tf.team_adds_used(lg)
        self.W = [lo.Week(lg, ws, we) for ws, we in weeks]
        self._sides = [{} for _ in weeks]
        self.base = [{abv: self.side(w, tm['active']) for abv, tm in self.rosters.items()} for w in range(len(weeks))]
        self.vec, self.T, self.V = [], [], []   # per week: {player: components}, {abv: totals array}, {abv: variances}
        for w in range(len(weeks)):
            vec = {}
            for abv, tm in self.rosters.items():
                s = self.base[w][abv]
                for p in tm['active']:
                    if p in self.W[w].stats:
                        vec[p] = player_parts(self.W[w].stats[p], s.games.get(p, 0.0), s.wins.get(p, 0.0), self.parts, suffix)
            self.vec.append(vec)
            self.T.append({a: np.array([s.totals[c][0] for c in self.cats]) for a, s in self.base[w].items()})
            self.V.append({a: np.array([s.totals[c][1] for c in self.cats]) for a, s in self.base[w].items()})
        others = [a for a in self.rosters if a != self.me]
        self.avg = [average_week_totals([self.base[w][a].totals for a in others]) for w in range(len(weeks))]
        # today's claim (the week's best move vs the league average) and its best adds: the streamer pool after a trade
        self.base_claim, self.shortlist = [], []
        mine = self.rosters[self.me]['active'] if self.me in self.rosters else []
        for w, week in enumerate(self.W):
            moves, _ = lo.rank_moves(week, mine, self.avg[w], suffix, week.free_agents(suffix), keep=self.keep_mine)
            self.base_claim.append(moves[0].side if moves and moves[0].key > 1e-4 else self.base[w].get(self.me))
            self.shortlist.append([m.add for m in moves[:SHORTLIST]])
        self.mv = market_values(self)
        self.built = time.time()

    def side(self, w, names):
        key = frozenset(names)
        hit = self._sides[w].get(key)
        if hit is None:
            hit = self._sides[w][key] = self.W[w].team(list(names), self.suffix, canon=False)
        return hit

    def value(self, w, abv, side, swap=None):
        """(wins, cats) of team `abv` playing `side` vs every other alive team; `swap` {abv: Side} replaces their base."""
        swap = swap or {}
        opp = [a for a in self.base[w] if a != abv]
        O = np.stack([_arrays(self.lg, swap[a].totals)[0] if a in swap else self.T[w][a] for a in opp])
        VO = np.stack([_arrays(self.lg, swap[a].totals)[1] if a in swap else self.V[w][a] for a in opp])
        T, VT = _arrays(self.lg, side.totals)
        wins, cats = allplay_arrays(T, VT, O, VO, self.sign)
        return float(wins.mean()), float(cats.mean())

    def stream(self, w, names):
        """My Side after the week's one claim into the open spot of roster `names` (no drop), streamer pool = the
        baseline's shortlist."""
        import lineup_optimizer as lo
        moves, _ = lo.rank_moves(self.W[w], list(names), self.avg[w], self.suffix, self.shortlist[w], keep=set(names))
        return (moves[0].side, moves[0].add) if moves and moves[0].key > 1e-4 else (self.side(w, names), None)

    def droppable(self, p):
        return p not in self.flags


_ctx = {}
_ctx_lock = threading.Lock()


def context(lg, suffix):
    import trade_finder as tf
    from live_roster import version
    key = (lg.id, suffix, version(lg.id))
    with _ctx_lock:
        hit = _ctx.get(key)
        if hit and time.time() - hit.built < CTX_TTL:
            return hit
        weeks = tf.sample_weeks(lg)
        if not weeks:
            return None
        ctx = _ctx[key] = CatCtx(lg, weeks, suffix)
        return ctx


def market_values(ctx):
    """{player: trade value as the room sees it} = max(0, mean(season VALUE, last-10 VALUE) - line), line = the season VALUE
    of the (teams alive x roster size)-th player. A judgement: too few Fantrax trades to fit (2026-12-22: 0 usable)."""
    stats = ctx.W[0].stats
    lg = ctx.lg
    ranked = sorted((s.get('VALUE') or 0.0 for s in stats.values()), reverse=True)
    n = lg.teams_alive * lg.roster_size
    line = ranked[n - 1] if len(ranked) >= n else (ranked[-1] if ranked else 0.0)
    return {p: max(0.0, ((s.get('VALUE') or 0.0) + (s.get('VALUE_10') or 0.0)) / 2 - line) for p, s in stats.items()}


def regular_weeks_left(lg, first_start):
    """Regular-season weeks from `first_start` (7-day units)."""
    from datetime import date
    ends = [w['end'] for w in lg.weeks() if not w['playoffs']]
    if not ends:
        return 0.0
    return max((date.fromisoformat(max(ends)) - first_start).days + 1, 0) / 7.0


# ---------------------------------------------------------------- the search

def _room_cut(ctx, names):
    """The player a team over the roster size cuts: the droppable one the room values least ([] when not over)."""
    if len(names) <= ctx.lg.roster_size:
        return []
    cand = [p for p in names if ctx.droppable(p)]
    return [min(cand, key=lambda p: ctx.mv.get(p, 0.0))] if cand else []


def _market(ctx, out, get, cut):
    mv = ctx.mv
    return sum(mv.get(p, 0.0) for p in out) - sum(mv.get(p, 0.0) for p in get) - sum(mv.get(p, 0.0) for p in cut)


def _exact(ctx, abv, out, get, cut):
    """Stage B for one combination: per week my Side and the partner's (cut made), no claims."""
    mine = ctx.rosters[ctx.me]['active']
    their = ctx.rosters[abv]['active']
    after_me = [p for p in mine if p not in out] + list(get)
    after_them = [p for p in their if p not in get and p not in cut] + list(out)
    W = len(ctx.weeks)
    me_s = [ctx.side(w, after_me) for w in range(W)]
    them_s = [ctx.side(w, after_them) for w in range(W)]
    return me_s, them_s


def _mean(pairs):
    return sum(a for a, _ in pairs) / len(pairs), sum(b for _, b in pairs) / len(pairs)


def find_trades(lg, give, keep=(), x=2, min_market=0.0, min_lineup=0.0, top=15, timeframe=None, want=None, bars=None):
    """trade_finder.find_trades for a category league: the same arguments and payload, values in expected weekly wins
    (`units` 'wins'; `me.cats` = expected categories a week)."""
    from player_stats import default_stat_type
    import lineup_optimizer as lo
    t0 = time.time()
    ctx = context(lg, lo.timeframe_suffix(timeframe or default_stat_type(lg)))
    if ctx is None:
        return {'supported': False, 'reason': 'No full fantasy week left in the schedule.'}
    me = ctx.rosters.get(lg.my_team)
    if not me:
        return {'supported': False, 'reason': 'No team set as yours in the league settings.'}
    mine = me['active']
    give = [g for g in give if g in mine]
    stats0 = ctx.W[0].stats
    roster = [{'player': p, 'value': round(stats0[p].get('VALUE') or 0.0, 2)} for p in mine if p in stats0]
    if not give and not want:
        return {'supported': True, 'units': 'wins', 'roster': roster, 'trades': [], 'give': [], 'x': x}
    x = max(x, len(give), 2)
    W = len(ctx.weeks)
    bars = bars or {}

    # --- my baseline, no claims and with today's claim
    base_me = [ctx.value(w, ctx.me, ctx.base[w][ctx.me]) for w in range(W)]
    base_claim = [ctx.value(w, ctx.me, ctx.base_claim[w]) for w in range(W)]
    base_them = {a: [ctx.value(w, a, ctx.base[w][a]) for w in range(W)] for a in ctx.rosters}

    # --- stage A: every room-accepted combination, additive totals, vectorised all-play
    fillers = [p for p in mine if p not in give and p not in set(keep)]
    injured = ctx.W[0].injured
    combos = []
    for abv, tm in ctx.rosters.items():
        if abv == ctx.me or (want and want not in tm['active']):
            continue
        bar = bars.get(abv, min_market)
        targets = [p for p in tm['active'] if p in stats0 and p not in injured]
        if want:
            if want not in targets:
                continue
            targets = [p for p in targets if p != want]
        gets = [(want,) + c for c in itertools.combinations(targets, x - 2)] if want else list(itertools.combinations(targets, x - 1))
        for fill in itertools.combinations(fillers, x - len(give)):
            out = list(give) + list(fill)
            for get in gets:
                after_them = [p for p in tm['active'] if p not in get] + out
                cut = _room_cut(ctx, after_them)
                get_m = sum(ctx.mv.get(p, 0.0) for p in get)
                if _market(ctx, out, get, cut) < bar * get_m:
                    continue
                combos.append((abv, out, list(get), cut))
    considered = len(combos)
    if combos:
        score = np.zeros(len(combos))
        opp = [a for a in ctx.rosters if a != ctx.me]
        col = {a: i for i, a in enumerate(opp)}
        names = sorted({p for c in combos for p in c[1] + c[2] + c[3]} | set(mine)
                       | {p for a in {c[0] for c in combos} for p in ctx.rosters[a]['active']})
        ix = {p: i for i, p in enumerate(names)}   # a last row of zeros stands for "no cut"
        OUT = np.array([[ix[p] for p in c[1]] for c in combos])
        GET = np.array([[ix[p] for p in c[2]] for c in combos])
        CUT = np.array([ix[c[3][0]] if c[3] else len(names) for c in combos])
        pidx = np.array([col[c[0]] for c in combos])
        rows = np.arange(len(combos))
        for w in range(W):
            zero = np.zeros(len(ctx.parts))
            Vp = np.stack([ctx.vec[w].get(p, zero) for p in names] + [zero])
            team = np.stack([sum((ctx.vec[w].get(p, zero) for p in ctx.rosters[a]['active']), zero) for a in opp])
            d = Vp[GET].sum(axis=1) - Vp[OUT].sum(axis=1)
            Tm = totals_of(Vp[[ix[p] for p in mine]].sum(axis=0) + d, ctx.parts, ctx.cats)
            Tp = totals_of(team[pidx] - d - Vp[CUT], ctx.parts, ctx.cats)
            O = np.stack([ctx.T[w][a] for a in opp])
            VO = np.stack([ctx.V[w][a] for a in opp])
            VT = ctx.V[w][ctx.me]
            wins, cats = allplay_arrays(Tm[:, None, :], VT, O[None], VO[None], ctx.sign)   # (n, opp)
            pw, pc = allplay_arrays(Tm, VT, Tp, VO[pidx], ctx.sign)
            wins[rows, pidx], cats[rows, pidx] = pw, pc
            score += key_of(wins.mean(axis=1), cats.mean(axis=1))
        order = np.argsort(-score, kind='stable')[:STAGE_A_KEEP[x - 2]]
        combos = [combos[i] for i in order]

    # --- stage B: exact sides, room cut, no claims
    base_key = key_of(*_mean(base_me))
    scored = []
    for abv, out, get, cut in combos:
        me_s, them_s = _exact(ctx, abv, out, get, cut)
        them_v = _mean([ctx.value(w, abv, them_s[w], {ctx.me: me_s[w]}) for w in range(W)])
        if key_of(*them_v) - key_of(*_mean(base_them[abv])) < min_lineup:
            continue
        me_v = _mean([ctx.value(w, ctx.me, me_s[w], {abv: them_s[w]}) for w in range(W)])
        scored.append((key_of(*me_v) - base_key, abv, out, get))
    scored.sort(key=lambda s: -s[0])
    exact = len(scored)
    scored = scored[:STAGE_C[x - 2]]

    # --- stage C: the partner's best cut, my streamer
    rows = [r for r in (_detail(ctx, abv, out, get, base_me, base_claim, base_them, STREAM_CAPTURE,
                                bars.get(abv, min_market), min_lineup) for _, abv, out, get in scored) if r]
    rows.sort(key=lambda r: -r['key'])
    rows = [r for r in rows if r['key'] > 0][:top]
    left = regular_weeks_left(lg, ctx.weeks[0][0])
    for r in rows:
        r['me']['season'] = round(r['me']['week'] * left, 2)
    return {
        'supported': True, 'units': 'wins', 'weeks': [[a.isoformat(), b.isoformat()] for a, b in ctx.weeks],
        'weeks_left': round(left, 1), 'give': give, 'x': x,
        'base': {'claims': round(_mean(base_claim)[0] - _mean(base_me)[0], 3), 'wins': round(_mean(base_me)[0], 3),
                 'cats': round(_mean(base_me)[1], 2)},
        'roster': roster, 'considered': considered, 'exact': exact, 'trades': rows,
        'seconds': round(time.time() - t0, 1),
    }


def _detail(ctx, abv, out, get, base_me, base_claim, base_them, capture, bar=None, min_lineup=None):
    """Stage C for one combination: the partner cuts the droppable player whose loss costs their all-play least; my week
    with its claim. None when a filter (bar, min_lineup; None = off) fails with that cut."""
    W = len(ctx.weeks)
    mine = ctx.rosters[ctx.me]['active']
    after_me = [p for p in mine if p not in out] + list(get)
    me_s = [ctx.side(w, after_me) for w in range(W)]
    after_them = [p for p in ctx.rosters[abv]['active'] if p not in get] + list(out)
    over = len(after_them) - ctx.lg.roster_size
    best = None
    for cut in (itertools.combinations([p for p in after_them if ctx.droppable(p)], over) if over > 0 else [()]):
        keep = [p for p in after_them if p not in cut]
        sides = [ctx.side(w, keep) for w in range(W)]
        v = _mean([ctx.value(w, abv, sides[w], {ctx.me: me_s[w]}) for w in range(W)])
        if best is None or key_of(*v) > key_of(*best[0]):
            best = (v, list(cut), sides)
    if best is None:   # more players than they can cut
        return None
    them_v, cut, them_s = best
    market = _market(ctx, out, get, cut)
    get_m = sum(ctx.mv.get(p, 0.0) for p in get)
    gain_them = key_of(*them_v) - key_of(*_mean(base_them[abv]))
    if (bar is not None and market < bar * get_m) or (min_lineup is not None and gain_them < min_lineup):
        return None
    swap = [ctx.value(w, ctx.me, me_s[w], {abv: them_s[w]}) for w in range(W)]
    streamed = [ctx.stream(w, after_me) for w in range(W)]
    full = [ctx.value(w, ctx.me, streamed[w][0], {abv: them_s[w]}) for w in range(W)]
    d_swap = [(a[0] - b[0], a[1] - b[1]) for a, b in zip(swap, base_me)]
    d_full = [(a[0] - b[0], a[1] - b[1]) for a, b in zip(full, base_claim)]
    slot = [(f[0] - s[0], f[1] - s[1]) for f, s in zip(d_full, d_swap)]
    week = [(s[0] + capture * t[0], s[1] + capture * t[1]) for s, t in zip(d_swap, slot)]
    sw, sc = _mean(d_swap)
    tw, tc = _mean(slot)
    ww, wc = _mean(week)
    return {
        'partner': abv, 'partner_name': ctx.rosters[abv]['name'], 'give': list(out), 'get': list(get), 'cut': cut,
        'key': key_of(ww, wc),
        'me': {'week': round(ww, 3), 'cats': round(wc, 3), 'swap': round(sw, 3), 'slot': round(tw, 3),
               'swap_cats': round(sc, 3), 'slot_cats': round(tc, 3), 'by_week': [round(a, 3) for a, _ in week]},
        'partner_week': round(them_v[0] - _mean(base_them[abv])[0], 3),
        'partner_cats': round(them_v[1] - _mean(base_them[abv])[1], 3),
        'partner_adds': ctx.adds_used.get(abv),
        'streamers': list(dict.fromkeys(a for _, a in streamed if a)),
        'market': {'they': round(market, 2), 'give': round(sum(ctx.mv.get(p, 0.0) for p in out), 2), 'get': round(get_m, 2)},
    }


def evaluate_trade(lg, partner, give, get, timeframe=None):
    """One named trade scored like find_trades' rows (the partner's best cut, my streamer; no acceptance filters). None when
    a player has left either roster."""
    from player_stats import default_stat_type
    import lineup_optimizer as lo
    ctx = context(lg, lo.timeframe_suffix(timeframe or default_stat_type(lg)))
    me, tm = (ctx.rosters.get(lg.my_team), ctx.rosters.get(partner)) if ctx else (None, None)
    if not me or not tm or not set(give) <= set(me['active']) or not set(get) <= set(tm['active']):
        return None
    W = len(ctx.weeks)
    base_me = [ctx.value(w, ctx.me, ctx.base[w][ctx.me]) for w in range(W)]
    base_claim = [ctx.value(w, ctx.me, ctx.base_claim[w]) for w in range(W)]
    base_them = {partner: [ctx.value(w, partner, ctx.base[w][partner]) for w in range(W)]}
    r = _detail(ctx, partner, list(give), list(get), base_me, base_claim, base_them, STREAM_CAPTURE)
    if r:
        r.pop('key')
    return r


def main(league=None, *give):
    from leagues import get_league
    lg = get_league(league)
    for x in (2, 3):
        out = find_trades(lg, list(give), x=x)
        if not out.get('supported'):
            print(out.get('reason'))
            return
        b = out['base']
        print(f"{lg.id} {x} for {x - 1}: weeks {out['weeks']}; today {b['wins']} wins/wk ({b['cats']} cats), claim +{b['claims']} wins; "
              f"{out['considered']} room-accepted, {out['exact']} exact; {out['seconds']} s")
        for t in out['trades']:
            m = t['me']
            print(f"{t['partner']:8} give {' + '.join(t['give'])} -> get {' + '.join(t['get'])} (cut {', '.join(t['cut']) or '-'})  "
                  f"me {m['week']:+.3f} wins/wk {m['cats']:+.2f} cats (swap {m['swap']:+.3f}, spot {m['slot']:+.3f})  "
                  f"room: they {t['market']['they']:+.2f} (give {t['market']['give']:.2f} get {t['market']['get']:.2f})  "
                  f"them {t['partner_week']:+.3f} wins/wk")


if __name__ == '__main__':
    import sys
    main(*sys.argv[1:])
