"""How often each manager in a Yahoo daily-lineup league sets a lineup. A lineup move = a player on the team on two
consecutive days whose slot changed (claims and trades alone don't count; Yahoo never moves a slot by itself). The offer
board tags partners who stopped or rarely set one: an offer to them likely goes unanswered."""
import json
import os
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.abspath(__file__))
WINDOW = 14   # days looked at
RARE = 3      # a lineup set on this many days or fewer in the window = "rarely"


def _day(lg, d, abv_of):
    """{team abv: {player: slot}} on day d, from Yahoo (past days cached under .cache/daily_rosters/<league>/)."""
    path = os.path.join(ROOT, '.cache', 'daily_rosters', lg.id, f'{d.isoformat()}.json')
    if os.path.exists(path):
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    import pull_yahoo as py
    root = py.fetch(f'league/nba.l.{lg.platform_league_id}/teams/roster;date={d.isoformat()}')
    out = {}
    for team in root.iter(f"{{{py.NS['y']}}}team"):
        abv = abv_of.get(py._text(team, 'y:team_id'))
        if abv:
            out[abv] = {py._text(p, 'y:name/y:full'): py._text(p, 'y:selected_position/y:position')
                        for p in team.findall('y:roster/y:players/y:player', py.NS)}
    if d < date.today() and len(out) == len(abv_of):   # a short answer is never kept: it would read as no moves
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(out, f)
    return out


def activity(lg, today=None):
    """{abv: {'days': days with a lineup move in the last WINDOW, 'last': the last such day (ISO) or None, 'level':
    'inactive' (none) | 'rare' (RARE or fewer) | 'active'}} for every team in the league."""
    from fantasy_database import FantasyTeam
    today = today or date.today()
    abv_of = {str(t.platform_team_id): t.abv for t in FantasyTeam.select().where(FantasyTeam.league == lg.id)}
    days = [today - timedelta(days=i) for i in range(WINDOW, 0, -1)]   # yesterday and the WINDOW-1 days before
    R = {d: _day(lg, d, abv_of) for d in [days[0] - timedelta(days=1)] + days}
    out = {}
    for abv in abv_of.values():
        moved = [d for d in days if any(slot != R[d - timedelta(days=1)].get(abv, {}).get(p, slot)
                                        for p, slot in R[d].get(abv, {}).items())]
        n = len(moved)
        out[abv] = {'days': n, 'last': moved[-1].isoformat() if moved else None,
                    'level': 'inactive' if n == 0 else 'rare' if n <= RARE else 'active'}
    return out
