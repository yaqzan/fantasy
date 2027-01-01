"""Trade finder for a Yahoo daily-lineup points league: x-for-(x-1) trades (2 for 1, 3 for 2) where the roster spot the trade
frees is rented to a streamer.

The math is the week plan's (claim_planner.py), applied to a hypothetical roster, for a few normal weeks after this one:
  my side      value(R) = the week plan's expected FPTS for roster R with its claims (adds fill the open spot, drops are free),
               so a trade that gives up k players for k-1 is scored WITH its freed spot streamed.
               swap = the same roster with no claims at all (what the trade does to the lineup alone);
               slot = value - swap, minus what the claims were already worth to the roster I have today.
  their side   the lineup value with no claims; a team that receives k and gives k-1 holds one player too many and cuts the
               one that costs least (the forced drop). They win when that value goes up.
  funnel       (A) additive FPTS-per-week proxy, every combination -> (B) the exact lineup value of both rosters, no claims
               -> (C) the planner's ILP on my side. The ILP runs on the survivors only.
Read-only: nothing is written to the DB. Detail: .claude/docs/trade-finder.md.

    python trade_finder.py [league] [give player ...]
"""
from __future__ import annotations

import copy
import dataclasses
import itertools
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import numpy as np

MARKET_TAU = 35.0         # preseason only: value = 100 x exp(-(draft rank - 1) / tau)
# In season the room prices FPTS per game as Yahoo shows it (season and last-10, `view_fpg`) above a replacement line:
# value = max(0, FPG - VIEW_LINE) ** VIEW_K. Fitted 2026-12-08 on the 8 arm's-length Courtside trades with every player's
# view at the trade: agreed trades balance to 13% on average (exp-in-rank at tau 35: 86%). k 1.0 vs 1.25 is a coin flip
# (leave-one-out picks each about half the time); 1.0 fits all 8 best. The rejected Castle+Young+Bailey -> Doncic+Black was
# about even for the rejecter (+4%; the rank curve said +16%): an even deal is refused, hence the board's MIN_MARKET margin.
VIEW_LINE, VIEW_K = 18.0, 1.0
# A package is not the sum of its players (a roster spot can always be streamed): the best counts in full, each one after it
# PACKAGE_W of the one before. Last-10 counts VIEW_RECENT against the season. Both set on the owner's calls of 2026-12-30
# (summed and half last-10, two mid players for a star read +30% for them); package_fit.py, trade-finder.md.
PACKAGE_W = 0.4
VIEW_RECENT = 0.25
SAMPLE_WEEKS = 3          # normal 7-day weeks after the current one that the value is averaged over
STAGE_A_KEEP = (1200, 6000)   # combinations (2 for 1, 3 for 2) that get the exact no-claims lineup value
STAGE_C = (36, 90)        # combinations (2 for 1, 3 for 2) that get the ILP: 3 for 2 has more near-ties
CTX_TTL = 120             # a league's built weeks, seconds
OFFLOAD_KEEP = (30, 15)   # offload offers (2 for 1, 3 for 2) per pass that get season odds (~3 s each)
OFFLOAD_BACK = (20, 10)   # the same per returner's own pass, so one returner's offers don't crowd out another's
OFFLOAD_PER = 2           # at most this many ways to get the same player(s)


# ---------------------------------------------------------------- the weeks

def sample_weeks(lg, n=SAMPLE_WEEKS):
    """[(start, end)] of the next `n` seven-day fantasy weeks after the current one (a trade lands after this week is mostly
    played; the two-week matchups are skipped: their claims and days don't compare)."""
    from fantasy_team_helper import get_current_fantasy_week_dates, get_next_week_dates
    cur = get_current_fantasy_week_dates(lg)[0]
    out = []
    for _ in range(30):
        ws, we = get_next_week_dates(lg, cur)
        if ws is None:
            break
        cur = ws
        if (we - ws).days + 1 == 7:
            out.append((ws, we))
        if len(out) == n:
            break
    return out


def weeks_left(lg, first_start):
    """Season weeks from `first_start` to the end of the schedule (the playoffs' last week), in 7-day units."""
    ws = lg.weeks()
    if not ws:
        return 0.0
    end = date.fromisoformat(max(w['end'] for w in ws))
    return max((end - first_start).days + 1, 0) / 7.0


# ---------------------------------------------------------------- rosters

def team_rosters(lg):
    """{abv: {'name', 'active': [players], 'il': [players]}} for every team still in the league (a guillotine's eliminated
    teams hold no players), from the DB (synced hourly)."""
    from fantasy_database import FantasyTeam, FantasyTeamPlayer
    from fantasy_team_helper import league_team_ids
    ids = league_team_ids(lg)
    out = {}
    for t in FantasyTeam.select().where(FantasyTeam.id.in_(ids) & FantasyTeam.eliminated_stage.is_null()):
        if not t.abv:
            continue
        rows = list(FantasyTeamPlayer.select().where(FantasyTeamPlayer.fantasy_team_id == t.id))
        out[t.abv] = {'name': t.name, 'active': [r.player_name for r in rows if not r.il],
                      'il': [r.player_name for r in rows if r.il]}
    return out


def team_adds_used(lg):
    """{abv: claims used in the current week} from the last Yahoo sync: who streams (None = unknown)."""
    from fantasy_database import FantasyTeam
    from fantasy_team_helper import league_team_ids
    return {t.abv: t.adds_used for t in FantasyTeam.select().where(FantasyTeam.id.in_(league_team_ids(lg))) if t.abv}


# ---------------------------------------------------------------- context: one planner instance per sample week, everyone owned

class Ctx:
    """Per sample week: the planner Instance built on EVERY rostered player (owned=True) plus the free-agent pool; a
    hypothetical roster is a copy of it with other ownership flags. `v[week][player]` = the FPTS array the planner scores."""

    def __init__(self, lg, weeks, suffix):
        import lineup_optimizer as lo
        import claim_planner as cp
        self.lg, self.weeks, self.suffix = lg, weeks, suffix
        self.rosters = team_rosters(lg)
        everyone = [p for r in self.rosters.values() for p in r['active']]
        everyone_il = [p for r in self.rosters.values() for p in r['il']]
        self.insts, self.v = [], []
        for ws, we in weeks:
            week = lo.Week(lg, ws, we)
            inst, _ = cp.build_instance(lg, week, suffix, None, (everyone, everyone_il))
            self.insts.append(inst)
            self.v.append({p: np.asarray(d.v, dtype=float) for p, d in inst.players.items()})
        self.built = time.time()
        inst = self.insts[0]
        self.N, self.avail = inst.N, inst.avail
        # layer weights c_k of the planner's objective for a normal day (every day has the league's 9 slots)
        self.c = np.zeros(self.N)
        for k, ck in cp.layer_coefs(inst.n_slots[0], self.N, self.avail, cover=inst.cover).items():
            self.c[k - 1] = ck
        self.me = lg.my_team
        self.adds_used = team_adds_used(lg)

    def player(self, name, w=0):
        return self.insts[w].players.get(name)

    def plays(self, name):
        """He has a game he can play in the sample weeks."""
        return any(name in v and v[name].sum() > 0 for v in self.v)

    def droppable(self, name):
        d = self.player(name)
        return d is not None and not d.undroppable

    # -- the no-claims lineup value of a fixed roster (the planner's objective with C = 0 and no drops)
    def lineup(self, w, names):
        v = self.v[w]
        rows = [v[p] for p in names if p in v]
        if not rows:
            return 0.0
        m = -np.sort(-np.vstack(rows), axis=0)
        cum = np.cumsum(m, axis=0)
        if cum.shape[0] < self.N:
            cum = np.vstack([cum, np.repeat(cum[-1:], self.N - cum.shape[0], axis=0)])
        return float((self.c[:, None] * cum[:self.N]).sum())

    def lineup_games(self, names):
        """Average games per week that fill an active slot (players with a game each day, capped at the slots)."""
        n = self.insts[0].n_slots[0]
        tot = 0.0
        for w in range(len(self.weeks)):
            rows = [self.v[w][p] > 0 for p in names if p in self.v[w]]
            if rows:
                tot += float(np.minimum(np.vstack(rows).sum(axis=0), n).sum())
        return tot / len(self.weeks)

    def lineup_avg(self, names):
        return sum(self.lineup(w, names) for w in range(len(self.weeks))) / len(self.weeks)

    def with_forced_drop(self, names, il_used=0):
        """(average lineup value, [dropped players]) of a roster, after cutting the cheapest players if it is over the size.
        Players who are OUT for all the sample weeks go to a free IL slot first (`il_used` of the K are taken), so only a full
        IL costs a cut; one back inside them needs an active spot (parked, his games were lost from the lineup).
        Players the planner calls undroppable (market rule, can't-cut) stay."""
        room = max(self.insts[0].K - il_used, 0)
        out = [p for p in names if self.player(p) and self.player(p).il_ok and not self.plays(p)][:room]
        names = [p for p in names if p not in out]
        over = len(names) - self.N
        if over <= 0:
            return self.lineup_avg(names), []
        cand = [p for p in names if self.droppable(p)]
        best = (-1e18, [])
        for drop in itertools.combinations(cand, over):
            keep = [p for p in names if p not in drop]
            val = self.lineup_avg(keep)
            if val > best[0]:
                best = (val, list(drop))
        return best

    # -- my roster with the claims (the ILP)
    def plan(self, w, active, il, claims):
        """The planner on a hypothetical roster."""
        import claim_planner as cp
        inst = self.insts[w]
        players = {}
        for p in list(active) + list(il):
            d = inst.players.get(p)
            if d is None:
                continue
            d = copy.copy(d)
            d.owned, d.il, d.first_add = True, p in il, None
            players[p] = d
        for p, d in inst.players.items():
            if not d.owned and d.first_add is not None:
                players[p] = d
        inst2 = dataclasses.replace(inst, players=players, claims_left=claims,
                                    healthy_in_il=sorted(p for p in il if p in players and not players[p].il_ok))
        return cp.solve(inst2)


_ctx = {}
_ctx_lock = threading.Lock()


def context(lg, suffix, n=SAMPLE_WEEKS):
    from live_roster import version
    key = (lg.id, suffix, n, version(lg))   # holds every roster: a refresh of mine is a new context
    with _ctx_lock:
        hit = _ctx.get(key)
        if hit and time.time() - hit.built < CTX_TTL:
            return hit
        weeks = sample_weeks(lg, n)
        if not weeks:
            return None
        ctx = _ctx[key] = Ctx(lg, weeks, suffix)
        return ctx


# ---------------------------------------------------------------- what the room thinks a player is worth

def view_fpg(season, last10):
    """FPTS per game as the room reads a player: mostly his season, VIEW_RECENT of it his last 10 games."""
    return (1 - VIEW_RECENT) * season + VIEW_RECENT * last10


def league_view_fpg(lg):
    """{player: FPTS per game as the other managers see him in the Yahoo app} (owner 2026-12-08: they don't have our
    projections; they see Yahoo's season numbers and the game log, so recency matters): `view_fpg` of his season and last-10
    FPG. {} preseason (July to opening night the stats are last season's): the caller falls back to the draft ranks."""
    from player_stats import is_preseason, league_player_stats
    if is_preseason():
        return {}
    ps = league_player_stats(lg)
    return {p: view_fpg(s.get('FPTS') or 0.0, s.get('FPTS_10') or 0.0) for p, s in ps.items() if (s.get('GP') or 0) > 0}


def market_values(ctx, tau=MARKET_TAU):
    """{player: trade value as the room sees it}. In season: max(0, league_view_fpg - VIEW_LINE) ** VIEW_K (a player who
    hasn't played is 0). Preseason: 100 x exp(-(rank - 1) / tau) on the mean of Yahoo's pre-draft rank (`.cache/yahoo_adp_<league>.json`, `pull_yahoo.py adp`) and today's rank by projected FPTS per game
    among everyone rostered plus the pool; either alone when the other is missing
    (a judgement, not a fit: no trades preseason)."""
    import json
    import os
    from projections import norm_name
    inst = ctx.insts[0]
    view = league_view_fpg(ctx.lg)
    if view:
        return {p: max(0.0, view.get(p, 0.0) - VIEW_LINE) ** VIEW_K for p in inst.players}
    ranked = sorted(inst.players, key=lambda p: -inst.players[p].fpts)
    now = {p: i + 1 for i, p in enumerate(ranked)}
    adp = {}
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.cache', f'yahoo_adp_{ctx.lg.settings.get("platform_league_id")}.json')
    try:
        with open(path, encoding='utf-8-sig') as f:
            adp = {norm_name(r['name']): r['rank'] for r in json.load(f)['players']}
    except (OSError, ValueError, KeyError):
        pass
    out = {}
    for p, r in now.items():
        a = adp.get(norm_name(p))
        rank = (r + a) / 2.0 if a else float(r)
        out[p] = 100.0 * float(np.exp(-(rank - 1.0) / tau))
    return out


def package_value(values):
    """What a set of players is worth together in a trade, from each one's `market_values`."""
    return sum(v * PACKAGE_W ** i for i, v in enumerate(sorted(values, reverse=True)))


def room_market(mv, out, get, cut):
    """The partner's view of a trade: what they get (`out`, mine) less what they give (`get` plus the player they `cut`), as
    {'they': the difference, 'give': my package, 'get': theirs without the cut}."""
    give = package_value(mv.get(p, 0.0) for p in out)
    lost = package_value(mv.get(p, 0.0) for p in list(get) + list(cut))
    return {'they': give - lost, 'give': give, 'get': package_value(mv.get(p, 0.0) for p in get)}


# ---------------------------------------------------------------- the search

def _proxy(ctx):
    """{player: FPTS per week the lineup would use, ignoring crowding} averaged over the sample weeks."""
    out = {}
    for r in ctx.rosters.values():
        for p in r['active']:
            out[p] = sum(float(ctx.v[w][p].sum()) for w in range(len(ctx.weeks)) if p in ctx.v[w]) / len(ctx.weeks) * ctx.avail
    return out


def find_trades(lg, give, keep=(), x=2, min_market=0.0, min_lineup=0.0, tau=MARKET_TAU, top=15, timeframe=None, want=None,
                bars=None):
    """The trades worth offering. give: my players that must be in the offer; keep: my players that stay. x: players I send
    out (I get x-1 back). A partner takes a trade only if the ROOM's value (`market_values`) of what they get, less the
    player they cut, beats what they give by the share `min_market` of it (0.10 = a 10% win in their eyes; `bars`
    {partner: share} overrides it per manager, trade_board.partner_bars) AND their lineup
    (no claims) gains `min_lineup` FPTS a week: a trade must make them better, not only look it. `want`: only trades that
    bring me that player (the offer board's player search). Returns the payload dict of /api/trades."""
    from player_stats import default_stat_type
    import lineup_optimizer as lo
    if not lg.is_points:
        import trade_finder_cats
        return trade_finder_cats.find_trades(lg, give, keep, x, min_market, min_lineup, top, timeframe, want, bars)
    t0 = time.time()
    if lg.missing('trade_finder'):
        return {'supported': False, 'reason': lg.missing('trade_finder')}
    suffix = lo.timeframe_suffix(timeframe or default_stat_type(lg))
    ctx = context(lg, suffix)
    if ctx is None:
        return {'supported': False, 'reason': 'No full fantasy week left in the schedule.'}
    me = ctx.rosters.get(lg.my_team)
    if not me:
        return {'supported': False, 'reason': 'No team set as yours in the league settings.'}
    mine, my_il = me['active'], me['il']
    give = [g for g in give if g in mine]
    first = ctx.insts[0]
    roster = [{'player': p, 'fpg': round(first.players[p].fpts, 1), 'games': sum(first.players[p].game)}
              for p in mine if p in first.players]
    if not give and not want:   # the page's first call: only who can be offered
        return {'supported': True, 'roster': roster, 'trades': [], 'give': [], 'x': x}
    x = max(x, len(give), 2)
    claims = lg.claims_per_week
    proxy = _proxy(ctx)
    mv = market_values(ctx, tau)
    W = len(ctx.weeks)

    # --- my baseline: today's roster with and without claims
    base_stream = [ctx.plan(w, mine, my_il, claims).model_fpts for w in range(W)]
    base_lineup = ctx.lineup_avg(mine)
    base_claims = sum(base_stream) / W - base_lineup   # what the claims are worth to the roster I have

    fillers_pool = [p for p in mine if p not in give and p not in set(keep)]
    cands = []
    # --- stage A: additive proxy over every combination
    for abv, tm in ctx.rosters.items():
        if abv == lg.my_team or (want and want not in tm['active']):
            continue
        their = tm['active']
        bar = (bars or {}).get(abv, min_market)
        targets = [p for p in their if ctx.player(p) and ctx.player(p).has_stats and not ctx.player(p).out]
        if want:   # every get combination holds him
            if want not in targets:
                continue
            targets = [p for p in targets if p != want]
        # k in, k-1 out: one player over the size if they are full; they cut the one the room values least
        cut = sorted((p for p in their if ctx.droppable(p)), key=lambda p: mv.get(p, 0.0))[:1] if len(their) + 1 > ctx.N else []
        for fill in itertools.combinations(fillers_pool, x - len(give)):
            out = list(give) + list(fill)
            out_p = sum(proxy.get(p, 0.0) for p in out)
            for get in (((want,) + c for c in itertools.combinations(targets, x - 2)) if want else itertools.combinations(targets, x - 1)):
                m = room_market(mv, out, get, cut)
                if m['they'] < bar * m['get'] - 1.0:   # the room says they don't win enough
                    continue
                get_p = sum(proxy.get(p, 0.0) for p in get)
                cands.append((None, get_p - out_p, abv, out, list(get)))   # (-, my swap proxy, ...)
    # the freed spot is worth the same flat amount to every combination, so rank by what the swap does to my lineup
    cands.sort(key=lambda c: -c[1])
    considered = len(cands)
    cands = cands[:STAGE_A_KEEP[x - 2]]

    # --- stage B: exact lineup value, no claims, both sides
    base_theirs = {abv: ctx.lineup_avg(tm['active']) for abv, tm in ctx.rosters.items()}
    base_games = {abv: ctx.lineup_games(tm['active']) for abv, tm in ctx.rosters.items()}
    scored = []
    for _, _, abv, out, get in cands:
        their = ctx.rosters[abv]['active']
        after_them = [p for p in their if p not in get] + out
        v_them, cut = ctx.with_forced_drop(after_them, len(ctx.rosters[abv]['il']))
        gain_them = v_them - base_theirs[abv]
        market = room_market(mv, out, get, cut)
        if market['they'] < (bars or {}).get(abv, min_market) * market['get'] or gain_them < min_lineup:
            continue
        after_me = [p for p in mine if p not in out] + list(get)
        swap = ctx.lineup_avg(after_me) - base_lineup
        scored.append((swap, gain_them, abv, out, list(get), cut, market,
                       ctx.lineup_games([p for p in after_them if p not in cut]) - base_games[abv]))
    scored.sort(key=lambda s: -s[0])
    scored = scored[:STAGE_C[x - 2]]

    # --- stage C: the ILP on my side; the partner's streaming value only for the rows that are shown
    def one(s):
        swap, gain_them, abv, out, get, cut, market, games = s
        after_me = [p for p in mine if p not in out] + get
        plans = [ctx.plan(w, after_me, my_il, claims) for w in range(W)]
        stream = [p.model_fpts for p in plans]
        d_me = sum(stream) / W - sum(base_stream) / W
        slot = d_me - swap
        adds = []
        for p in plans[0].moves:
            if p['type'] == 'add' and p['player'] not in adds:
                adds.append(p['player'])
        return {
            'partner': abv, 'partner_name': ctx.rosters[abv]['name'], 'give': out, 'get': get, 'cut': cut,
            'me': {'week': round(d_me, 1), 'swap': round(swap, 1), 'slot': round(slot, 1),
                   'by_week': [round(a - b, 1) for a, b in zip(stream, base_stream)]},
            'partner_week': round(gain_them, 1), 'partner_games': round(games, 1), 'partner_adds': ctx.adds_used.get(abv),
            'streamers': adds,
            'market': {k: round(v, 1) for k, v in market.items()},
        }

    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(one, scored))
    rows.sort(key=lambda r: -r['me']['week'])
    rows = [r for r in rows if r['me']['week'] > 0][:top]
    left = weeks_left(lg, ctx.weeks[0][0])
    for r in rows:
        r['me']['season'] = round(r['me']['week'] * left)
    return {
        'supported': True, 'weeks': [[a.isoformat(), b.isoformat()] for a, b in ctx.weeks], 'weeks_left': round(left, 1),
        'give': give, 'x': x, 'tau': tau,
        'base': {'claims': round(base_claims, 1)},
        'roster': roster, 'considered': considered, 'exact': len(scored), 'trades': rows,
        'seconds': round(time.time() - t0, 1),
    }


def returning(ctx, me):
    """My IL players who play in the sample weeks: each needs an active spot."""
    return [p for p in ctx.rosters[me]['il'] if ctx.plays(p)]


def find_offloads(lg, ctx, spare, back, bars=None, min_market=0.0, want=None, top=OFFLOAD_KEEP, keep=()):
    """Offers that give away at least one of `spare` when drops are due (owner 2026-12-30: "any trade to offload some
    guys"). back: my returning IL players, who unlike in find_trades can be given; none is exempt (owner 2027-01-01).
    keep: who stays out of this pass.
    The partner's lineup may lose (`partner_week`, shown): acceptance is the room's view only. Best first by the
    sample-week value my roster holds after (its top N, the three best free agents counted); the partner's cut is
    find_trades' (`with_forced_drop`); the caller rates them with season odds (`me` is filled there)."""
    W, me = len(ctx.weeks), lg.my_team
    mv = market_values(ctx)
    active = ctx.rosters[me]['active']
    pool = [p for p in active + back if p not in keep]
    value = {p: sum(float(ctx.v[w][p].sum()) for w in range(W) if p in ctx.v[w]) / W * ctx.avail for p in ctx.insts[0].players}
    owned = {p for r in ctx.rosters.values() for p in r['active'] + r['il']}
    free = sorted((v for p, v in value.items() if p not in owned), reverse=True)[:3]
    out = []
    for x, n in zip((2, 3), top):
        cands = []
        for abv, tm in ctx.rosters.items():
            if abv == me:
                continue
            targets = [p for p in tm['active'] if ctx.player(p) and ctx.player(p).has_stats and not ctx.player(p).out]
            bar = (bars or {}).get(abv, min_market)
            cheap = sorted((p for p in tm['active'] if ctx.droppable(p)), key=lambda p: mv.get(p, 0.0))
            over = max(len(tm['active']) + 1 - ctx.N, 0)
            for get in itertools.combinations(targets, x - 1):
                if want and want not in get:
                    continue
                cut = [p for p in cheap if p not in get][:over]
                for give in itertools.combinations(pool, x):
                    if not spare.intersection(give):
                        continue
                    m = room_market(mv, give, get, cut)
                    if not m['get'] or m['they'] < bar * m['get']:
                        continue
                    new = [p for p in active + back if p not in give] + list(get)
                    held = sum(sorted([value.get(p, 0.0) for p in new] + free, reverse=True)[:ctx.N])
                    cands.append((held, abv, give, get, cut, m))
        cands.sort(key=lambda c: -c[0])
        seen, kept = {}, 0
        for _, abv, give, get, cut, m in cands:
            if kept == n:
                break
            if seen.get(get, 0) >= (n if want else OFFLOAD_PER):   # a search: `get` is the same player(s) by design
                continue
            their, il = ctx.rosters[abv]['active'], ctx.rosters[abv]['il']
            v_them, cut = ctx.with_forced_drop([p for p in their if p not in get] + list(give), len(il))
            m = room_market(mv, give, get, cut)
            if m['they'] < (bars or {}).get(abv, min_market) * m['get']:
                continue
            seen[get], kept = seen.get(get, 0) + 1, kept + 1
            out.append({'partner': abv, 'partner_name': ctx.rosters[abv]['name'], 'give': list(give), 'get': list(get), 'cut': cut,
                        'me': {'week': 0.0, 'slot': 0.0}, 'market': {k: round(v, 1) for k, v in m.items()},
                        'partner_week': round(v_them - ctx.lineup_avg(their), 1),
                        'partner_adds': ctx.adds_used.get(abv)})
    return out


def evaluate_trade(lg, partner, give, get, tau=MARKET_TAU, timeframe=None):
    """One named trade scored like find_trades' rows (stage B + C, no acceptance filters): the offer board rates pending
    offers the search no longer turns up. None when a player has left either roster or the league isn't supported."""
    from player_stats import default_stat_type
    import lineup_optimizer as lo
    if not lg.is_points:
        import trade_finder_cats
        return trade_finder_cats.evaluate_trade(lg, partner, give, get, timeframe)
    if lg.missing('trade_finder'):
        return None
    ctx = context(lg, lo.timeframe_suffix(timeframe or default_stat_type(lg)))
    me, tm = (ctx.rosters.get(lg.my_team), ctx.rosters.get(partner)) if ctx else (None, None)
    if not me or not tm or not set(give) <= set(me['active'] + me['il']) or not set(get) <= set(tm['active']):
        return None
    mine, my_il, claims, W = me['active'], me['il'], lg.claims_per_week, len(ctx.weeks)
    mv = market_values(ctx, tau)
    after_them = [p for p in tm['active'] if p not in get] + list(give)
    v_them, cut = ctx.with_forced_drop(after_them, len(tm['il']))
    after_me = [p for p in mine if p not in give] + list(get)
    swap = ctx.lineup_avg(after_me) - ctx.lineup_avg(mine)
    base = [ctx.plan(w, mine, my_il, claims).model_fpts for w in range(W)]
    stream = [ctx.plan(w, after_me, [p for p in my_il if p not in give], claims).model_fpts for w in range(W)]
    d_me = sum(stream) / W - sum(base) / W
    return {'partner': partner, 'partner_name': tm['name'], 'give': list(give), 'get': list(get), 'cut': cut,
            'me': {'week': round(d_me, 1), 'swap': round(swap, 1), 'slot': round(d_me - swap, 1),
                   'by_week': [round(a - b, 1) for a, b in zip(stream, base)]},
            'partner_week': round(v_them - ctx.lineup_avg(tm['active']), 1),
            'market': {k: round(v, 1) for k, v in room_market(mv, give, get, cut).items()}}


def main(league=None, *give):
    from leagues import get_league
    lg = get_league(league)
    out = find_trades(lg, list(give), x=2)
    if not out.get('supported'):
        print(out.get('reason') or out.get('error'))
        return
    b = out.get('base', {})
    print(f"{lg.id}: weeks {out.get('weeks')}, claims worth {b.get('claims')} FPTS/wk to today's roster; {out.get('seconds')} s")
    for t in out['trades']:
        m = t['me']
        print(f"{t['partner']:5} give {' + '.join(t['give'])} -> get {' + '.join(t['get'])}  me {m['week']:+.0f}/wk "
              f"(swap {m['swap']:+.0f}, spot {m['slot']:+.0f})  room: they {t['market']['they']:+.0f} (give {t['market']['give']:.0f} get {t['market']['get']:.0f})  lineup {t['partner_week']:+.0f}/wk")


if __name__ == '__main__':
    import sys
    main(*sys.argv[1:])
