"""Canon: what Fantrax itself counted for a matchup week.

The Lineup Optimizer's played part used to be guessed (today's rosters, best-fitting players each day). Fantrax
knows the truth: for each day, the players each team had in ACTIVE slots and their lines, so adds, drops, moves
to the bench and the opponent's real lineup are all in. `getLiveScoringStats` with `viewType='1'` + `date` is that
day; `viewType='2'` is the period totals (the number the matchup page shows, used to check ours against).

    fetch_day / period_totals: the Fantrax provider for canon.py (the shape, caching and back-off live there).

Only the nine categories Fantrax shows per player map here (SHORT); a league with others keeps ESPN's value for
those (week_actuals.canon_carried). Past days cache for hours, today and yesterday for a minute or two.
"""
import sys
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import canon

PLATFORM = 'fantrax'
SHORT = {'FG%': 'FG%', '3PTM': 'FG3M', 'FT%': 'FT%', 'PTS': 'PTS', 'REB': 'REB', 'AST': 'AST', 'ST': 'STL', 'BLK': 'BLK',
         'TO': 'TOV'}


def _call(league_id, **data):
    import pull_fantrax as pf
    return pf.call(pf.session(), league_id, 'getLiveScoringStats', sppId='-1', newView=True, **data)


def _stat_ids(reply):
    ids = {}
    for group in reply['scoringCategoriesPerGroup'].values():
        for c in group:
            if c['shortName'] in SHORT:
                ids[c['id']] = SHORT[c['shortName']]
    return ids


def _parse(reply, norm_name):
    """{team id: {'players': {norm name: {'name', 'stats'}, or {'name', 'waiting': True} for an ACTIVE-slot player with no line
    (`scorerMap` lists him, `statsMap` does not)}, 'total': {category: value}}} for one response."""
    ids = _stat_ids(reply)
    names = {}
    for status in reply['scorerMap'].values():
        for team in status.values():
            for entries in team.values():
                for e in entries:
                    names[e['scorer']['scorerId']] = e['scorer']['name']
    out = {}
    for team_id, groups in reply['statsPerTeam']['allTeamsStats'].items():
        active = groups.get('ACTIVE') or {}
        players, total = {}, {}
        for pid, v in (active.get('statsMap') or {}).items():
            stats = {ids[o['scipId']]: o['av'] for o in v['object2'] if o['scipId'] in ids}
            if pid.startswith('_'):
                total = stats
            elif pid in names:
                players[norm_name(names[pid])] = {'name': names[pid], 'stats': stats}
        for entries in reply['scorerMap'].get('ACTIVE', {}).get(team_id, {}).values():
            for e in entries:
                name = e['scorer']['name']
                players.setdefault(norm_name(name), {'name': name, 'waiting': True})
        out[team_id] = {'players': players, 'total': total}
    return out


def _day_or_empty(reply, data, norm_name):
    """A day with no NBA games (Election Day 2026-11-03) answers with the PREVIOUS scoring day's lineups, its own date
    in `displayedSelections.date`; counting that again doubled Monday's lines (2026-11-08: 4-5 in the app, 5-4 on Fantrax)."""
    served = reply.get('displayedSelections', {}).get('date')
    if data.get('viewType') == '1' and served and served != data['date']:
        return {}
    return _parse(reply, norm_name)


def _fetch(league_id, key, max_age, norm_name, **data):
    return canon.cached((PLATFORM, league_id, *key), max_age, lambda: _day_or_empty(_call(league_id, **data), data, norm_name))


def fetch_day(league, day, today, norm_name):
    """{team id: {norm name: player entry}} (canon.py) of the active-slot players Fantrax has on `day`."""
    got = _fetch(league.platform_league_id, ('day', day), canon.ttl(day, today), norm_name, date=day.isoformat(), viewType='1')
    return {team_id: g['players'] for team_id, g in got.items()}


def period_totals(league, last, norm_name):
    """{team id: {category: Fantrax's period total}} up to `last`: the number the matchup page shows."""
    got = _fetch(league.platform_league_id, ('period', last), canon.LIVE_TTL, norm_name, date=last.isoformat(), viewType='2')
    return {team_id: g['total'] for team_id, g in got.items()}


canon.register(sys.modules[__name__])


_claims = {}   # (fantrax league id, team id) -> (fetched at, claims left)


def forget_claims(league, team_id):
    """My roster just changed: the count from before the pickup would be built into the page (pull_fantrax.sync_my_team)."""
    _claims.pop((league.platform_league_id, team_id), None)


def claims_remaining(league, team_id):
    """Claims `team_id` has left in Fantrax's CURRENT period ("Claims Remaining (Week)" on the roster page), or None
    (not Fantrax, no id, unreachable). Fantrax only answers for the current period; cached LIVE_TTL, backs off like load()."""
    if league.platform != 'fantrax' or not league.platform_league_id or not team_id:
        return None
    lid, key = league.platform_league_id, (league.platform_league_id, team_id)
    today = datetime.now(ZoneInfo('America/New_York')).date()
    monday = today - timedelta(days=today.weekday())   # the count refills then: an older week's answer is not this one's
    hit = _claims.get(key)
    if hit and hit[2] == monday and time.time() - hit[0] < canon.LIVE_TTL:
        return hit[1]
    if canon.backed_off(PLATFORM, lid):
        return None
    try:
        import pull_fantrax as pf
        info = pf.roster_info(lid, team_id)['miscData']['transactionInfo']['info']   # shared with the roster refresh (pull_fantrax.sync_my_team)
        left = next(int(i['value']) for i in info if i['name'] == 'Claims Remaining (Week)')
    except (Exception, SystemExit) as e:
        print(f'fantrax claims: {e}')
        canon.back_off(PLATFORM, lid)
        return None
    _claims[key] = (time.time(), left, monday)
    return left
