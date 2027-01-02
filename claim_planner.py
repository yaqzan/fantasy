"""Week plan for a Yahoo daily-lineup points league: every add, drop, IL move and claim day for the rest of the week.

One MILP (scipy.optimize.milp / HiGHS) per activation day of each healthy IL player; the plan with the best expected
FPTS wins, then the repo's own `Week.team` + `category_win_chances` re-score it (and the no-moves roster) for the
page. Read-only: nothing is written to the DB. The math (corrected layer weights, the IL freeze, penalties) is in
`.claude/docs/lineup-optimizer.md` "Week plan (claim_planner.py)".

    python claim_planner.py [league] [timeframe]
"""
from __future__ import annotations

import copy
import itertools
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, asdict
from datetime import date, datetime, timedelta
import json
from typing import Optional

import numpy as np
from scipy.optimize import milp, LinearConstraint, Bounds
from scipy.sparse import coo_matrix

WAIT = 0.5     # FPTS per day an add waits past the first day he can be claimed: a rival may take him (top-10 free agent ~9% a day x ~5 FPTS lost)
EPS = 0.1      # FPTS per day earlier, on drops (a drop with no add behind it goes late; under WAIT, so an add's drop goes with it)
EPS_D = 0.5    # FPTS per drop (no gratuitous drops)
EPS_IL = 0.25  # FPTS per IL move (> EPS, so an OUT player is not shuffled out of IL just to drop him a day later)
BASE_POSITIONS = ('PG', 'SG', 'SF', 'PF', 'C')
LINEUP_TTL = 1800   # Yahoo's stored per-date lineups: one burst per 30 minutes
PLAN_TTL = 60       # a whole plan, per (league, week, timeframe)
SOLVE_BUDGET = 8.0  # wall-clock seconds for the activation-day search (solve)
FULL_ENUM = 60      # activation-day combinations up to which solve tries every one


# ---------------------------------------------------------------- instance

@dataclass
class PlayerData:
    """One player: my roster + IL + candidate free agents. v[t] = expected FPTS if he STARTS on day t (FPTS x his
    doubtful factor on his next game x his chance back if OUT (Week.returning); 0 with no open game or OUT all week); the flat availability (0.86, today 0.99) lives in the layer weights,
    his own play rate over it (`rate`) in v.
    lk: his team's day-0 game is under way (no drop / IL move today). first_add: first day index a claim can land."""
    team: str = ''
    fpts: float = 0.0
    zscore: float = 0.0
    elig: list = field(default_factory=list)
    owned: bool = False
    il: bool = False
    undroppable: bool = False
    out: bool = False
    il_ok: bool = False   # may sit in IL: Yahoo tags him O/INJ/Q/D/P (owner 2026-11-16: any tag is IL-eligible, not a violation)
    il_until: Optional[int] = None   # il_ok only before this day: his first game at RETURN_MIN_CHANCE+ (Week.returning); None = all week
    game: list = field(default_factory=list)
    v: list = field(default_factory=list)
    doubt: float = 1.0
    lk: bool = False
    live_share: float = 0.0
    locked_start: bool = False
    first_add: Optional[int] = None
    has_stats: bool = True
    mf: list = field(default_factory=list)   # per day: role_minutes factor (that night's expected minutes / usual); [] = 1.0
    keep: float = 0.0   # FPTS of holding him past this week (keep_values): earned if he is mine at the week's end
    back: list = field(default_factory=list)   # OUT and expected back (Week.returning): per day his chance to play; [] = none

    fringe: float = 1.0   # today only: his chance to play today / TODAY_AVAILABILITY (player_stats.today_chance; under 1 = a low-minutes player)
    rate: list = field(default_factory=list)   # per day: his own play rate / the flat availability (Week.avail_scale); [] = 1.0

    def f(self, t):
        return self.mf[t] if self.mf else 1.0

    def plays(self, t):
        """His chance to play day t if his team plays, over the layer weights' availability: 1 healthy (x his own `rate`), 0 OUT
        for the week, Week.returning's chance when back."""
        known = (self.fringe if t == 0 else 1.0) * (self.rate[t] if self.rate else 1.0)
        if not self.out:
            return known
        return self.back[t] * known if self.back else 0.0


@dataclass
class Instance:
    """My week frozen at one moment; day index t = 0 is today. stored_lineup[t] = Yahoo's stored starters for days[t]
    (played on frozen days). healthy_in_il: IL players who are not OUT (they freeze the lineup and block adds)."""
    league: str = ''
    week_start: str = ''
    week_end: str = ''
    suffix: str = '_projected'
    days: list = field(default_factory=list)
    slots: list = field(default_factory=list)
    open_slots: list = field(default_factory=list)
    n_slots: list = field(default_factory=list)
    players: dict = field(default_factory=dict)
    stored_lineup: list = field(default_factory=list)
    stored_source: str = 'yahoo'
    healthy_in_il: list = field(default_factory=list)
    claims_left: int = 5
    N: int = 13
    K: int = 3
    avail: float = 0.86
    cover: float = 0.86   # the chance a better player plays, for the bench's layer weights: avail x my healthy active players' mean own rate over their games
    today_weights: list = field(default_factory=list)   # day 0 is today: lineup weight per rank (today_layer_weights); [] = the flat model
    my_carried: float = 0.0
    live_const: float = 0.0
    opp_mean: float = 0.0
    opp_var: float = 0.0
    notes: list = field(default_factory=list)
    contested: list = field(default_factory=list)   # waiver players above the market cutoff: planned, their add a FAAB bid (build_instance)

    @property
    def T(self):
        return len(self.days)

    def free_agents(self):
        return [p for p, d in self.players.items() if not d.owned]

    def to_json(self):
        return json.dumps(asdict(self), indent=1, sort_keys=True)


@dataclass
class Plan:
    """moves: [{'t', 'type': add|drop|il_in|il_out, 'player'}] in execution order within a day (drop, il_out, il_in,
    add). frozen[t]: a healthy player is still in IL that day. objective: model FPTS less the tie-break penalties."""
    moves: list = field(default_factory=list)
    lineups: list = field(default_factory=list)
    frozen: list = field(default_factory=list)
    objective: float = 0.0
    model_fpts: float = 0.0
    meta: dict = field(default_factory=dict)


def states(inst: Instance, plan: Plan):
    """[(owned set, IL set)] after each day's moves, replaying `plan.moves` from the instance's start state."""
    owned = {p for p, d in inst.players.items() if d.owned}
    il = {p for p, d in inst.players.items() if d.il}
    out, by_day = [], {}
    for m in plan.moves:
        by_day.setdefault(m['t'], []).append(m)
    for t in range(inst.T):
        for m in by_day.get(t, []):
            p, kind = m['player'], m['type']
            if kind == 'add':
                owned.add(p)
            elif kind == 'drop':
                owned.discard(p)
                il.discard(p)
            elif kind == 'il_in':
                il.add(p)
            elif kind == 'il_out':
                il.discard(p)
        out.append((set(owned), set(il)))
    return out


# ---------------------------------------------------------------- Yahoo's stored lineups (cached, one burst)

_lineups = {}                      # (yahoo league id, team id, date) -> (fetched at, {norm name: (name, slot, status, elig)})
_lineups_lock = threading.Lock()   # one burst at a time; a second caller waits and reads the cache


def yahoo_lineups(lg, days):
    """[{norm name: (display name, slot, status, eligible)}] per day from Yahoo's stored per-date roster, or None."""
    if lg.platform != 'yahoo':
        return None
    from fantasy_team_helper import get_team_by_abv
    import pull_yahoo as py
    from projections import norm_name
    team = get_team_by_abv(lg, lg.my_team)
    if team is None or not team.platform_team_id:
        return None
    key = f'nba.l.{lg.platform_league_id}.t.{team.platform_team_id}'

    def one(d):
        root = py.fetch(f'team/{key}/roster;date={d.isoformat()}')
        day = {}
        for p in root.iter(f"{{{py.NS['y']}}}player"):
            name = py._text(p, 'y:name/y:full')
            day[norm_name(name)] = (name, py._text(p, 'y:selected_position/y:position'), py._text(p, 'y:status'),
                                    [e.text for e in p.findall('y:eligible_positions/y:position', py.NS)])
        return day

    with _lineups_lock:
        now = time.time()
        missing = [d for d in days if now - _lineups.get((key, d), (0, None))[0] >= LINEUP_TTL]
        if missing:
            try:
                with ThreadPoolExecutor(max_workers=4) as pool:
                    got = list(pool.map(one, missing))
            except (Exception, SystemExit) as e:   # pull_yahoo raises SystemExit on a login error
                print(f'yahoo stored lineups: {e}')
                return None
            for d, day in zip(missing, got):
                _lineups[(key, d)] = (now, day)
        return [_lineups[(key, d)][1] for d in days]


# ---------------------------------------------------------------- instance building (the live state, read-only)

def load_week(lg, week_start, week_end, timeframe=None):
    """(Week, suffix) for a league-week: the repo's own objects."""
    import lineup_optimizer as lo
    from player_stats import default_stat_type
    return lo.Week(lg, week_start, week_end), lo.timeframe_suffix(timeframe or default_stat_type(lg))


def select_pool(inst, mult=1.0):
    """The candidate pool, in place: keep the free agents that are, for some base position and some day t, among the
    top round((C + 9) x mult) addable free agents by v[t] (that day) OR by sum_{t' >= t} v[t'] + keep (what adding
    him on t is worth: a multi-game streamer who tops no single day, or a keeper). Returns the kept names."""
    k = int(round((inst.claims_left + 9) * mult))
    fa = {p: d for p, d in inst.players.items() if not d.owned}
    chosen = set()
    for t in range(inst.T):
        rest = {p: sum(d.v[t:]) + d.keep for p, d in fa.items()}
        for pos in BASE_POSITIONS:
            ok = [p for p, d in fa.items() if d.first_add is not None and d.first_add <= t and pos in d.elig]
            chosen.update(sorted((p for p in ok if fa[p].v[t] > 0), key=lambda p: (-fa[p].v[t], p))[:k])
            chosen.update(sorted((p for p in ok if rest[p] > 0), key=lambda p: (-rest[p], p))[:k])
    for p in fa:
        if p not in chosen:
            del inst.players[p]
    return chosen


KEEP_WEEK_WEIGHTS = (1.0, 0.5, 0.35, 0.25)   # the next four fantasy weeks' games count this much (owner 2026-12-25: a stash is an investment)
AVG_WEEK_GAMES = 3.5      # NBA games per team-week (82 over ~23.5 weeks): a week whose schedule is not stored yet


def keep_of(fpg, plays, repl):
    """Keep value: (his FPTS per game - the replacement's, floored at 0) x the games he is expected to play past
    this week (plays = the chance he plays each team game, times its week's weight). A game he misses costs nothing: he sits in IL."""
    return max(fpg - repl, 0.0) * sum(plays)


def keep_weeks(lg, week_start):
    """[(start, end)] of the fantasy weeks the keep value looks at (one per KEEP_WEEK_WEIGHTS entry, fewer at the season's
    end); a 2-week matchup counts its first seven days only."""
    from fantasy_team_helper import get_next_week_dates
    weeks, ws = [], week_start
    for _ in KEEP_WEEK_WEIGHTS:
        ws, we = get_next_week_dates(lg, ws)
        if ws is None:
            break
        weeks.append((ws, min(we, ws + timedelta(days=6))))
    return weeks


def keep_values(lg, week, suffix, names, notes, weights=None):
    """{name: keep}: what holding each of `names` past this week is worth, in the plan's units (FPTS): keep_of over
    his team's games in the next four fantasy weeks (weighted KEEP_WEEK_WEIGHTS) (league schedule). The chance he plays a game is
    role_minutes Season.p_out's (ESPN return dates, Yahoo's status, his absence streak; k = team games from today).
    Replacement = the claims_per_week-th best healthy free agent's FPTS per game (the worst of one week's claims), among
    the free agents who fill one of his slots when the league has positional slots.
    No next week in the schedule (the season's last week) = {}: pure streaming. `weights`: one per keep week (default
    KEEP_WEEK_WEIGHTS; week_plan passes them scaled by each week's stakes, `stake_ratios`)."""
    import role_minutes
    import daily_leaders
    from fantasy_team_helper import get_available_players
    from leagues import slot_reach
    weights = tuple(weights) if weights else KEEP_WEEK_WEIGHTS
    weeks = keep_weeks(lg, week.week_start)
    if not weeks:
        notes.append('keep values off: no next fantasy week in the league schedule (the last week of the season, or this week is not in it)')
    today = daily_leaders.nba_today()
    s = role_minutes.season(today) if weeks else None
    if s is None:
        if weeks:
            notes.append('keep values off: the role_minutes season model could not be built')
        return {}
    ctx = role_minutes.context(today, {})
    stats = week.stats
    stored = {d for t in set(s.abv_of_full.values()) for d in s.schedule(t)}
    missing = [i for i, (a, b) in enumerate(weeks) if not any(a <= d <= b for d in stored)]
    if missing:
        notes.append(f'NBA schedule not stored for {len(missing)} of the next {len(weeks)} weeks: keep values assume '
                     f'{AVG_WEEK_GAMES} games there at his rest-of-season share')
    fpg = lambda p: float(stats[p].get(f'FPTS{suffix}') or 0.0)  # noqa: E731

    def plays(p):
        st = stats[p]
        team = s.abv_of_full.get(st.get('TEAM'))
        out = [weights[i] * AVG_WEEK_GAMES * (st.get('ROS_SHARE') or 0.0) for i in missing]
        for k, d in enumerate(s.schedule(team), 1):
            if d > weeks[-1][1]:
                break
            for i, (a, b) in enumerate(weeks):
                if a <= d <= b:
                    out.append(weights[i] * (1.0 - s.p_out(st.get('NBA_ID'), team, d, k, ctx)))
        return out

    C = lg.claims_per_week
    free = get_available_players(lg, stats)
    reach = lambda p: set(stats[p].get('Reach') or slot_reach(stats[p].get('Positions') or ())) - {'UTIL'}  # noqa: E731

    def repl_of(slots):
        """The C-th best healthy free agent's FPTS/g among those who fill one of `slots` (all of them when empty)."""
        per_game = sorted((fpg(q) for q in free if not slots or reach(q) & slots), reverse=True)
        return per_game[min(C, len(per_game)) - 1] if per_game else 0.0

    # Positional leagues: a player's replacement must fill a slot he fills (owner 2026-11-22: the plan dropped Turner, C,
    # over Green, a wing, while the wire's 5th-best C was 20.5 FPTS/g against 24.9 overall). Leagues without positions: one level.
    positional = any(s != 'UTIL' for s in lg.slots)
    cache = {}

    def repl_for(p):
        key = frozenset(reach(p)) if positional else frozenset()
        if key not in cache:
            cache[key] = repl_of(key)
        return cache[key]
    return {p: keep_of(fpg(p), plays(p), repl_for(p)) for p in names if p in stats}


def build_instance(lg, week, suffix, opp, roster_il=None, keep_weights=None, clear_returned=False, title=None, title_fpts=None):
    """The live Instance for my team's week, through the repo's own Week (`week`, already loaded). `roster_il`: (active, IL)
    to start from instead of today's (next week's plan continues from this week's end state). `keep_weights`: keep_values'
    per-week weights (week_plan's stakes); None = KEEP_WEEK_WEIGHTS. clear_returned: the week plan's rule for a week
    that starts after today (below); off for the trade finder."""
    import lineup_optimizer as lo
    from fantasy_team_helper import claims_left
    from leagues import slot_reach
    from projections import norm_name
    from player_stats import AVAILABILITY, TODAY_AVAILABILITY, today_chance
    notes = []
    start = week.start_day
    days = []
    d = start
    while d <= week.week_end:
        days.append(d)
        d += timedelta(days=1)
    T = len(days)
    roster, il = roster_il if roster_il else lo._active_roster(lg)
    owned_all = roster + il
    C = claims_left(lg, week.week_start)
    stats = week.stats
    import keepers
    undroppable = keepers.undroppable(lg, stats)   # flags + the calculated keep rule (keepers.py)
    tipped = week.actual.tipped if week.actual else set()
    weights = week.day_weights or {}
    tagged = lo._injury_statuses(owned_all)   # Yahoo's tag per player: any of O/INJ/Q/D/P keeps him IL-legal
    # A week that starts after today (a continued plan): a player ESPN expects back before its first day will have lost
    # Yahoo's tag by then, so he can't be parked in IL on today's tag (2026-12-10: Paul Reed, back Dec 13, sat in IL for
    # free through the next two weeks' plans). He keeps his per-game return chance (Week.returning). The date can slip:
    # the tag goes only when his chance to play the week's first game is RETURN_MIN_CHANCE or more, the same line that
    # counts that game in his value (below it he stays IL-parkable instead of the card activating an injured player).
    import daily_leaders
    cleared = set()
    today = daily_leaders.nba_today()

    def first_game_chance(p):
        r = week.returning.get(p) or {}
        first = min((d for d in r if d >= start), default=None)
        return r.get(first, 0.0)
    if clear_returned and start > today:   # a date already passed with him still Out is stale: keep his tag
        cleared = {p for p, d in (getattr(week, 'return_dates', None) or {}).items()
                   if today <= d <= start and first_game_chance(p) >= lo.RETURN_MIN_CHANCE}
    mfac = week.points_factor(suffix)   # role_minutes: each day's factor on his FPTS, so v[t] (and the judge) see it

    # today's canon: who already played / is playing in a counted slot (Week.team's locked / taken)
    lines = week.canon.lines.get(week.my_canon) if (week.canon and week.my_canon) else None
    mine_nn = {norm_name(p): p for p in owned_all}
    counted_today = set()
    no_canon_today = False
    if lines is not None and days and days[0] in lines:
        counted_today = {mine_nn.get(nn, lines[days[0]][nn]['name']) for nn in lines[days[0]]}
        if days[0] == today:
            counted_today |= set(week.waiting_starters(week.my_canon, owned_all))
    elif week.actual:
        notes.append('no canon for today: taken/locked from the best-fit guess (week_actuals.lineup_of)')
        from week_actuals import lineup_of
        week.team(roster, suffix, owned_all)
        counted_today = set(lineup_of(week.actual, owned_all, suffix).get(days[0], ()))
        no_canon_today = bool(days) and days[0] == today

    # the judge's view of the whole week (carried FPTS; the opponent's totals)
    mine = week.team(roster, suffix, owned_all)
    carried = (mine.carried or {}).get('FPTS', 0.0)
    label, theirs = week.opponent(opp, suffix)
    if theirs is None:
        theirs = mine.totals
        notes.append('no opponent: judged against a copy of my team (repo convention)')

    # Yahoo stored lineups per remaining date
    ylu = None if roster_il else yahoo_lineups(lg, days)   # a continued plan starts from a roster Yahoo does not have yet
    stored_source = 'yahoo'
    if roster_il:
        stored_source = 'continued'
    elif ylu is None:
        stored_source = 'copied'
        notes.append('Yahoo stored lineups unavailable: today\'s best-fit lineup copied forward (NOT Yahoo\'s)')
    yahoo_name = {}   # norm name -> repo name
    stored = []
    if ylu:
        for t, day in enumerate(ylu):
            lu = {}
            for nn, (name, slot, status, elig) in day.items():
                repo = mine_nn.get(nn)
                if repo is None:
                    repo = name
                    if t == 0:
                        notes.append(f'Yahoo has {name} ({slot}) on my roster, the DB does not (stale sync?)')
                yahoo_name[nn] = repo
                if slot not in ('BN', 'IL', 'IL+', 'NA', ''):
                    lu[repo] = 'UTIL' if slot == 'Util' else slot
            stored.append(lu)
        for p in owned_all:
            if norm_name(p) not in ylu[0]:
                notes.append(f'DB has {p} on my roster, Yahoo today does not (stale sync?)')
        y_il = {yahoo_name[nn] for nn, row in ylu[0].items() if row[1] in ('IL', 'IL+')}
        if y_il != set(il):
            notes.append(f'IL differs: DB {sorted(il)} vs Yahoo {sorted(y_il)}')
    else:
        lu0 = {p: s for p, s in lo.best_starters(lg, [p for p in roster if p not in week.injured], stats, suffix).items()}
        stored = [dict(lu0) for _ in days]
    if no_canon_today:   # the guess sees only players with a line: a starter whose game tipped holds his slot from Yahoo's stored lineup
        started = lambda team: (team, today) in tipped or week.actual.left.get((team, today)) == 0   # Week.waiting_starters
        playing = {p for p in owned_all if p in stats and started(stats[p]['TEAM'])}
        if ylu:
            counted_today = {p for p in stored[0] if p in playing}
        elif playing:
            notes.append('no canon for today and no stored lineup: a starter whose game tipped with no line yet may read as an open slot')
    taken0 = len(counted_today)

    # open slots today: the slots not held by a player whose game already started
    slots = list(lg.slots)
    open0 = list(slots)
    if stored and days:
        for p in counted_today:
            s = stored[0].get(p)
            if s in open0:
                open0.remove(s)
            else:
                notes.append(f'{p} counted today but not in a stored starting slot: a UTIL slot assumed taken')
                for alt in ('UTIL',) + tuple(slots):
                    if alt in open0:
                        open0.remove(alt)
                        break
    if len(open0) != len(slots) - taken0:
        notes.append(f'open slots today {len(open0)} != 9 - taken {taken0}: using 9 - taken for n_0')
        open0 = open0[:max(len(slots) - taken0, 0)]
    open_slots = [open0] + [list(slots) for _ in days[1:]]

    def next_game(p, first):
        team = stats[p]['TEAM']
        return min((d for d in week.remaining.get(team, {}) if not (first and d < first)), default=None)

    def pdata(p, owned):
        s = stats.get(p)
        if s is None:
            return PlayerData(owned=owned, il=p in il, undroppable=p in undroppable, has_stats=False,
                              game=[False] * T, v=[0.0] * T, elig=['UTIL'])
        team = s['TEAM']
        fpts = float(s.get(f'FPTS{suffix}', 0) or 0)
        out = p in week.injured
        elig = set(s.get('Reach') or slot_reach(s.get('Positions') or ()))
        for lu in stored:
            if p in lu:
                elig.add(lu[p])
        first_add = None
        if not owned:
            first = week.first_claim_day(p)
            first_add = next((t for t, d in enumerate(days) if d >= first), None)
        doubt = week.doubtful.get(p, 1.0)
        nxt = next_game(p, None if owned else week.first_claim_day(p)) if doubt < 1 else None
        game, v = [], []
        mfp = mfac.get(p, {})
        mf = [mfp.get(d, 1.0) for d in days] if mfp else []
        ret = week.returning.get(p) if out else None
        back = [ret.get(d, 0.0) for d in days] if ret else []
        fringe = today_chance(s) / TODAY_AVAILABILITY if days and days[0] == today else 1.0
        if out and not owned:   # an Out free agent: from his first game back (Week.available)
            first_add = next((t for t, d in enumerate(days) if d in week.add_games(p)), None)
        own = week.avail_scale.get(p)
        rate = [own.get(d, 1.0) for d in days] if own else []
        for t, d in enumerate(days):
            open_game = d in week.remaining.get(team, {}) and (team, d) not in tipped
            game.append(bool(open_game))
            plays = ((back[t] if back else 0.0) if out else 1.0) * (fringe if t == 0 else 1.0) * (rate[t] if rate else 1.0)   # PlayerData.plays
            val = fpts * (doubt if d == nxt else 1.0) * (mf[t] if mf else 1.0) * plays if open_game else 0.0
            v.append(max(val, 0.0))
        lk = bool(days) and (team, days[0]) in tipped
        live_share = weights.get((team, days[0]), 1.0) if lk else 0.0
        locked_start = lk and p in counted_today
        return PlayerData(team=team, fpts=fpts, zscore=float(s.get(f'Z-SCORE{suffix}', 0) or 0), elig=sorted(elig),
                          owned=owned, il=p in il, undroppable=owned and p in undroppable, out=out,
                          il_ok=(out or p in tagged) and p not in cleared, game=game, v=v,
                          # Yahoo drops his tag once he is back: no IL from his first game he likely plays
                          il_until=next((t for t, c in enumerate(back) if c >= lo.RETURN_MIN_CHANCE), None),
                          doubt=doubt, lk=lk, live_share=live_share, locked_start=locked_start, first_add=first_add, mf=mf,
                          back=back, fringe=fringe, rate=rate)

    players = {p: pdata(p, True) for p in owned_all}
    for p in (stored[0] if stored else {}):
        if p not in players:
            players[p] = PlayerData(owned=True, has_stats=p in stats, game=[False] * T, v=[0.0] * T, elig=['UTIL', stored[0][p]])
            notes.append(f'{p}: in Yahoo\'s lineup, not in the DB roster: present with v=0')
    on_waivers = {p for p, d in week.waivers.items() if d >= week.start_day}   # on waivers through his clear date (get_waiver_dates); a future week compares against its own first day
    fa = week.free_agents(suffix)
    fpg_of = lambda p: float(stats[p].get(f'FPTS{suffix}') or 0.0) if p in stats else 0.0  # noqa: E731
    # The market: the best player nobody has claimed off the wire, and the spread down to the claims_per_week-th best (the
    # band the league leaves alone: Wagler 26.3 down to 23.9, 2026-11-08). A player on waivers more than one band ABOVE the
    # market (PJ Washington 33.5 > 26.3 + 2.4) is wanted by other teams: he is still planned from his clearing date, but
    # `contested` marks his add as a FAAB bid; one inside or just above it (Aldama 27.3, Kuzma 26.9) is planned with no bid
    # flag. Every waiver player is plannable from his clearing date (pdata's first_add). The same cutoff protects other teams'
    # players (the trade finder plans every roster) and a continued plan's pickups; my own DB roster uses keepers.keep_rule
    # instead (owner 2026-12-08: the cutoff protected streamers like Green; recent form and a trade count).
    open_fpg = sorted((fpg_of(p) for p in fa if p not in on_waivers and p not in week.injured), reverse=True)
    market = open_fpg[0] if open_fpg else 0.0
    band = market - open_fpg[min(lg.claims_per_week, len(open_fpg)) - 1] if open_fpg else 0.0
    contested = []
    for p in fa:
        if p in on_waivers and fpg_of(p) > market + band:
            contested.append(p)   # planned, but a bid: other teams want him too
        if p not in players:   # a continued plan's pickups are still free agents in the DB
            players[p] = pdata(p, False)
    mine_db = set(lo.get_all_my_team_players(lg))
    for p, d in players.items():   # everyone else's (the trade finder plans every roster; my pickups in a continued plan): the market rule
        if d.owned and p not in mine_db and market > 0 and fpg_of(p) > market + band:
            d.undroppable = True
    if title is not None:   # the season view (title_odds.values): what each is worth in title chance, in this week's FPTS
        for p, d in players.items():
            d.keep = title_fpts * 100 * max(title.get(p, 0.0), 0.0)
    else:
        for p, k in keep_values(lg, week, suffix, list(players), notes, keep_weights).items():
            players[p].keep = k
    live_const = sum(d.fpts * d.live_share for d in players.values() if d.locked_start)
    inst = Instance(league=lg.id, week_start=week.week_start.isoformat(), week_end=week.week_end.isoformat(),
                    suffix=suffix, days=[d.isoformat() for d in days], slots=slots, open_slots=open_slots,
                    n_slots=[len(s) for s in open_slots], players=players, stored_lineup=stored,
                    stored_source=stored_source,
                    healthy_in_il=sorted(p for p in il if p in players and not players[p].il_ok),
                    claims_left=C, N=lg.roster_size, K=lg.il_slots, avail=AVAILABILITY, my_carried=carried, live_const=live_const,
                    opp_mean=theirs['FPTS'][0], opp_var=theirs['FPTS'][1], notes=notes, contested=contested)
    inst.titled, inst.title_fpts = title is not None, title_fpts
    later = range(1 if days and days[0] == today else 0, T)   # today has its own weights
    own = [d.rate[t] if d.rate else 1.0 for d in players.values() if d.owned and not d.il and not d.out for t in later if d.game[t]]
    inst.cover = AVAILABILITY * sum(own) / len(own) if own else AVAILABILITY
    if days and days[0] == today:
        inst.today_weights = today_layer_weights(inst)
    select_pool(inst)
    return inst, label


# ---------------------------------------------------------------- the MILP

def today_layer_weights(inst):
    """Day 0 = today, absences known: w_r = TODAY_AVAILABILITY x P(fewer than n_0 of my r best active players play), each at
    his own chance (his tag; the judge's rule, player_stats.lineup_chances). v[0] already carries a player's own tag. Ranks
    past my roster count as healthy players."""
    from player_stats import TODAY_AVAILABILITY as a, lineup_chances
    n = inst.n_slots[0]
    if n <= 0:
        return []
    mine = [(d.fpts * d.f(0), d.v[0]) for d in inst.players.values() if d.owned and not d.il and d.v[0] > 0]
    plays = [a * v / full for full, v in sorted(mine, reverse=True)][:inst.N]
    plays += [a] * (inst.N - len(plays))
    return [a * c / p for c, p in zip(lineup_chances(plays, n), plays)]


def layer_coefs(n, R, avail, weights=None, cover=None):
    """{k: c_k} for k = 1..R, c_k = w_{k-1} - w_k with w_r = avail x P(fewer than n of r better players play, each at `cover`,
    default avail; at avail that is _lineup_chance(r, n, avail)) and w_R := 0.
    sum_r w_r v_(r) (r < R, v sorted descending, zeros allowed) == sum_k c_k * (sum of the top k).
    `weights`: w_0..w_{R-1} to use instead (today_layer_weights)."""
    from player_stats import _lineup_chance
    if n <= 0:
        return {}
    cover = cover or avail
    w = list(weights or [_lineup_chance(r, n, cover) * avail / cover for r in range(R)]) + [0.0]
    return {k: w[k - 1] - w[k] for k in range(1, R + 1) if abs(w[k - 1] - w[k]) > 1e-15}


# HiGHS runs only on these threads, which live as long as the process. scipy's Windows wheel corrupts the heap when a thread
# that ran milp ends (HiGHS #3904: 0xC0000005 later, anywhere), so no request or pool thread may call it.
_solver = ThreadPoolExecutor(max_workers=4, thread_name_prefix='milp')


class _Model:
    """A tiny sparse MILP builder: named variables, rows, objective."""

    def __init__(self):
        self.idx, self.lb, self.ub, self.integ, self.obj = {}, [], [], [], []
        self.rows, self.rlb, self.rub = [], [], []

    def var(self, key, lb=0.0, ub=1.0, integer=True, obj=0.0):
        self.idx[key] = len(self.lb)
        self.lb.append(lb)
        self.ub.append(ub)
        self.integ.append(1 if integer else 0)
        self.obj.append(obj)
        return self.idx[key]

    def add_obj(self, key, c):
        self.obj[self.idx[key]] += c

    def row(self, terms, lb=-np.inf, ub=np.inf):
        cols = {}
        for k, c in terms:
            j = k if isinstance(k, int) else self.idx[k]
            cols[j] = cols.get(j, 0.0) + c
        self.rows.append(cols)
        self.rlb.append(lb)
        self.rub.append(ub)

    def solve(self, time_limit=60):
        n = len(self.lb)
        r, c, v = [], [], []
        for i, cols in enumerate(self.rows):
            for j, x in cols.items():
                r.append(i)
                c.append(j)
                v.append(x)
        A = coo_matrix((v, (r, c)), shape=(len(self.rows), n)).tocsr()
        cons = [LinearConstraint(A, np.array(self.rlb), np.array(self.rub))] if self.rows else []
        return _solver.submit(milp, c=-np.array(self.obj), constraints=cons, integrality=np.array(self.integ),
                              bounds=Bounds(np.array(self.lb), np.array(self.ub)),
                              options={'time_limit': time_limit, 'mip_rel_gap': 1e-9, 'disp': False}).result()


DOUBT_SEP = '\x00'   # '<name>\x00<day>': one copy of a doubtful free agent per next game (_split_doubtful)


def _split_doubtful(inst):
    """(players, alias): each doubtful free agent becomes one candidate per game g he can still be added before,
    addable only on the days whose next game is g (first_add..last_add), with the doubt factor on g. A Q/D status is
    about his NEXT game, so it lands on his first game after the day he is actually added (the judge's rule), not
    on the first game after his earliest add day. A day-0 game under way counts as his next game, as in the judge.
    alias maps a copy's key to his name; at most one copy is added (one add per player, _solve_one)."""
    T = inst.T
    players, alias = {}, {}
    for p, d in inst.players.items():
        if d.owned or d.doubt >= 1 or d.first_add is None:
            players[p] = d
            continue
        games = [t for t in range(T) if d.game[t] or (t == 0 and d.lk)]
        prev, copies = -1, []
        for g in games:
            lo, hi = max(prev + 1, d.first_add), g
            prev = g
            if lo > hi:
                continue
            c = copy.copy(d)
            c.first_add, c.last_add, c.open_add = lo, hi, d.first_add   # open_add: waiting counts from his real first day
            c.v = [max(d.fpts * (d.doubt if t == g else 1.0) * d.f(t) * d.plays(t), 0.0) if d.game[t] else 0.0 for t in range(T)]
            copies.append((g, c))
        if len(copies) <= 1:      # one window: his v already carries the factor on that game
            players[p] = d
            continue
        for g, c in copies:
            players[f'{p}{DOUBT_SEP}{g}'] = c
            alias[f'{p}{DOUBT_SEP}{g}'] = p
    return players, alias


def _solve_one(inst: Instance, C, dstar, positions=False, time_limit=60, alias=None, who=None):
    """One MILP with the healthy IL players' activation days fixed (dstar {q: day index, T = never}). Plan or None.
    alias {key: name}: the copies of one doubtful free agent (_split_doubtful); at most one of them is added.
    who ({player added: day index}, {player dropped: day index}): exactly these moves, a day of None = the best one (IL moves
    stay free); who None = anyone."""
    alias = alias or {}
    P, T, N, K, a_ = inst.players, inst.T, inst.N, inst.K, inst.avail
    names = list(P)
    healthy = list(inst.healthy_in_il)
    for q in healthy:   # a doubtful IL player's factor sits on his first game from his activation day (the judge's)
        d = P[q]
        if d.doubt < 1 and dstar.get(q, T) < T:
            g = next((t for t in range(dstar[q], T) if d.game[t] or (t == 0 and d.lk)), None)
            if P is inst.players:
                P = dict(P)
            P[q] = copy.copy(d)
            P[q].v = [max(d.fpts * (d.doubt if t == g else 1.0) * d.f(t) * d.plays(t), 0.0) if d.game[t] else 0.0
                      for t in range(T)]
    frozen = [any(t < dstar.get(q, T) for q in healthy) for t in range(T)]
    m = _Model()

    def addable(p, t):
        d = P[p]
        last = getattr(d, 'last_add', None)
        return ((not d.owned) and d.first_add is not None and t >= d.first_add and not frozen[t]
                and (last is None or t <= last))

    # --- variables: o owned, a added, d dropped, i in IL, g an IL move (penalised)
    for p in names:
        d = P[p]
        if not d.owned and d.first_add is None:
            continue
        for t in range(T):
            lb, ub = 0.0, 1.0
            if d.owned and d.undroppable:
                lb = 1.0
            if d.owned and t == 0 and d.lk:
                lb = ub = 1.0
            if not d.owned and (d.first_add is None or t < d.first_add):
                ub = 0.0
            if p in healthy and t < dstar[p]:
                lb = ub = 1.0
            m.var(('o', p, t), lb, ub)
            if addable(p, t):
                m.var(('a', p, t), obj=-WAIT * (t - getattr(d, 'open_add', d.first_add)))
            if not (d.owned and d.undroppable):
                m.var(('d', p, t), 0.0, 1.0, integer=False, obj=-(EPS_D + EPS * (T - 1 - t)))
            if d.owned and (d.il or d.il_ok):
                lb, ub = 0.0, 1.0
                if t == 0 and d.lk:
                    lb = ub = 1.0 if d.il else 0.0
                if p in healthy:
                    lb = ub = 1.0 if t < dstar[p] else 0.0
                elif d.il_until is not None and t >= d.il_until and not (t == 0 and d.lk) and not frozen[t]:
                    ub = 0.0   # back from injury: out of IL (a frozen day moves nobody: he leaves when it ends)
                m.var(('i', p, t), lb, ub)
                m.var(('g', p, t), 0.0, 1.0, integer=False, obj=-EPS_IL)

    def has(key):
        return key in m.idx

    def act(p, t):
        """[(key, coef)] of o - i."""
        terms = [(('o', p, t), 1.0)]
        if has(('i', p, t)):
            terms.append((('i', p, t), -1.0))
        return terms

    pl = [p for p in names if has(('o', p, 0))]
    # --- constraints
    for p in pl:
        d = P[p]
        for t in range(T):
            prev_o = 1.0 if d.owned else 0.0
            if d.owned:
                if t > 0:   # no re-add: o[t] <= o[t-1]
                    m.row([(('o', p, t), 1.0), (('o', p, t - 1), -1.0)], ub=0.0)
            else:           # o[t] - o[t-1] <= a[t]
                terms = [(('o', p, t), 1.0)] + ([(('o', p, t - 1), -1.0)] if t > 0 else [])
                if has(('a', p, t)):
                    terms.append((('a', p, t), -1.0))
                    m.row([(('a', p, t), 1.0), (('o', p, t), -1.0)], ub=0.0)    # an add owns him that day
                m.row(terms, ub=0.0)
            if has(('d', p, t)):   # d[t] >= o[t-1] - o[t]
                if t == 0:
                    m.row([(('d', p, 0), 1.0), (('o', p, 0), 1.0)], lb=prev_o)
                else:
                    m.row([(('d', p, t), 1.0), (('o', p, t), 1.0), (('o', p, t - 1), -1.0)], lb=0.0)
            if has(('i', p, t)):
                m.row([(('i', p, t), 1.0), (('o', p, t), -1.0)], ub=0.0)          # i <= o
                prev_i = [(('i', p, t - 1), -1.0)] if t > 0 else []
                i0 = 1.0 if (t == 0 and d.il) else 0.0
                if has(('g', p, t)):
                    m.row([(('g', p, t), 1.0), (('i', p, t), -1.0)] + [(k, -c) for k, c in prev_i], lb=-i0)
                    # an exit counts only when it is not a drop: g >= i[t-1] - i[t] - (o[t-1] - o[t])
                    if t > 0:
                        m.row([(('g', p, t), 1.0), (('i', p, t), 1.0), (('i', p, t - 1), -1.0),
                               (('o', p, t - 1), 1.0), (('o', p, t), -1.0)], lb=0.0)
                    else:
                        m.row([(('g', p, 0), 1.0), (('i', p, 0), 1.0), (('o', p, 0), -1.0)], lb=i0 - 1.0)
                # enter IL only if OUT: i[t] - i[t-1] <= OUT
                m.row([(('i', p, t), 1.0)] + prev_i, ub=(1.0 if d.il_ok else 0.0) + i0)
                if frozen[t]:
                    # frozen: no IL entries (i[t] <= i[t-1]) ...
                    m.row([(('i', p, t), 1.0)] + prev_i, ub=i0)
                    # ... and an IL player leaves only by being dropped: i[t-1] - i[t] <= o[t-1] - o[t]
                    if t > 0:
                        m.row([(('i', p, t), 1.0), (('i', p, t - 1), -1.0), (('o', p, t), -1.0), (('o', p, t - 1), 1.0)], lb=0.0)
                    else:   # i0 - i[0] <= 1 - o[0]
                        m.row([(('i', p, 0), 1.0), (('o', p, 0), -1.0)], lb=i0 - 1.0)
        if not d.owned:
            akeys = [(('a', p, t), 1.0) for t in range(T) if has(('a', p, t))]
            if akeys:
                m.row(akeys, ub=1.0)
    allk = [(k, 1.0) for k in m.idx if k[0] == 'a']
    if allk:
        m.row(allk, ub=C)
    groups = {}
    for k in allk:
        if k[0][1] in alias:
            groups.setdefault(alias[k[0][1]], []).append(k)
    for ks in groups.values():   # one add per player across his copies (no re-adding my own drop)
        if len(ks) > 1:
            m.row(ks, ub=1.0)
    if who is not None:   # by name: a doubtful free agent's copies count together
        adds, drops = who
        for name in {alias.get(p, p) for p in pl}:
            keys = [p for p in pl if alias.get(p, p) == name]
            if not P[keys[0]].owned:
                n_adds = float(name in adds)
                m.row([(('o', keys[0], 0), 0.0)] + [(k, c) for k, c in allk if alias.get(k[1], k[1]) == name
                                                    and adds.get(name) in (None, k[2])], lb=n_adds, ub=n_adds)
            stays = float((P[keys[0]].owned or name in adds) and name not in drops)
            m.row([(('o', p, T - 1), 1.0) for p in keys], lb=stays, ub=stays)
            day = drops.get(name)
            if day is not None:   # mine up to the day before, gone from this one
                m.row([(('o', p, day), 1.0) for p in keys], ub=0.0)
                if day > 0:
                    m.row([(('o', p, day - 1), 1.0) for p in keys], lb=1.0)
    for t in range(T):
        m.row([kc for p in pl for kc in act(p, t)], ub=N)
        ik = [(('i', p, t), 1.0) for p in pl if has(('i', p, t))]
        if ik:
            m.row(ik, ub=K)

    # --- objective: day values (frozen: Yahoo's stored starters at 0.86 x own rate each, today 0.99; open: the corrected layers)
    R = N
    for t in range(T):
        live = [p for p in pl if P[p].v[t] > 0]
        if frozen[t]:
            for p in inst.stored_lineup[t] if t < len(inst.stored_lineup) else {}:
                if p in P and has(('o', p, t)) and P[p].v[t] > 0:
                    for k, c in act(p, t):
                        m.add_obj(k, (inst.today_weights[0] if t == 0 and inst.today_weights else a_) * P[p].v[t] * c)
            continue
        n = inst.n_slots[t]
        for k, ck in layer_coefs(n, R, a_, inst.today_weights if t == 0 else None, inst.cover).items():
            if k == R:
                for p in live:
                    for key, c in act(p, t):
                        m.add_obj(key, ck * P[p].v[t] * c)
            elif k == n and positions:
                caps = {}
                for s in inst.open_slots[t]:
                    caps[s] = caps.get(s, 0) + 1
                for p in live:
                    ys = [m.var(('y', p, s, t), integer=False, obj=ck * P[p].v[t]) for s in caps if s in P[p].elig]
                    if ys:
                        m.row([(j, 1.0) for j in ys] + [(key, -c) for key, c in act(p, t)], ub=0.0)
                for s, cap in caps.items():
                    col = [(('y', p, s, t), 1.0) for p in live if has(('y', p, s, t))]
                    if col:
                        m.row(col, ub=cap)
            else:
                us = []
                for p in live:
                    j = m.var(('u', k, p, t), integer=False, obj=ck * P[p].v[t])
                    us.append(j)
                    m.row([(j, 1.0)] + [(key, -c) for key, c in act(p, t)], ub=0.0)
                if us and len(us) > k:
                    m.row([(j, 1.0) for j in us], ub=k)
    for p in pl:   # past this week: his keep value if he is still mine at the end (a drop forfeits it, an add earns it)
        if P[p].keep:
            m.add_obj(('o', p, T - 1), P[p].keep)
    t0 = time.time()
    res = m.solve(time_limit)
    dt = time.time() - t0
    if res.x is None:
        return None
    x = res.x
    val = lambda key: x[m.idx[key]] if key in m.idx else 0.0  # noqa: E731
    # --- read the plan
    moves, lineups = [], []
    for t in range(T):
        day = []
        for p in pl:
            d = P[p]
            po = (1.0 if d.owned else 0.0) if t == 0 else val(('o', p, t - 1))
            pi = (1.0 if d.il else 0.0) if t == 0 else val(('i', p, t - 1))
            o, i = val(('o', p, t)), val(('i', p, t))
            if po > .5 and o < .5:
                day.append((0, 'drop', p))
            elif po < .5 and o > .5:
                day.append((3, 'add', p))
            if o > .5:
                if pi > .5 and i < .5:
                    day.append((1, 'il_out', p))
                elif pi < .5 and i > .5:
                    day.append((2, 'il_in', p))
        moves += [{'t': t, 'type': k, 'player': alias.get(p, p)} for _, k, p in sorted(day)]
        if frozen[t]:
            lineups.append(dict(inst.stored_lineup[t]))
        elif positions:
            lineups.append({alias.get(k[1], k[1]): k[2] for k, j in m.idx.items() if k[0] == 'y' and k[3] == t and x[j] > .5})
        else:
            act_p = [p for p in pl if val(('o', p, t)) - val(('i', p, t)) > .5 and P[p].v[t] > 0]
            lineups.append({alias.get(p, p): 'any' for p in sorted(act_p, key=lambda p: -P[p].v[t])[:inst.n_slots[t]]})
    obj = -res.fun
    pen = sum(-m.obj[j] * x[j] for k, j in m.idx.items() if k[0] in ('a', 'd', 'g'))
    keep_end = sum(P[p].keep * val(('o', p, T - 1)) for p in pl)
    return Plan(moves=moves, lineups=lineups, frozen=frozen, objective=obj + inst.my_carried + inst.live_const,
                model_fpts=inst.my_carried + inst.live_const + obj + pen - keep_end,
                meta={'dstar': {q: (inst.days[d] if d < T else 'never') for q, d in dstar.items()}, 'solve_s': round(dt, 3),
                      'vars': len(m.lb), 'rows': len(m.rows), 'penalty': pen, 'keep_end': keep_end})


def solve(inst: Instance, positions=False, budget=SOLVE_BUDGET, full_limit=FULL_ENUM, split_doubt=True, who=None) -> Plan:
    """Best plan over the healthy IL players' activation days d* (day 0 skipped while his game is on; 'never' = T).
    Activating on d* leaves him free to be dropped that day, which covers 'drop him'.

    Up to `full_limit` combinations: every one, in product order (the exact optimum). More (2-3 healthy players, long
    weeks): first every player on one common day D (the freeze ends at max d*, and activating before it scores nothing
    on a frozen day, so a common D is the natural candidate), then coordinate descent one player's day at a time from
    the best. `budget` seconds of wall clock (None = no limit): when it runs out the best plan so far is returned with
    meta['budget_hit'] = True. The first MILP always runs. split_doubt: doubtful free agents get one candidate per
    add window (_split_doubtful), so his factor sits on the game after the day he is actually added. who: _solve_one's;
    RuntimeError when those moves are no longer possible (the budget then also bounds a search that finds nothing)."""
    alias = {}
    if split_doubt:
        players, alias = _split_doubtful(inst)
        if alias:
            inst = copy.copy(inst)
            inst.players = players
    T = inst.T
    healthy = list(inst.healthy_in_il)
    choices = [[T] + [t for t in range(T) if not (t == 0 and inst.players[q].lk)] for q in healthy]
    n_combos = 1
    for c in choices:
        n_combos *= len(c)
    t0 = time.time()
    seen, state = {}, {'best': None, 'combo': None, 'hit': False}

    def run(combo):
        if combo in seen or state['hit']:
            return
        if budget is not None and (state['best'] is not None or who is not None) and seen and time.time() - t0 > budget:
            state['hit'] = True
            return
        left = 60 if (budget is None or state['best'] is None) else max(budget - (time.time() - t0), 1.0)
        plan = _solve_one(inst, inst.claims_left, dict(zip(healthy, combo)), positions, time_limit=left, alias=alias, who=who)
        seen[combo] = plan
        if plan is not None and (state['best'] is None or plan.objective > state['best'].objective + 1e-7):
            state['best'], state['combo'] = plan, combo

    if n_combos <= full_limit:
        search = 'full'
        for combo in itertools.product(*choices) if choices else [()]:
            run(combo)
    else:
        search = 'descent'
        common = sorted(set.intersection(*(set(c) for c in choices)), key=lambda d: (d != T, d))
        for d in common:
            run((d,) * len(healthy))
        improved = True
        while improved and not state['hit'] and state['combo'] is not None:
            improved, start = False, state['combo']
            for j, opts in enumerate(choices):
                for d in opts:
                    run(start[:j] + (d,) + start[j + 1:])
            improved = state['combo'] != start
    best = state['best']
    if best is None:
        raise RuntimeError('no feasible plan for any activation day: a data gap today (a stored starter missing '
                           'from the roster, or an eligibility gap), not a rule conflict')
    best.meta.update(solves=len(seen), combos=n_combos, search=search, budget_hit=state['hit'], doubt_copies=len(alias),
                     total_s=round(time.time() - t0, 2))
    return best


# ---------------------------------------------------------------- the judge (the repo's own model)

def score_judge(inst: Instance, plan: Plan, week, rules=True):
    """Re-score a plan with Week.team, day by day (week.remaining / doubtful narrowed to one day per call, restored
    after). Frozen days (rules=True) pass Yahoo's stored starters only: Week.team then scores each at his own play rate (today 0.99), no cover.
    Last night's games still on after midnight are in no day of the plan: what my active players have left in them is added once (`late`,
    {day: points}), as the opponent's side counts his.
    Returns {fpts, var, sd, p_win, per_day, late}; p_win is category_win_chances against the opponent's week."""
    from player_stats import category_win_chances
    suffix = inst.suffix
    P = inst.players
    days = [date.fromisoformat(d) for d in inst.days]
    st = states(inst, plan)
    owned0 = [p for p, d in P.items() if d.owned]
    saved = week.remaining, week.doubtful
    full = week.remaining
    first_active = {}
    for t in range(inst.T):
        owned, il = st[t]
        for p in owned - il:
            first_active.setdefault(p, t)
    start_active = {p for p, d in P.items() if d.owned and not d.il}
    total_m, total_v, per_day = 0.0, 0.0, []
    carried, late = inst.my_carried, {}
    try:
        for day in sorted({d for g in full.values() for d in g if days and d < days[0]}):
            week.remaining, week.doubtful = {team: {day: g[day]} for team, g in full.items() if day in g}, {}
            side = week.team(sorted(start_active), suffix, owned0)
            m, v = side.totals['FPTS']
            late[day] = m - (side.carried or {}).get('FPTS', 0.0)
            total_m += late[day]
            total_v += v
        for t, day in enumerate(days):
            owned, il = st[t]
            active = owned - il
            frozen = rules and any(not P[q].il_ok for q in il)
            roster = [p for p in inst.stored_lineup[t] if p in active] if frozen else sorted(active)
            week.remaining = {team: {day: g[day]} for team, g in full.items() if day in g}
            dbt = {}
            for p in roster:
                c = saved[1].get(p)
                if c is None or p not in week.stats:
                    continue
                team = week.stats[p]['TEAM']
                first = None if p in start_active else days[first_active.get(p, t)]
                nxt = min((d for d in full.get(team, {}) if not (first and d < first)), default=None)
                if nxt == day:
                    dbt[p] = c
            week.doubtful = dbt
            side = week.team(roster, suffix, owned0)
            m, v = side.totals['FPTS']
            c0 = (side.carried or {}).get('FPTS', 0.0)
            per_day.append(m - c0)
            total_m += m - c0
            total_v += v
            carried = c0
    finally:
        week.remaining, week.doubtful = saved
    mine = {'FPTS': (carried + total_m, total_v)}
    p = category_win_chances(mine, {'FPTS': (inst.opp_mean, inst.opp_var)}, week.league)['FPTS']
    return {'fpts': carried + total_m, 'var': total_v, 'sd': total_v ** .5, 'p_win': p, 'per_day': per_day, 'late': late}


# ---------------------------------------------------------------- the page's payload

TITLE_ASSUMPTION = ('Past this week a player counts for what he adds to my title chance over the rest of the season '
                    '(title_odds.py), at {title_fpts} points of this week for each point of chance; a drop gives it up.')
ASSUMPTIONS = [
    'Adds use the week\'s claims; drops and IL moves are free.',
    'A player is worth his next four weeks too, later ones less (keep: his FPTS per game above a free agent you could claim '
    'instead who fills one of his positions, x the games he should play): a drop gives it up, an add gains it. '
    'A week whose matchup is closer than this one counts more (up to 4x), a decided one less.',
    'A dropped player cannot be added by anyone for {drop_days} days.',
    'IL takes only OUT players. A healthy player left in IL freezes the lineup and blocks adds until he is activated, '
    'and activating him needs an open active spot.',
    'Only starters who fit a slot score; the bench covers absent starters (each player at his own play rate; today 99% unless tagged).',
    'OUT means out all week unless ESPN gives a return date (then he plays from it, at its odds, and stays OUT for IL rules) or he has missed at most one game.',
    'Claims land at once. The win chances count {capture:.0%} of what the claims promise (what claims really gave this season) and '
    'give the opponent the pickups he usually makes.',
]


# ---------------------------------------------------------------- stakes: how much a point matters in each week

STAKE_BOUNDS = (0.25, 4.0)     # r_k clipped here: a decided week hands its claims on, but never sells the season for one week
# Share of a claim's projected gain that lands: Courtside 2026-27 through Dec 20, 166 claims: .71 (90% .55-.87). .horizon/courtside-standings-2026-12-08/streaming_capture.py
STREAM_CAPTURE = 0.71
CLAIM_FPTS = 18.0   # what a pickup really adds (net of the drop) over the rest of its week, per team's habits (177 claims: 18.1)
# Mine, with every claim used: a plan promises ~80 for 5 and STREAM_CAPTURE of it lands (~57); 5+ claim weeks made 55 [25, 86].
MY_CLAIM_FPTS = 16.0 * STREAM_CAPTURE


def win_slope(lead, var):
    """dP(win)/dFPTS for a week projected `lead` FPTS ahead with variance `var` of the difference: the normal density at
    the margin, in the same units as player_stats.category_margins (SD_SCALE). Near 0 for a decided week."""
    from player_stats import SD_SCALE
    sd = SD_SCALE * max(var, 1e-9) ** 0.5
    z = lead / sd
    return float(np.exp(-0.5 * z * z) / (np.sqrt(2 * np.pi) * sd))


def stake_ratios(m0, ms, bounds=STAKE_BOUNDS, m_coin=None):
    """[r_k]: how much a point in keep week k counts against one this week, m_k / m0 clipped to `bounds`. m_coin: this
    week's slope if it were a coin flip (win_slope(0, var)); m0 is floored at m_coin / the top bound, so a decided week
    still ranks the weeks after it instead of capping them all. var is the REMAINING days' variance, so the floor rises as
    the week runs out: on its first day a coin-flip next week gets the top bound (4), on its last about 1.5 (the backtest
    ran exactly this, .horizon/opp-aware)."""
    lo, hi = bounds
    if m_coin:
        m0 = max(m0, m_coin / hi)
    return [hi if m0 <= 0 else float(min(max(m / m0, lo), hi)) for m in ms]


def week_stakes(lg, suffix, this_lead, this_var, roster, il, start, today):
    """The stakes of this week and the keep weeks. this_lead / this_var: the judged plan's margin over the opponent.
    Each keep week: both rosters' no-claims projections (Week.team) + what each side's pickups are expected to add
    (pickup_points), against its
    scheduled opponent (Week.opponent), over the whole matchup (a 2-week matchup's margin is two weeks'). A week with
    no opponent (Courtside's playoff weeks have none in the schedule) keeps ratio 1: the default weights. `start`: this week's first day. Returns {'m0', 'weeks', 'ratios'}."""
    import lineup_optimizer as lo
    from fantasy_team_helper import get_current_fantasy_week_dates
    from player_stats import category_win_chances
    m0 = win_slope(this_lead, this_var)
    m_coin = win_slope(0.0, this_var)
    out, ms = [], []
    for ws, _ in keep_weeks(lg, start):
        ws_, we, opp = get_current_fantasy_week_dates(lg, ws.isoformat())
        if not opp or ws_ != ws:
            out.append({'week_start': ws.isoformat(), 'opponent': None})
            ms.append(None)
            continue
        wk = lo.Week(lg, ws, we)
        mine = wk.team(roster, suffix, roster + il).totals['FPTS']
        label, theirs = wk.opponent(opp, suffix)
        if theirs is None:
            out.append({'week_start': ws.isoformat(), 'opponent': opp})
            ms.append(None)
            continue
        points = mine[0] + pickup_points(lg, lg.my_team, ws, we, today)
        against = theirs['FPTS'][0] + pickup_points(lg, opp, ws, we, today)
        m = win_slope(points - against, mine[1] + theirs['FPTS'][1])
        ms.append(m)
        p = category_win_chances({'FPTS': (points, mine[1])}, {'FPTS': (against, theirs['FPTS'][1])}, lg)['FPTS']
        out.append({'week_start': ws.isoformat(), 'week_end': we.isoformat(), 'opponent': label, 'abv': opp,
                    'points': round(points, 1), 'opponent_points': round(against, 1), 'win_chance': round(p, 4)})
    ratios = [1.0 if m is None else r for m, r in zip(ms, stake_ratios(m0, [m or 0.0 for m in ms], m_coin=m_coin))]
    for w, r in zip(out, ratios):
        w['ratio'] = round(r, 2)
    return {'m0': m0, 'weeks': out, 'ratios': ratios}


def expected_claims(lg, abv, week_start, week_end, today):
    """Pickups team `abv` should still make in this matchup, at most what the weekly limit leaves it. Another team: its own
    rate (fantasy_teams.pickup_rate) over the days left; 0 with no rate (not synced, or no week finished yet). Mine: every
    claim, never my history (owner 2026-12-23: unused ones weren't needed or couldn't help; "I would use all 5 if it
    meant Id win")."""
    from fantasy_team_helper import claims_left, get_team_by_abv
    team = get_team_by_abv(lg, abv) if abv else None
    days = (week_end - max(week_start, today)).days + 1
    rate = lg.claims_per_week if abv == lg.my_team else team and team.pickup_rate
    if team is None or not rate or days <= 0:
        return 0.0
    return min(rate * days / 7, claims_left(lg, week_start, abv))   # one limit a matchup, as the plan counts


def claim_value(lg, abv):
    """FPTS one of this team's pickups adds."""
    return MY_CLAIM_FPTS if abv == lg.my_team else CLAIM_FPTS


def pickup_points(lg, abv, week_start, week_end, today):
    return claim_value(lg, abv) * expected_claims(lg, abv, week_start, week_end, today)


def realistic(lg, inst, none, no_claims, judged, rival):
    """{'now', 'plan': (points, win chance), 'opponent_points'}: what to expect rather than the best case. The plan's IL moves
    and drops count in full, its claims at STREAM_CAPTURE; the opponent gets CLAIM_FPTS per claim he should still make."""
    from player_stats import category_win_chances
    theirs = inst.opp_mean + rival * CLAIM_FPTS

    def side(points, var):
        return points, category_win_chances({'FPTS': (points, var)}, {'FPTS': (theirs, inst.opp_var)}, lg)['FPTS']
    points = no_claims['fpts'] + STREAM_CAPTURE * (judged['fpts'] - no_claims['fpts'])
    return {'now': side(none['fpts'], none['var']), 'plan': side(points, judged['var']), 'opponent_points': theirs}


def _without_claims(inst, week, plan, judged):
    """The judge on the best plan with no adds (`judged` itself when `plan` adds nobody)."""
    if not any(m['type'] == 'add' for m in plan.moves):
        return judged
    idle = copy.copy(inst)
    idle.claims_left = 0
    return score_judge(idle, solve(idle, positions=any(s != 'UTIL' for s in inst.slots)), week)


def unsupported_reason(lg, week_start, week_end):
    if lg.missing('week_plan'):
        return lg.missing('week_plan')
    if not (week_start and week_end):
        return 'No scheduled week.'
    import daily_leaders
    if week_end < daily_leaders.nba_today():
        return 'This week is over.'
    return None


def _note(inst, m, n_add, drop_days):
    d = inst.players.get(m['player'])
    kind = m['type']
    if getattr(inst, 'titled', False):
        keep = f' · title {d.keep / inst.title_fpts:.1f}' if d.keep >= inst.title_fpts / 10 else ''
    else:
        keep = f' · keep {d.keep:.0f}' if d.keep >= 0.5 else ''
    if kind == 'add':
        games = sum(1 for t in range(m['t'], inst.T) if d.game[t])
        return f"claim {n_add} · {games} game{'s' if games != 1 else ''} left · {d.fpts:.1f} FPTS/g{keep}"
    if kind == 'drop':
        return ('OUT · ' if d.out else '') + f'{d.fpts:.1f} FPTS/g{keep} · unaddable {drop_days} days'
    if kind == 'il_in':
        return 'IL: frees an active spot'
    return 'activate' if not d.out else 'back to the active roster'


def end_state(roster, il, moves):
    """(active, IL) after a plan's moves, in order (add, drop, IL in/out)."""
    roster, il = list(roster), list(il)
    for m in sorted(moves, key=lambda m: m['t']):
        p, kind = m['player'], m['type']
        if kind == 'add' and p not in roster:
            roster.append(p)
        elif kind == 'drop':
            roster = [x for x in roster if x != p]
            il = [x for x in il if x != p]
        elif kind == 'il_in' and p in roster:
            roster.remove(p); il.append(p)
        elif kind == 'il_out' and p in il:
            il.remove(p); roster.append(p)
    return roster, il


def week_plan(lg, timeframe=None, week_start=None, week_end=None, opponent=None, roster_il=None, banned=None, stakes=True, held=None, keep=()):
    """The /api/plan payload: the plan's moves per day, today's moves, win chance and points now vs with the plan.
    banned: {player: first day a claim on him can land} on top of Yahoo's waivers (a continued plan: the week before's
    late drops). stakes: weight the keep weeks by how much a point still matters in each matchup (week_stakes): the plan
    is solved with the default weights, the stakes are read off that plan, then it is solved again with them.
    held: the ({add: day}, {drop: day}) last shown for this week, kept unless the new plan is clearly better (plan_hold).
    keep: players of mine this plan may not drop (the page's "Keep him" what-if)."""
    reason = unsupported_reason(lg, week_start, week_end)
    if reason:
        return {'supported': False, 'reason': reason}
    started = time.time()
    import lineup_optimizer as lo
    week, suffix = load_week(lg, week_start, week_end, timeframe)
    if not any(p in week.stats for p in lo._active_roster(lg)[0]):
        return {'supported': False, 'reason': 'No players on your team in this league yet.'}
    for p, d in (banned or {}).items():
        week.waivers[p] = max(week.waivers.get(p) or d, d)
    import title_odds
    # past this week, players count for their title chance (owner 2026-12-26). Next week's plan: that week left out of it (its
    # games would count twice) and at its own price, as a point there moves the title less. Later weeks: the four-week keep.
    import daily_leaders
    today = daily_leaders.nba_today()
    title_pending, title_fpts = False, title_odds.TITLE_FPTS
    if week.week_start > today:
        if not roster_il:
            title_odds.values(lg)   # opened on its own: nothing else would start the run that prices it
        title, title_fpts = title_odds.next_values(lg, week.week_start)
    else:
        title, title_pending = (None, False) if roster_il else title_odds.values(lg)

    def build(**weights):
        inst, label = build_instance(lg, week, suffix, opponent, roster_il, clear_returned=True, title=title, title_fpts=title_fpts, **weights)
        for p in keep:
            if p in inst.players:
                inst.players[p].undroppable = True
        return inst, label
    inst, label = build()
    if not inst.days:
        return {'supported': False, 'reason': 'No days left in this week.'}
    plan = solve(inst, positions=any(s != 'UTIL' for s in inst.slots))
    judged = score_judge(inst, plan, week)
    rival = expected_claims(lg, opponent, week.week_start, week.week_end, today)
    stake = None
    if stakes:
        try:
            # this week's margin as the card shows it (realistic): my claims partly land, the opponent makes theirs
            lead = realistic(lg, inst, judged, _without_claims(inst, week, plan, judged), judged, rival)
            stake = week_stakes(lg, suffix, lead['plan'][0] - lead['opponent_points'], judged['var'] + inst.opp_var,
                                *end_state(*(roster_il or lo._active_roster(lg)), plan.moves), week.week_start, today)
        except Exception as e:   # never block the plan on it: the default weights stand
            inst.notes.append(f'stakes failed ({e}): default keep weights')
        # title values already carry what later weeks are worth: only the four-week keep is re-weighted by stakes
        if title is None and stake and any(abs(r - 1) > 0.05 for r in stake['ratios']):
            weights = tuple(w * r for w, r in zip(KEEP_WEEK_WEIGHTS, stake['ratios']))
            inst, label = build(keep_weights=weights)
            plan = solve(inst, positions=any(s != 'UTIL' for s in inst.slots))
            judged = score_judge(inst, plan, week)
    import plan_hold
    kept = plan_hold.choose(inst, plan, held, lambda who: solve(inst, positions=any(s != 'UTIL' for s in inst.slots), who=who))
    if kept is not plan:
        kept.meta['budget_hit'] |= plan.meta['budget_hit']   # measured against a search cut short: the warning stands
        plan, judged = kept, score_judge(inst, kept, week)
    none = score_judge(inst, Plan(), week)
    base = _without_claims(inst, week, plan, judged)
    real = realistic(lg, inst, none, base, judged, rival)
    today_iso = today.isoformat()   # a week not started yet has no "today": its first day is just a day
    import waiver_bids
    bids = waiver_bids.prices(lg, [m['player'] for m in plan.moves if m['type'] == 'add' and m['player'] in inst.contested])
    timing = {}
    if week.week_start <= today and not roster_il:   # this week, from my real roster: its claims can be made now
        try:
            import claim_timing
            timing = claim_timing.live_tags(inst, plan.moves, week)
        except Exception as e:   # never block the plan on it
            print(f'claim timing: {e}')
    days, n_add = [], 0
    for t, day in enumerate(inst.days):
        tx = []
        for m in plan.moves:
            if m['t'] != t:
                continue
            n_add += m['type'] == 'add'
            d = inst.players.get(m['player'])
            tx.append({'type': m['type'], 'player': m['player'], 'note': _note(inst, m, n_add, lg.waivers['period_days'] + 1),
                       # a contested add is a FAAB bid: {bid, tops, by, left} (waiver_bids.prices); True = no FAAB to price
                       'bid': (bids.get(m['player']) or True) if m['type'] == 'add' and m['player'] in inst.contested else False,
                       'timing': timing.get(m['player']) if m['type'] == 'add' else None,
                       'keep': round(d.keep, 1) if d and m['type'] in ('add', 'drop') else None})
        days.append({'date': day, 'frozen': bool(plan.frozen[t]), 'today': t == 0 and day == today_iso, 'transactions': tx})
    warnings = []
    priced = week.week_start.isoformat() == title_odds.next_start(lg, today) if week.week_start > today else not roster_il
    title_missing = title is None and priced and not title_pending and not lg.missing('season_odds')
    if title_missing:
        warnings.append('No title values: this plan only counts the next four weeks.')
    if inst.stored_source == 'copied':
        warnings.append('Yahoo\'s stored lineups could not be read: frozen days assume today\'s best lineup.')
    if plan.meta.get('budget_hit'):
        warnings.append(f'Activation-day search stopped at its {SOLVE_BUDGET:.0f} s budget: the best plan found so far, '
                        'maybe not the best.')
    warnings += [n[0].upper() + n[1:] + '.' for n in inst.notes if 'stale sync' in n or 'IL differs' in n or n.startswith('stakes failed')
                 or 'no stored lineup' in n]
    start = roster_il or lo._active_roster(lg)
    end_active, end_il = end_state(*start, plan.moves)
    view = None
    try:
        import matchup_view
        view = matchup_view.plan_view(lg, inst, plan, week, suffix, judged, base, none, real, rival, opponent, start)
    except Exception as e:   # never block the plan on what the page draws around it
        print(f'plan view: {type(e).__name__}: {e}')
    return {
        'view': view,
        'title_missing': title_missing,   # a fallback plan is shown, never held
        'title_pending': title_pending,   # not cached while true: the next call plans with the values
        'titled': title is not None,
        'end_roster': {'roster': end_active, 'il': end_il},
        'supported': True, 'week_start': inst.week_start, 'week_end': inst.week_end, 'today': inst.days[0],
        'opponent': label, 'claims_left': inst.claims_left,
        'claims_per_week': lg.claims_per_week,
        'now': {'win_chance': round(real['now'][1], 4), 'points': round(real['now'][0], 1)},
        'plan': {'win_chance': round(real['plan'][1], 4), 'points': round(real['plan'][0], 1),
                 'model_points': round(plan.model_fpts, 1),
                 # next-4-weeks value of the week-end roster minus today's (keep_values; negative = the plan sells future value)
                 'keep_total': round(plan.meta['keep_end'] - sum(d.keep for d in inst.players.values() if d.owned), 1)},
        'opponent_points': round(real['opponent_points'], 1),
        # the keep weeks' matchups and how much a point there counted against one this week (ratio; 1 = the default)
        'stakes': {'win_chance': round(real['plan'][1], 4), 'weeks': stake['weeks']} if stake else None,
        'days': days, 'do_today': days[0]['transactions'],
        'warnings': warnings, 'assumptions': [a.format(drop_days=lg.waivers['period_days'] + 1, capture=STREAM_CAPTURE, title_fpts=title_fpts) for a in
                                              ([ASSUMPTIONS[0], TITLE_ASSUMPTION, *ASSUMPTIONS[2:]] if title is not None else ASSUMPTIONS)],
        'solver': {'solves': plan.meta['solves'], 'solve_s': plan.meta['total_s'], 'dstar': plan.meta['dstar'],
                   'search': plan.meta['search'], 'budget_hit': plan.meta['budget_hit'],
                   'pool': len(inst.free_agents()), 'seconds': round(time.time() - started, 2)},
    }


_plans = {}                 # (league, week_start, stat suffix, after) -> (made at, the data it was built on, payload)
_plans_lock = threading.Lock()
_keep_lock, _keep_waiting = threading.Lock(), threading.BoundedSemaphore(4)
_last_keep = []             # the last what-if of a week on its own: [(league, stat suffix, week, kept, data), payload]
_key_locks = {}


def carried_bans(payload, lg):
    """{player: first day he can be claimed again} for the drops a plan payload makes: a continued plan (next week) must
    not re-add the week before's late drops (2026-12-10: the chain re-added Grimes the day after dropping him). A drop
    sits on waivers `period_days` and clears the day after (Yahoo 2: dropped Dec 10, claimable Dec 13)."""
    out = {}
    for d in payload.get('days') or []:
        for x in d['transactions']:
            if x['type'] == 'drop':
                out[x['player']] = date.fromisoformat(d['date']) + timedelta(days=lg.waivers['period_days'] + 1)
    return out


def cached_week_plan(lg, timeframe=None, week_start=None, week_end=None, opponent=None, after=None, keep=()):
    """week_plan, cached PLAN_TTL seconds per (league, week, timeframe, after); concurrent callers for one key wait for the
    first instead of each building a Week. A held plan answers only for the data it was built on (page_cache.fingerprint).
    `after`: (start, end, opponent) of the week before: this plan starts from the
    roster that week's plan ends with (claims reset weekly and nothing carries over, so next week's plan continues from
    this week's end state), falling back to today's roster when that plan is not available.
    `keep`: a what-if that may not drop those players; never held, never remembered as the plan shown (page_cache keeps it)."""
    import page_cache
    from lineup_optimizer import timeframe_suffix
    from player_stats import default_stat_type
    # the suffix, not the request's raw timeframe: /api/plan is public, and every made-up string would hold a plan for good
    key = (lg.id, str(week_start), timeframe_suffix(timeframe or default_stat_type(lg)), str(after[0]) if after else None)
    import title_odds
    data = (page_cache.fingerprint(lg), title_odds.held_stamp(lg.id))
    if keep:
        if not _keep_waiting.acquire(blocking=False):   # /api/plan is public: a short queue, one what-if solve at a time
            raise RuntimeError('Busy with other what-ifs: try again in a moment.')
        try:
            with _keep_lock:
                roster_il = banned = None
                if after:   # the page has just asked for this week with the same players kept
                    mark = (key[2], str(after[0]), keep, data)
                    before = _last_keep[1] if _last_keep and _last_keep[0] == (lg.id, *mark) else week_plan(lg, timeframe, *after, keep=keep)
                    if before.get('supported'):
                        roster_il, banned = (before['end_roster']['roster'], before['end_roster']['il']), carried_bans(before, lg)
                result = week_plan(lg, timeframe, week_start, week_end, opponent, roster_il, banned, keep=keep)
                if roster_il:
                    result['continues_from'] = str(after[0])
                else:
                    _last_keep[:] = [(lg.id, key[2], str(week_start), keep, data), result]
            return result
        finally:
            _keep_waiting.release()
    with _plans_lock:
        lock = _key_locks.setdefault(key, threading.Lock())
    with lock:
        hit = _plans.get(key)
        if hit and hit[1] == data and time.time() - hit[0] < PLAN_TTL:
            return hit[2]
        import canon
        down = lambda: canon.backed_off(lg.platform, lg.settings.get('platform_league_id'))   # played part / claims guessed
        degraded = down()
        roster_il, banned = None, None
        if after:
            before = cached_week_plan(lg, timeframe, *after)
            if before.get('supported'):
                roster_il = (before['end_roster']['roster'], before['end_roster']['il'])
                banned = carried_bans(before, lg)
        import plan_hold
        result = week_plan(lg, timeframe, week_start, week_end, opponent, roster_il, banned, held=plan_hold.load(key))
        if roster_il:
            result['continues_from'] = after[0].isoformat() if hasattr(after[0], 'isoformat') else str(after[0])
            result['title_pending'] = before.get('title_pending', False)   # it starts from that plan's roster
        if not degraded and not down() and (result.get('view') or not result['supported']) and not result.get('title_pending'):   # a plan built during a back-off is not held: the next call after it ends rebuilds
            _plans[key] = (time.time(), data, result)
            if result['supported'] and not result.get('title_missing'):
                plan_hold.save(key, result['week_end'], result['days'])
        return result


def main(league=None, timeframe=None):
    from leagues import get_league
    from fantasy_team_helper import get_current_fantasy_week_dates
    lg = get_league(league)
    from lineup_optimizer import timeframe_suffix
    from player_stats import default_stat_type
    import plan_hold
    ws, we, opp = get_current_fantasy_week_dates(lg)
    # the plan the page holds, read only: the terminal agrees with the page
    held = plan_hold.load((lg.id, str(ws), timeframe_suffix(timeframe or default_stat_type(lg)), None))
    out = week_plan(lg, timeframe, ws, we, opp, held=held)
    if not out['supported']:
        print(out['reason'])
        return
    def when(tag):
        if not tag:
            return ''
        if tag['early']:
            return ' · now'
        at = f"{datetime.fromisoformat(tag['by']).astimezone():%a %H:%M}" if tag['by'] else tag['day']
        return f" · by {at}" + (f", check {', '.join(c['name'] + (' (out)' if c['out'] else '') for c in tag['check'])}" if tag['check'] else '')
    sym = {'add': '+', 'drop': '-', 'il_in': 'IL<', 'il_out': 'IL>'}
    print(f"{lg.id} {out['week_start']}..{out['week_end']} vs {out['opponent']} ({out['opponent_points']:.0f}); "
          f"claims left {out['claims_left']}")
    for d in out['days']:
        txt = '  '.join(f"{sym[x['type']]}{x['player']} ({x['note']}{when(x.get('timing'))})" for x in d['transactions']) or '.'
        print(f"{d['date'][5:]} {'FROZEN' if d['frozen'] else '      '} {txt}")
    kept = (f"title value {out['plan']['keep_total'] / 10000:+.1%}" if out.get('titled') else
            f"next 4 weeks {out['plan']['keep_total']:+.0f} FPTS of keep value")
    print(f"now {out['now']['points']:.0f} FPTS, {out['now']['win_chance']:.1%} -> plan {out['plan']['points']:.0f} "
          f"FPTS, {out['plan']['win_chance']:.1%}; {kept}  ({out['solver']['solves']} solves, {out['solver']['seconds']} s)")
    for w in out['warnings']:
        print('!', w)


if __name__ == '__main__':
    import sys
    main(*sys.argv[1:3])
