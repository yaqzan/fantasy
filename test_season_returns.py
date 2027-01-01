"""Rule (owner 2027-01-01): in the season view a short injury does not stay against a player all season. His own
games-played rate already counts missed games, so the chance he is back is read beside a healthy player's; without that the
offer board said giving up two returning stars gained title chance it did not."""
from datetime import date
from types import SimpleNamespace

import lineup_optimizer as lo
import role_minutes

DAY = date(2027, 3, 20)


class _Season:
    abv_of_full = {'Team': 'TM'}
    streak = {('TM', 3): 9}

    def team_days(self, team, days):
        return {d: k for k, d in enumerate(days, 1)}

    def healthy_out(self, pid, k):
        return 0.16


def test_a_returner_far_ahead_reads_like_a_healthy_player(monkeypatch):
    stats = {n: {'NBA_ID': i, 'TEAM': 'Team'} for i, n in enumerate(('Short', 'Long', 'LongGameTime'), 1)}
    back = {'status': 'Out', 'return_date': date(2027, 1, 2), 'quality': 'long'}
    reports = {1: {**back, 'quality': 'short'}, 2: back,
               3: {**back, 'fantasy_status': 'GTD', 'comment': 'Questionable'}}   # p_out reads this one as a short date
    monkeypatch.setattr(role_minutes, 'season', lambda today: _Season())
    monkeypatch.setattr(role_minutes, 'tonight_sheet', lambda today: {})
    monkeypatch.setattr(role_minutes, 'context', lambda today, sheet: {'reports': reports})
    week = SimpleNamespace(stats=stats, schedule={'Team': {DAY: 1}}, today=date(2027, 1, 1),
                           returning={n: {DAY: 0.76} for n in stats})
    lo.Week.use_rates(week, {}, set(), season=True)   # the call season_odds makes
    got = {n: days[DAY] for n, days in week.returning.items()}
    assert got['Short'] > 0.89 and got['LongGameTime'] > 0.89   # was .76 to the season's last game
    assert got['Long'] == 0.76
