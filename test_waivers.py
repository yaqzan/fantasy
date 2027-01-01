"""A player still on waivers is never offered as a free grab (2026-12-26: the midnight card and push would have named a
player a stage cut had just released)."""
from datetime import date

from lineup_alert import rush_picks
from pull_fantrax import waiver_date


def test_push_skips_waiver_players():
    claim = lambda name, waits: {'add': name, 'on_waivers': waits, 'drops': [{'drop': 'Mine', 'win_chance': 0.6}]}
    card = {'win_chance': 0.5, 'claims': [claim('Released', True), claim('Free', False), claim('Also', False)]}
    assert rush_picks(card, True) == [('Free', 'Mine'), ('Also', 'Mine')]
    assert rush_picks(dict(card, win_chance=0.7), True) == []   # the plan's pick is out: its stand-in has to help


def test_fantrax_waiver_date_has_no_year():
    tip = 'Waiver Wire - Off Sat Jan 2, 3:00 PM EST'
    assert waiver_date(tip, date(2026, 12, 31)) == date(2027, 1, 2)   # a past year would read as a free agent
    assert waiver_date(tip, date(2027, 1, 1)) == date(2027, 1, 2)
