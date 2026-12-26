"""When to make each add of the week plan (owner 2026-12-25): a real role change at once, before a rival; a short-term fill-in as
late as it costs nothing, once the news on the teammate he stands in for is in.

- early: a scorer coming back from a long absence, counted as a breakout (owner 2026-12-26: "he's just kind of returning
  from injury. That should be counted the same way"; role_alert.returns, back within LONG_DAYS), or a player worth KEEP_NOW of
  title chance, or his minutes jumped (role_minutes.surges) and it should last: no teammate behind it is back, and none who missed those games
  is due back within LONG_DAYS.
- else he can wait until `by`: the tip-off of the first game the plan wants from him, or of a player leaving that day's lineup if
  that is sooner (a tipped player is locked). `check`: the teammates still out who may be back within LONG_DAYS, and those the
  minutes model says would cost him real minutes in that game (role_minutes.costly_returns: a fill-in with no jump yet).
  Each is {'name', 'out'}: ruled out of that game as of now, else questionable (the card's red or amber dot).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

LONG_DAYS = 14   # a teammate back within two weeks makes the bigger role a short fill-in
KEEP_NOW = 0.005  # share of title chance (title_odds.values) from which an add is a player to keep, not a stream


def absent(surge):
    """The regulars behind his minutes who were hurt: one the coach benched makes a role change, not a fill-in."""
    return [c for c in [*surge['causes'], *surge['also_out']] if not c['benched']] if surge else []


def soon(back, today):
    """A return date (ISO) inside LONG_DAYS; none given counts as soon."""
    return (back or '') < (today + timedelta(days=LONG_DAYS)).isoformat()


def to_check(surge, today):
    """{id: name} of the teammates still out whose return could end his bigger role soon; no return date counts as soon."""
    return {c['id']: c['name'] for c in absent(surge) if c['p'] >= 0.5 and soon(c['back'], today)}


def early(surge, today):
    """His bigger role should last: act on it."""
    return bool(surge) and all(c['p'] >= 0.5 for c in absent(surge)) and not to_check(surge, today)


def deadline(inst, moves, add, tip):
    """(day index, ISO tip-off or None) by which `add` has to be made. tip(team, ISO day): its game's start, None if unknown."""
    t = add['t']
    game = inst.players[add['player']].game
    day = next((k for k in range(t, inst.T) if game[k]), inst.T - 1)   # no game left: by the week's last day, when claims reset
    leaving = [m['player'] for m in moves if m['type'] in ('drop', 'il_in') and t <= m['t'] <= day]
    teams = [inst.players[p].team for p in [add['player'], *leaving] if inst.players[p].game[day]]
    tips = [tip(team, inst.days[day]) for team in teams]
    return day, None if None in tips or not tips else min(tips, key=datetime.fromisoformat)


def tags(inst, moves, surge_of, on_waivers, today, tip, returns, ruled_out, keeper=lambda p: False):
    """{player added: {'early', 'day', 'by', 'check'}}. A waiver claim gets none: it is settled the day he clears.
    returns(player, ISO day): role_minutes.costly_returns; ruled_out(player id, ISO day)."""
    out = {}
    for m in moves:
        if m['type'] != 'add' or m['player'] in on_waivers:
            continue
        surge = surge_of(m['player'])
        day, by = deadline(inst, moves, m, tip)
        now, check = early(surge, today), to_check(surge, today)
        if keeper(m['player']):   # a rival takes him while we wait for his next tip-off
            now, check = True, {}
        if not now:   # a teammate who played while his minutes jumped does not undo the jump: those kept .94 of it over 5 games
            check |= {pid: name for name, _, back, pid in returns(m['player'], inst.days[day]) if soon(back, today) and pid not in check}
        out[m['player']] = {'early': now, 'day': inst.days[day], 'by': by,
                            'check': [{'name': name, 'out': ruled_out(pid, inst.days[day])} for pid, name in check.items()]}
    return out


def live_tags(inst, moves, week):
    """tags() for the week under way, from the live minutes surges and ESPN's schedule."""
    import daily_leaders
    import role_minutes
    from week_actuals import _team_name
    surges = role_minutes.surges(week.today, fresh=True)   # the page is cached on today's reports, so are its tags
    starts, down = {}, []

    def tip(team, day):
        if day not in starts and not down:
            try:
                starts[day] = {_team_name(name): start for name, start in daily_leaders.tip_offs(date.fromisoformat(day)).items()}
            except Exception as e:   # ESPN down: the days alone, no second wait
                print(f'claim timing: {day}: {e}')
                down.append(day)
        return starts.get(day, {}).get(team)
    on_waivers = {p for p, d in week.waivers.items() if d >= week.start_day}
    pid = lambda p: week.stats.get(p, {}).get('NBA_ID')  # noqa: E731
    from title_odds import TITLE_FPTS   # a title-priced plan's keep is share x 100 x TITLE_FPTS
    import role_alert
    try:   # a returner has no minutes jump to read: no earlier games to jump from
        found, names = role_alert.coming_back(week.league, week.today, recent=LONG_DAYS)
        back = {names.get(f['player_id']) for f in found}
    except Exception as e:   # the other rules still stand
        print(f'claim timing: returners: {e}')
        back = set()
    keeper = lambda p: p in back or (  # noqa: E731
        getattr(inst, 'titled', False) and inst.players[p].keep >= KEEP_NOW * 100 * TITLE_FPTS)
    return tags(inst, moves, lambda p: surges.get(pid(p)), on_waivers, week.today, tip,
                lambda p, day: role_minutes.costly_returns(pid(p), date.fromisoformat(day), week.today),
                lambda j, day: role_minutes.ruled_out(j, date.fromisoformat(day), week.today), keeper)
