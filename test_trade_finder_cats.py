"""Category Trade Finder rules (trade_finder_cats.py).

    py -m pytest test_trade_finder_cats.py

Synthetic leagues and players; the one DB test runs on an in-memory SQLite copy of the tables.
"""
import json
from types import SimpleNamespace

import pytest
from peewee import SqliteDatabase

from fantasy_database import FantasyTeam, FantasyTeamPlayer, League, Player
from leagues import LeagueConfig
from player_stats import team_week_totals
import trade_finder
import trade_finder_cats as tc

CATS = ['AST-TOV', 'REB', 'BLK', 'STL', 'NFT', 'FG3M', 'TECH', 'BLKA', 'WIN%', 'TS%', 'PTS', 'FG%', 'FT%', 'EFG%', 'PPS']
SETTINGS = {'scoring': {'type': 'categories', 'matchup': 'most_categories'}, 'categories': CATS, 'my_team': 'ME',
            'roster': {'size': 10, 'active': 6, 'il_slots': 0, 'daily_lineups': True, 'slots': []}}


def league():
    return LeagueConfig(SimpleNamespace(id='t', name='t', is_active=True, settings=json.dumps(SETTINGS)))


def line(scale, suffix=''):
    """A synthetic per-game line with every component the categories read."""
    base = {'PTS': 20.0, 'REB': 7.0, 'AST': 5.0, 'TOV': 2.5, 'AST-TOV': 2.5, 'BLK': 0.8, 'STL': 1.1, 'FG3M': 2.0,
            'TECH': 0.1, 'BLKA': 0.9, 'FGA': 15.0, 'FGM': 7.2, 'FTA': 5.0, 'FTM': 4.1, 'NFT': 3.2}
    out = {f'{k}{suffix}': v * scale for k, v in base.items()}
    out[f'FGM{suffix}'] = 7.2 * scale ** 0.5      # ratios differ between players
    out[f'FTM{suffix}'] = min(4.1 * scale ** 0.3, 5.0 * scale)
    return out


def test_an_eliminated_team_is_not_an_all_play_opponent():
    """Guillotine: an eliminated team holds no players; counted as an opponent it hands every team a near-sure win."""
    db = SqliteDatabase(':memory:')
    models = [League, Player, FantasyTeam, FantasyTeamPlayer]
    with db.bind_ctx(models):
        db.create_tables(models)
        League.create(id='t', name='t', settings=json.dumps(SETTINGS))
        teams = {abv: FantasyTeam.create(id=i, name=abv, abv=abv, league='t', eliminated_stage=1 if abv == 'GONE' else None)
                 for i, abv in enumerate(['ME', 'ALIVE', 'GONE'], start=1)}
        stats = {}
        for i, (abv, scale) in enumerate([('ME', 0.9), ('ME', 1.0), ('ALIVE', 1.1), ('ALIVE', 1.2)], start=1):
            name = f'p{i}'
            Player.create(id=i, name=name)
            FantasyTeamPlayer.create(player_id=i, fantasy_team_id=teams[abv].id, player_name=name)
            stats[name] = line(scale)
        lg = league()
        rosters = trade_finder.team_rosters(lg)
    totals = {abv: team_week_totals(r['active'], stats, {p: 3 for p in r['active']}, {p: 1.5 for p in r['active']}, CATS)
              for abv, r in rosters.items()}
    mine = totals.pop('ME')
    assert tc.allplay(lg, mine, list(totals.values())) == tc.allplay(lg, mine, [totals['ALIVE']])


def test_additive_totals_equal_the_week_model():
    """Stage A's totals (components summed, ratios formed after) equal team_week_totals when no one is crowded out."""
    lg = league()
    suffix = '_projected'
    stats = {f'p{i}': line(s, suffix) for i, s in enumerate([0.6, 0.85, 1.0, 1.3, 1.7])}
    games = {'p0': 4, 'p1': 3, 'p2': 2.6, 'p3': 3.4, 'p4': 1}
    wins = {'p0': 2.1, 'p1': 1.4, 'p2': 1.0, 'p3': 2.2, 'p4': 0.4}
    want = team_week_totals(list(stats), stats, games, wins, lg.categories, suffix)
    parts = tc.parts_of(lg.categories)
    summed = sum(tc.player_parts(stats[p], games[p], wins[p], parts, suffix) for p in stats)
    got = tc.totals_of(summed, parts, lg.categories)
    for i, c in enumerate(lg.categories):
        assert got[i] == pytest.approx(want[c][0], rel=1e-12), c
