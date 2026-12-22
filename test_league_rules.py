"""League rules that change who scores: roster slots, daily lineups, points vs categories.

    py -m pytest test_league_rules.py

No database: leagues are built from settings documents, players are synthetic.
"""
import json
from datetime import date, timedelta
from types import SimpleNamespace

from leagues import LeagueConfig, hand_edit, slot_reach, validate_settings
from player_stats import calculate_auction_values, player_week_games

WEEK = [date(2026, 10, 26) + timedelta(days=i) for i in range(7)]

# Shapes of the three kinds of league the app serves (no real league's data).
POSITIONS_POINTS = {'scoring': {'type': 'points', 'points': {'PTS': 1, 'REB': 1.25, 'AST': 2}},
                    'roster': {'size': 13, 'active': 9, 'daily_lineups': True,
                               'slots': ['PG', 'SG', 'G', 'SF', 'PF', 'F', 'C', 'UTIL', 'UTIL']}}


def league(settings):
    return LeagueConfig(SimpleNamespace(id='t', name='t', is_active=True, settings=json.dumps(settings)))


def players(positions):
    """Identical players (same stats) that differ only in positions."""
    stats = {}
    for i, pos in enumerate(positions):
        stats[f'p{i}'] = {'TEAM': 'Team', 'Positions': pos, 'Reach': frozenset(slot_reach(pos)), 'Z-SCORE': 50.0,
                          'PTS': 20.0, 'REB': 8.0, 'AST': 5.0, 'STL': 1.0, 'BLK': 1.0, 'FG3M': 2.0, 'TOV': 2.0,
                          'FGA': 15.0, 'FGM': 7.0, 'FTA': 4.0, 'FTM': 3.0, 'WIN%': 0.5, 'GP': 60}
        stats[f'p{i}']['FPTS'] = 20 + 1.25 * 8 + 2 * 5
    return stats


def test_auction_values_skip_ineligible_players():
    """A high per-game value on too few (projected) games is not priced: $1, and the money goes to the rest."""
    league = SimpleNamespace(num_teams=2, teams_alive=2, roster_size=2, budget=10, price_exponent=1.0)
    stats = {'thin': {'VALUE_proj': 9.0, 'GP_proj': 10, 'ELIGIBLE_proj': False}}
    stats.update({f'p{i}': {'VALUE_proj': float(5 - i), 'GP_proj': 82, 'ELIGIBLE_proj': True} for i in range(6)})
    calculate_auction_values(stats, league, value_key='VALUE_proj', out_key='A')
    assert stats['thin']['A'] == 1
    assert sum(stats[f'p{i}']['A'] for i in range(4)) == 20
    assert stats['p0']['A'] > stats['p3']['A'] >= 1 and stats['p4']['A'] == 1


def test_a_stale_settings_form_keeps_the_synced_value():
    """League rules: a sync never overwrites the owner's hand edit, and saving an old form never undoes a sync."""
    opened = validate_settings({**POSITIONS_POINTS, 'platform': 'yahoo', 'trades': {'deadline': '2027-03-04'}})
    stored = validate_settings({**opened, 'trades': {**opened['trades'], 'deadline': '2027-03-11'}})   # synced meanwhile
    form = validate_settings({**opened, 'waivers': {**opened['waivers'], 'claims_per_week': 4}})       # the only edit
    saved = hand_edit(form, opened, stored, [])
    assert saved['trades']['deadline'] == '2027-03-11' and saved['waivers']['claims_per_week'] == 4
    assert saved['pinned'] == ['waivers.claims_per_week']


def test_no_room_tonight_for_a_tenth_man():
    """2026-12-21: with nine healthy starters seated, the plan still added a tenth man for tonight."""
    lg = league(POSITIONS_POINTS)
    stats = players([('PG',), ('SG',), ('G',), ('SF',), ('PF',), ('F',), ('C',), ('G',), ('F',), ('F',)])
    for i, p in enumerate(stats):
        stats[p].update({'Z-SCORE': 90.0 - i, 'MIN_projected': 30.0})
    stats['p9']['Z-SCORE'] = 80.5   # better than the only C, but he can't play C
    tonight = {'Team': {WEEK[0]: 0.5}}

    def games(**kw):
        return player_week_games(list(stats), stats, tonight, lg, availability=0.86, seats=True, **kw)[0]
    assert games(today=WEEK[0])['p6'] > 0.98        # the C keeps his slot
    assert games()['p9'] > 0.6                      # a later day: absences not known yet
    # the C's game is under way: his slot is not open to another C, and nobody is reshuffled into it
    stats['p9'].update({'Positions': ('C',), 'Reach': frozenset(slot_reach(('C',)))})
    held = {WEEK[0]: ['C', 'UTIL', 'UTIL']}
    got = player_week_games(['p9'], stats, tonight, lg, availability=0.86, seats=True, today=WEEK[0], held=held,
                            taken={WEEK[0]: 3})[0]
    assert got['p9'] == 0


def test_trade_finder_runs_where_its_engine_does():
    """Rulebook: the Trade Finder is on for a points league with Yahoo's stored lineups (points engine) and for a
    category league with daily lineups and trades all season (trade_finder_cats); off for a Fantrax points league and a
    guillotine whose trades open only in a stage's first week."""
    cats = {'platform': 'fantrax', 'num_teams': 16, 'scoring': {'type': 'categories', 'matchup': 'most_categories'},
            'categories': ['PTS', 'REB', 'AST', 'STL', 'BLK', 'FG3M', 'TOV', 'TS%', 'FT%', 'DD2', 'TECH'],
            'roster': {'size': 10, 'active': 6, 'daily_lineups': True}}
    assert league(cats).capabilities()['trade_finder']
    assert not league({**cats, 'elimination': {'stage_weeks': [3, 3, 3]}, 'trades': {'window': 'stage_start'}}
                      ).capabilities()['trade_finder']
    assert not league({**POSITIONS_POINTS, 'platform': 'fantrax'}).capabilities()['trade_finder']
    assert league({**POSITIONS_POINTS, 'platform': 'yahoo'}).capabilities()['trade_finder']
