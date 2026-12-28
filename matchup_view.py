"""What the Matchup page draws beyond the week's totals: each day's points or games for both teams, who starts each night still to come, and
for every pickup, drop and alternative his nights with the hurt teammate's swing. Read-only on a built Week; every number is the model's
own (Week.team, claim_planner.score_judge, role_minutes). Shapes and rules: .claude/docs/lineup-optimizer.md "Matchup page payload".
"""
from __future__ import annotations

import copy
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

HURT_ROWS = 4          # teammates listed per player
ALTERNATIVES = 3       # next-best adds per claim
ALT_POOL = 16          # free agents scored for them
CLAIM_ROWS = 5         # category leagues: pickups offered
CLAIM_DROPS = 4        # ... and drops per pickup
# Category leagues have no points: this line only tones a finished day against its projection, it never reaches a number on the page.
YARDSTICK = {'PTS': 1.0, 'REB': 1.2, 'AST': 1.5, 'STL': 3.0, 'BLK': 3.0, 'TOV': -1.0}


def abbreviations():
    """{NBA team name, any spelling we store: abbreviation as the NBA writes it}."""
    from fantasy_database import Team
    from player_stats import TEAM_DICT
    alias = {'PHO': 'PHX', 'BRK': 'BKN', 'CHO': 'CHA'}
    names = {t.name: alias.get(t.abv, t.abv) for t in Team.select(Team.name, Team.abv) if t.abv}
    names.update({short: names[full] for short, full in TEAM_DICT.items() if full in names})
    return names


def opponents_by_day(first, last):
    """{(NBA team name, day): 'BOS' at home, '@BOS' away}."""
    from fantasy_database import Game
    abv, out = abbreviations(), {}
    for g in Game.select(Game.team_home, Game.team_away, Game.date).where(Game.date >= first, Game.date <= last):
        out[(g.team_home, g.date)] = abv.get(g.team_away, g.team_away)
        out[(g.team_away, g.date)] = '@' + abv.get(g.team_home, g.team_home)
    return out


def _days(first, last):
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


def first_night(week):
    """Today, or the night before while one of its games is still on; a week not started: its first day."""
    if not week.actual:
        return week.week_start
    on = [d for games in week.remaining.values() for d in games if d < week.actual.today]
    return min([week.actual.today, *on])


def played_days(week, suffix, key):
    """{day: {'got', 'exp', 'games'}} of the player-days the platform counted for team `key`: the points scored and the points those players
    were projected for (a live game: only the share already played). None when the platform has no answer."""
    from leagues import fantasy_points
    from projections import norm_name
    from week_actuals import canon_carried_impl
    if not (week.actual and week.canon and key in week.canon.lines):
        return None
    points = week.league.is_points
    by_norm, out = {norm_name(n): s for n, s in week.stats.items()}, {}
    for day, got in week.canon.lines[key].items():
        if not got:
            continue
        exp = 0.0
        scored = canon_carried_impl(week.actual, {day: got}, week.league)[0].get('FPTS', 0.0) if points else 0.0
        for nn in got:
            s = by_norm.get(nn)
            if s:
                done = 1.0 - (week.day_weights or {}).get((s['TEAM'], day), 0.0)
                exp += done * (float(s.get(f'FPTS{suffix}') or 0) if points else fantasy_points({k: s.get(k + suffix) for k in YARDSTICK}, YARDSTICK))
            if not points:
                scored += fantasy_points(week.actual.lines.get(nn, {}).get(day) or {}, YARDSTICK)
        out[day] = {'got': round(scored, 1), 'exp': round(exp, 1), 'games': len(got)}
    return out


def points_to_come(week, roster_on, suffix, key):
    """{day: points a roster should still score that day}, each day alone as claim_planner.score_judge does."""
    saved, full, out = (week.remaining, week.doubtful), week.remaining, {}
    try:
        for d in sorted({d for games in full.values() for d in games}):
            week.remaining = {t: {d: g[d]} for t, g in full.items() if d in g}
            week.doubtful = {p: c for p, c in saved[1].items() if p in week.stats and min(full.get(week.stats[p]['TEAM'], {}), default=None) == d}
            side = week.team(roster_on(d), suffix, canon=key or False)
            out[d] = side.totals['FPTS'][0] - (side.carried or {}).get('FPTS', 0.0)
    finally:
        week.remaining, week.doubtful = saved
    return out


def chance_to_play(week, name, day):
    if name in week.injured:
        return (week.returning.get(name) or {}).get(day, 0.0)
    first = min(week.remaining.get(week.stats[name]['TEAM'], {}), default=None)
    return week.doubtful.get(name, 1.0) if day == first else 1.0


def night(week, day, roster, suffix, key, opp_of, abv, stored=None):
    """One team's night: {'players': [in the lineup, best first], 'sit': [names], 'out': [names]}. A player: name, team, opp, slot,
    pts (points leagues) and min for a whole game, counted (the platform already scores him). `stored`: a frozen lineup's starters."""
    from player_stats import best_starters, fill_slots
    from projections import norm_name
    league, points, mf = week.league, week.league.is_points, week.minutes_factor(suffix)
    pf = week.points_factor(suffix) if points else mf
    canon = week.canon if week.actual else None
    lines = canon.lines.get(key, {}).get(day, {}) if canon and key else {}
    waiting = canon.waiting.get(key, {}).get(day, {}) if canon and key else {}
    by_norm = {norm_name(n): n for n in week.stats}

    def row(p, slot=None, counted=False):
        s = week.stats[p]
        f, fp = mf.get(p, {}).get(day, 1.0), pf.get(p, {}).get(day, 1.0)
        return {'name': p, 'id': s.get('NBA_ID'), 'team': abv.get(s['TEAM'], s['TEAM']), 'opp': opp_of.get((s['TEAM'], day)), 'slot': slot, 'counted': counted,
                'pts': round(float(s.get(f'FPTS{suffix}') or 0) * fp, 1) if points else None, 'min': round(float(s.get(f'MIN{suffix}') or 0) * f)}
    rows, slots = [], list(league.slots)

    def take(slot):
        if slots:
            slots.remove(slot) if slot in slots else slots.pop()
    for nn, entry in lines.items():
        take(entry.get('slot'))
        if nn in by_norm:
            rows.append(row(by_norm[nn], entry.get('slot'), True))
    seated = {r['name'] for r in rows}
    playing = [p for p in roster if p in week.stats and p not in seated and (week.stats[p]['TEAM'], day) in opp_of]
    begun = lambda p: week.actual and ((week.stats[p]['TEAM'], day) in week.actual.tipped or week.actual.left.get((week.stats[p]['TEAM'], day)) == 0)  # noqa: E731
    over = lambda p: week.actual and week.actual.left.get((week.stats[p]['TEAM'], day)) == 0  # noqa: E731
    absent = [p for p in playing if norm_name(p) in waiting and over(p)]   # started, game over, no line: he did not play
    for p in [p for p in playing if begun(p) and norm_name(p) in waiting and p not in absent]:   # locked in his slot, no line yet
        take(waiting[norm_name(p)])
        rows.append(row(p, waiting[norm_name(p)]))
    seated = {r['name'] for r in rows}
    out = [p for p in playing if p not in seated and (p in absent or chance_to_play(week, p, day) < 0.5)]
    free = [p for p in playing if p not in seated and p not in out and not begun(p)]
    if stored is not None:
        free = [p for p in free if p in stored]
    elif not league.daily_lineups:   # a weekly lineup is set once
        best = best_starters(league, [p for p in roster if p not in week.injured], week.stats, suffix)
        free = [p for p in free if p in best]
    worth = lambda p: (row(p)['pts'] if points else float(week.stats[p].get(f'Z-SCORE{suffix}') or 0)) * chance_to_play(week, p, day)  # noqa: E731
    got = fill_slots(sorted(free, key=worth, reverse=True), slots, week.stats)
    rows += [row(p, slot) for p, slot in got.items()]
    rows.sort(key=lambda r: -(r['pts'] if points else float(week.stats[r['name']].get(f'Z-SCORE{suffix}') or 0)))
    seated = {r['name'] for r in rows}
    return {'players': rows, 'sit': [p for p in playing if p not in seated and p not in out], 'out': out,
            'open': max(0, len(league.slots) - len(rows) - max(0, len(lines) - sum(r['counted'] for r in rows)))}


def week_view(week, suffix, roster_on, opponent_team, mine_to_come=None, their_extra=0.0, frozen=None, totals=None):
    """{'person', 'days', 'nights'}. days: every day of the week, {'date', 'mine', 'theirs'}: {'got', 'exp', 'games', 'left', 'left_games'}
    (left = points still to come; the days add up to `totals`, the page's projected totals). nights: first_night on, each side's night().
    roster_on(day): my roster that day. mine_to_come: {day: points} from the plan's judge. their_extra: the points the opponent's own pickups
    should add, spread over the days left."""
    league, points = week.league, week.league.is_points
    opp_of, abv = opponents_by_day(week.week_start, week.week_end), abbreviations()
    their_roster, their_key = [], None
    if opponent_team is not None:
        import lineup_optimizer as lo
        their_roster, their_key = lo._roster(opponent_team), opponent_team.platform_team_id
    first, today = first_night(week), week.actual.today if week.actual else None
    sides = {}
    for who, key, roster in (('mine', week.my_canon, roster_on), ('theirs', their_key, lambda d: their_roster)):
        if who == 'theirs' and opponent_team is None:
            continue
        left = (mine_to_come if who == 'mine' and mine_to_come is not None else points_to_come(week, roster, suffix, key)) if points else {}
        sides[who] = {'played': played_days(week, suffix, key), 'left': dict(left),
                      'nights': {d: night(week, d, roster(d), suffix, key, opp_of, abv, (frozen or {}).get(d) if who == 'mine' else None)
                                 for d in _days(first, week.week_end)}}
    if points and 'theirs' in sides and their_extra:
        coming = [d for d in _days(max(first, today or first), week.week_end)]
        for d in coming:
            sides['theirs']['left'][d] = sides['theirs']['left'].get(d, 0.0) + their_extra / len(coming)
    days = []
    for d in _days(week.week_start, week.week_end):
        cell = {'date': d.isoformat()}
        for who, side in sides.items():
            done = (side['played'] or {}).get(d)
            tonight = side['nights'].get(d)
            cell[who] = {**(done or {'got': 0.0, 'exp': 0.0, 'games': 0}), 'left': round(side['left'].get(d, 0.0), 1),
                         'left_games': sum(not r['counted'] for r in tonight['players']) if tonight else 0}
        days.append(cell)
    if points and totals:   # the played part when the platform gave no days, and rounding: the bars end where the totals do
        for who, total in totals.items():
            if who not in sides or total is None:
                continue
            gap = total - sum(c[who]['got'] + c[who]['left'] for c in days)
            if sides[who]['played'] is None and week.actual:
                days[0][who].update(got=round(max(0.0, gap), 1), exp=0.0)   # one block, no projection to hold it against
            elif abs(gap) >= 0.1:
                last = next((c for c in reversed(days) if c[who]['left']), None)
                if last:
                    last[who]['left'] = round(max(0.0, last[who]['left'] + gap), 1)
    return {'person': opponent_team.owner_name if opponent_team is not None else None, 'days': days,
            'nights': [{'date': d.isoformat(), **{who: side['nights'][d] for who, side in sides.items()}} for d in _days(first, week.week_end)]}


def people(week, suffix, names):
    """{name: [NBA team, positions, points a game or None]} for the page's lists and the free-agent search."""
    abv, points = abbreviations(), week.league.is_points
    return {n: [abv.get(s['TEAM'], s['TEAM']), '/'.join(s['Positions']), round(float(s.get(f'FPTS{suffix}') or 0)) if points else None]
            for n, s in ((n, week.stats[n]) for n in names if n in week.stats)}


def team_days(week):
    """{NBA team: [ISO days it plays this week]}, from today on in a week under way."""
    abv, start = abbreviations(), week.start_day
    return {abv.get(t, t): sorted(d.isoformat() for d in g if d >= start) for t, g in week.schedule.items()}


# ---------------------------------------------------------------- a player's nights and the hurt teammates behind them

def hurt_teammates(pid, day, today, surges):
    """[{'id', 'name', 'out', 'injury', 'back'}] whose return would cost him minutes on `day`, worst first: claim_timing's own rules."""
    import claim_timing as ct
    import role_minutes as rm
    surge = surges.get(pid)
    names = dict(ct.to_check(surge, today))
    cost = {}
    for _, minutes, back, j in rm.costly_returns(pid, day, today):
        cost[j] = minutes
        if not ct.early(surge, today) and ct.soon(back, today):
            names.setdefault(j, None)
    s = rm.season(today)
    reports = rm.context(today, rm.tonight_sheet(today))['reports']
    rows = []
    for j in names:
        rep = reports.get(j) or {}
        back = rep.get('return_date')
        rows.append({'id': j, 'name': s.names.get(j, str(j)), 'out': bool(rm.ruled_out(j, day, today)), 'injury': rep.get('injury_type'),
                     'back': back.isoformat() if back else None})
    return sorted(rows, key=lambda r: -cost.get(r['id'], 0))[:HURT_ROWS]


def swing(week, suffix, name, pid, day, today, hurt, usual):
    """The hurt teammate who moves `name` most on `day` (25%+ to sit, not certain, COST_MIN minutes): {'name', 'out', 'sits': [pts, min],
    'plays': [pts, min]}, or None. usual = his [pts, min] that night."""
    import role_minutes as rm
    s = rm.season(today)
    team = s.roster.get(pid)
    k = s.team_days(team, [day]).get(day) if team else None
    ctx = rm.context(today, rm.tonight_sheet(today))
    base = k and s.scenario(team, day, k, ctx, (rm.WEEK,), {}).get(pid)
    if not base:
        return None
    st, best = week.stats[name], None
    per_min = float(st.get(f'FPTS{suffix}') or 0) / max(float(st.get(f'MIN{suffix}') or 0), 1.0) if week.league.is_points else 0.0
    for r in hurt:
        if not rm.COST_CHANCE <= s.p_out(r['id'], team, day, k, ctx) < 1:
            continue
        both = [s.scenario(team, day, k, ctx, (rm.WEEK,), {r['id']: chance}).get(pid) for chance in (1.0, 0.0)]
        if not all(both):
            continue
        sits, plays = (x['delta'][rm.WEEK] - base['delta'][rm.WEEK] for x in both)
        if sits - plays >= rm.COST_MIN and (best is None or sits - plays > best[0]):
            at = lambda m: [round((usual[0] or 0) + m * per_min) if usual[0] is not None else None, round(usual[1] + m)]  # noqa: E731
            best = (sits - plays, {'name': r['name'], 'out': r['out'], 'sits': at(sits), 'plays': at(plays)})
    return best and best[1]


def player_nights(week, suffix, wanted):
    """{name: {'team', 'positions', 'avg', 'nights': {ISO day: {'opp', 'pts', 'min', 'out'?, 'chance'? (coming back from injury), 'swing'?}}, 'hurt', 'up'}} for `wanted`
    ({name: first day that matters}): his games from today to the week's end. up: minutes a game gained lately (role_minutes.surges)."""
    import role_minutes as rm
    from daily_leaders import nba_today
    today = nba_today()
    opp_of, about, mf, out = opponents_by_day(week.week_start, week.week_end), people(week, suffix, wanted), week.minutes_factor(suffix), {}
    pf = week.points_factor(suffix) if week.league.is_points else mf
    try:
        surges = rm.surges(today)
    except Exception as e:   # the numbers stand without the names behind them
        print(f'matchup view surges: {e}')
        surges = {}
    for name, start in wanted.items():
        st = week.stats.get(name)
        if not st:
            continue
        pid, nights = st.get('NBA_ID'), {}
        for d in _days(week.start_day, week.week_end):
            opp = opp_of.get((st['TEAM'], d))
            if not opp:
                continue
            f, fp = mf.get(name, {}).get(d, 1.0), pf.get(name, {}).get(d, 1.0)
            nights[d] = {'opp': opp, 'pts': round(float(st.get(f'FPTS{suffix}') or 0) * fp, 1) if week.league.is_points else None,
                         'min': round(float(st.get(f'MIN{suffix}') or 0) * f)}
            if chance_to_play(week, name, d) < 0.5:
                nights[d]['out'] = True
            if d in week.return_odds.get(name, {}):
                nights[d]['chance'] = round(week.return_odds[name][d], 2)
        hurt, first = [], next((d for d in sorted(nights) if d >= start), None)
        if first and pid in _rostered(today):
            try:
                hurt = hurt_teammates(pid, first, today, surges)
                for d, n in nights.items():
                    w = None if n.get('out') else swing(week, suffix, name, pid, d, today, hurt, (n['pts'], n['min']))
                    if w:
                        n['swing'] = w
            except Exception as e:   # never block the page on it
                print(f'matchup view {name}: {e}')
        team, positions, avg = about[name]
        out[name] = {'team': team, 'positions': positions, 'avg': avg, 'nights': {d.isoformat(): n for d, n in nights.items()},
                     'hurt': [{k: v for k, v in r.items() if k != 'id'} for r in hurt], 'up': round((surges.get(pid) or {}).get('min') or 0, 1)}
    return out


def _rostered(today):
    import role_minutes as rm
    s = rm.season(today)
    return s.roster if s else {}


# ---------------------------------------------------------------- the week plan's moves

def pair_moves(moves):
    """[(add, the drop that makes room for him or None)] in the plan's order: the i-th add of a day with its i-th drop."""
    out = []
    for t in sorted({m['t'] for m in moves}):
        adds, drops = ([m for m in moves if m['t'] == t and m['type'] == kind] for kind in ('add', 'drop'))
        out += [(a, drops[i] if i < len(drops) else None) for i, a in enumerate(adds)]
    return out


def plan_view(lg, inst, plan, week, suffix, judged, base, none, real, rival, opponent, start):
    """The week plan's part of the page: week_view under the plan's own rosters, and per add {'add', 'drop', 'date', 'gain': win chance he
    brings, 'alternatives': [{'name', 'win_chance'}]}. `start`: (roster, il) the plan starts from; real: claim_planner.realistic."""
    import claim_planner as cp
    from datetime import date
    from fantasy_team_helper import get_team_by_abv
    days = [date.fromisoformat(d) for d in inst.days]
    active, il, rosters = list(start[0]), list(start[1]), {}
    for t, d in enumerate(days):
        active, il = cp.end_state(active, il, [m for m in plan.moves if m['t'] == t])
        rosters[d] = active
    to_come = {**judged['late'], **{d: b + cp.STREAM_CAPTURE * (a - b) for d, a, b in zip(days, judged['per_day'], base['per_day'])}}
    team = get_team_by_abv(lg, opponent) if opponent else None
    view = week_view(week, suffix, lambda d: rosters.get(d, start[0]), team, to_come, rival * cp.CLAIM_FPTS,
                     {d: inst.stored_lineup[t] for t, d in enumerate(days) if plan.frozen and plan.frozen[t]},
                     {'mine': real['plan'][0], 'theirs': real['opponent_points']})

    def win(moves):
        x = copy.copy(plan)
        x.moves = moves
        return cp.realistic(lg, inst, none, base, cp.score_judge(inst, x, week), rival)['plan'][1]
    taken, moves = {m['player'] for m in plan.moves}, []
    for add, drop in pair_moves(plan.moves):
        # without him the dropped player keeps the spot until the day the plan would have dropped the pickup again
        without = [{**m, 'player': drop['player']} if m['type'] == 'drop' and m['player'] == add['player'] and drop else m
                   for m in plan.moves if m is not add and m is not drop and not (m['type'] == 'drop' and m['player'] == add['player'] and not drop)]
        pool = [q for q, d in inst.players.items() if not d.owned and q not in taken and d.first_add is not None and d.first_add <= add['t'] and sum(d.v[add['t']:]) > 0]
        pool = sorted(pool, key=lambda q: -sum(inst.players[q].v[add['t']:]))[:ALT_POOL]
        swapped = lambda q: [{**m, 'player': q} if m['player'] == add['player'] else m for m in plan.moves]  # noqa: E731
        best = sorted(((win(swapped(q)), q) for q in pool), reverse=True)[:ALTERNATIVES]
        moves.append({'add': add['player'], 'drop': drop and drop['player'], 'date': inst.days[add['t']],
                      'gain': round(float(real['plan'][1] - win(without)), 4),
                      'alternatives': [{'name': q, 'win_chance': round(float(w), 4)} for w, q in best]})
    wanted = {}
    for m in moves:
        day = date.fromisoformat(m['date'])
        for n in [m['add'], m['drop'], *(a['name'] for a in m['alternatives'])]:
            if n:
                wanted.setdefault(n, day)
    for m in plan.moves:
        wanted.setdefault(m['player'], days[m['t']])
    return {**view, 'moves': moves, 'players': player_nights(week, suffix, wanted)}


# ---------------------------------------------------------------- category leagues: a claim and who could go for him

def _first_tip(week, name, day, tips):
    """ISO start of his team's game on `day` (ESPN's schedule, one short try a day), or None."""
    import daily_leaders
    from week_actuals import _team_name
    if day not in tips:
        try:
            tips[day] = {_team_name(t): start for t, start in daily_leaders.tip_offs(day).items()}
        except Exception as e:   # ESPN down: the day alone
            print(f'matchup view tips {day}: {e}')
            tips[day] = {}
    return tips[day].get(_team_name(week.stats[name]['TEAM']))


# The zone whose Monday midnight refills each platform's weekly pickups (owner, 2026-12-26). Yahoo's is 3 am ET: our
# Courtside adds from 3:00 am Monday counted toward the new week.
CLAIM_RESET = {'fantrax': 'America/New_York', 'yahoo': 'America/Los_Angeles'}


def claim_reset(league, week_start):
    """When a one-pickup league's claim for the week of `week_start` opens. Every team's refills at once, so its free
    agents are first come, first served from then. None for any other league."""
    zone = CLAIM_RESET.get(league.platform)
    if league.claims_per_week != 1 or not zone:
        return None
    return datetime.combine(week_start - timedelta(days=week_start.weekday()), time(), ZoneInfo(zone))


def bid_hold(league, week_start):
    """In a guillotine stage's first week, when the cut teams' players have been bid on; else None. Until then the week's one
    pickup is held for them (owner, 2026-12-26): they come out Monday morning, the bids run at 3 pm Eastern."""
    reset, stages = claim_reset(league, week_start), league.stage_weeks
    if not reset or not league.waivers['faab_budget']:
        return None
    first_weeks = {1 + sum(stages[:k]) for k in range(1, len(stages))}
    number = next((n for n, w in enumerate(league.weeks(), 1) if w['start'] == week_start.isoformat()), None)
    return datetime.combine(reset.date(), time(15), ZoneInfo('America/New_York')) if number in first_weeks else None


def claim_options(week, roster, theirs, suffix, ranked, droppable, owned):
    """{'win_chance' with no claim, 'resets': claim_reset, 'hold': bid_hold, 'price': in a hold, waiver_bids.prices, 'claims': [{'add', 'date': the claim's day, 'due', 'by': his
    first game from then, 'on_waivers': still on them when the reset opens the claim, 'drops': [{'drop', 'win_chance',
    'expected'}] best first}], 'players'} for `ranked`'s top CLAIM_ROWS adds. drop None = an open spot. A one-pickup
    league also gets the next ones down until CLAIM_ROWS of them are free agents at the reset (the midnight race)."""
    import lineup_optimizer as lo
    from player_stats import category_win_chances, week_win_chance
    league = week.league
    win = lambda totals: category_win_chances(totals, theirs, league)  # noqa: E731
    base = win(week.team(roster, suffix, owned).totals)
    claims, wanted, tips = [], {}, {}
    options = lo.drop_options(league, roster, set(roster) - set(droppable))
    resets = claim_reset(league, week.week_start)
    waits = lambda m: bool(resets) and week.waivers.get(m.add, date.min) >= resets.date()  # noqa: E731
    shown = ranked[:CLAIM_ROWS]
    if resets:
        shown = shown + [m for m in ranked[CLAIM_ROWS:] if not waits(m)][:sum(map(waits, shown))]
    hold = bid_hold(league, week.week_start)
    if hold:   # the bid targets: the best CLAIM_ROWS still on waivers
        listed = {m.add for m in shown}
        shown = shown + [m for m in [m for m in ranked if waits(m)][:CLAIM_ROWS] if m.add not in listed]
    for m in shown:
        rows = []
        for drop in options:
            if drop and not week.can_drop_on(drop, m.day):
                continue
            if league.daily_lineups:
                side = week.team(roster + [m.add], suffix, owned, lo._claim_windows(None, m.add, drop, m.day))
            else:
                side = week.team([p for p in roster if p != drop] + [m.add], suffix, owned)
            chances = win(side.totals)
            rows.append({'drop': drop, 'win_chance': round(week_win_chance(chances.values()), 4), 'expected': round(sum(chances.values()), 2)})
        # the ranking's own drop leads: it weighs more than this week's win chance
        rows.sort(key=lambda r: (r['drop'] != m.drop, -r['win_chance']))
        rows = rows[:CLAIM_DROPS]
        due = next((d for d in week.add_games(m.add) if d >= m.day), m.day)   # no hurry before his first game
        claims.append({'add': m.add, 'date': m.day.isoformat(), 'due': due.isoformat(), 'by': _first_tip(week, m.add, due, tips),
                       'on_waivers': waits(m), 'drops': rows})
        for n in [m.add, *(r['drop'] for r in rows)]:
            if n:
                wanted.setdefault(n, m.day)
    price, target = None, next((c['add'] for c in claims if c['on_waivers']), None)
    if hold and target:
        import waiver_bids
        price = waiver_bids.prices(league, [target]).get(target)   # `tops` and `left` are the same for every target
    return {'price': price, 'win_chance': round(week_win_chance(base.values()), 4), 'resets': resets and resets.isoformat(),
            'hold': hold and hold.isoformat(), 'claims': claims,
            'players': player_nights(week, suffix, wanted)}
