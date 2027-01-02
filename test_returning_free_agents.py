"""Rule (owner 2027-01-02): an Out free agent is a pickup from his ESPN return date, never before it. A claim can't be undone, so one
spent on a player who is still out is lost."""
from datetime import date
from types import SimpleNamespace

import lineup_optimizer as lo

MON, WED, FRI = date(2027, 1, 4), date(2027, 1, 6), date(2027, 1, 8)


def _week(daily=True):
    names = ('Healthy', 'Back Wed', 'Too soon', 'No date', 'Rostered')
    week = SimpleNamespace(league=SimpleNamespace(daily_lineups=daily), stats={n: {'TEAM': 'T', 'Z-VALUE_projected': 1} for n in names},
                           injured=set(names[1:]), remaining={'T': {MON: 1, WED: 1, FRI: 1}}, actual=None, waivers={}, start_day=MON,
                           returning={'Back Wed': {MON: 0.0, WED: .6, FRI: .7}, 'No date': {FRI: .6}, 'Rostered': {FRI: .6}},
                           return_dates={'Back Wed': WED, 'Too soon': FRI, 'Rostered': WED})
    for f in ('available', 'free_agents', 'first_claim_day', 'add_games', 'add_days'):
        setattr(week, f, getattr(lo.Week, f).__get__(week))
    return week


def test_an_out_free_agent_is_a_pickup_only_from_his_return(monkeypatch):
    monkeypatch.setattr(lo, 'get_available_players', lambda league, stats: {'Healthy'})
    monkeypatch.setattr(lo, 'get_all_taken_players', lambda league: ['Rostered'])
    week = _week()
    assert set(week.free_agents('_projected')) == {'Healthy', 'Back Wed'}
    assert week.add_days('Back Wed') == [WED, FRI]
    assert week.add_days('Healthy') == [MON, WED, FRI]
    assert week.add_days('Too soon') == []
    assert _week(daily=False).available() == {'Healthy'}
