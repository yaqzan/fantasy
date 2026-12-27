"""Owner 2026-12-27: the roster sync eliminates the teams a guillotine's commissioner has cut, with undo."""
import json
from datetime import date

from peewee import SqliteDatabase

import pull_fantrax
from fantasy_database import FantasyTeam, FantasyTeamPlayer, League, MatchupResult, Player
from fantasy_team_helper import eliminate_team, restore_team
from leagues import LeagueConfig


def test_undo_gives_back_the_auction_prices():
    """An elimination deletes the roster rows, and the draft price on them is stored nowhere else."""
    db = SqliteDatabase(':memory:')
    models = [League, Player, FantasyTeam, FantasyTeamPlayer]
    with db.bind_ctx(models):
        db.create_tables(models)
        League.create(id='t', name='t', settings='{}')
        team = FantasyTeam.create(id=1, name='t1', abv='t1', league='t')
        Player.create(id=1, name='p1')
        FantasyTeamPlayer.create(player_id=1, fantasy_team_id=1, player_name='p1', price=54)
        eliminate_team(team, 1)
        assert not FantasyTeamPlayer.select().exists()
        restore_team(LeagueConfig(League.get()), team)
        assert [(r.player_name, r.price) for r in FantasyTeamPlayer.select()] == [('p1', 54)]


def test_only_an_emptied_bottom_team_is_cut_and_undo_sticks(monkeypatch):
    """An elimination releases a whole roster and stops its sync, so it takes both signs (empty on Fantrax and bottom of
    the stage), and a team whose elimination was undone is never cut again. An emptied team that isn't bottom is pushed
    to the owner instead, while the stage still owes a cut."""
    pushed = []
    monkeypatch.setattr('pharos.incident', lambda key, problems, **kw: pushed.append(sorted(problems)))
    settings = {'elimination': {'stage_weeks': [1, 1], 'per_stage': 1},
                'schedule': [['2026-01-05', ''], ['2026-01-12', '']], 'num_teams': 3}
    db = SqliteDatabase(':memory:')
    models = [League, FantasyTeam, MatchupResult]
    cut = []
    monkeypatch.setattr(pull_fantrax, 'eliminate_team', lambda team, stage: cut.append((team.id, stage)))
    with db.bind_ctx(models):
        db.create_tables(models)
        row = League.create(id='t', name='t', settings=json.dumps(settings))
        teams = [FantasyTeam.create(id=i, name=f't{i}', abv=f't{i}', league='t') for i in (1, 2, 3)]
        for team, won in zip(teams, (0, 1, 1)):     # team 1 is bottom
            MatchupResult.create(league='t', week=1, team=team, w=won, l=1 - won, t=0, score=won)
        run = lambda empty, today=date(2026, 1, 12): pull_fantrax.eliminate_cut_teams(
            LeagueConfig(row), teams, empty, today, True)
        run(set())                  # bottom, but still holds players
        run({2})                    # empty, but not bottom
        run({1}, date(2026, 1, 11))     # the stage's last day
        assert cut == [] and pushed == [[], ['t2']]
        run({1, 2, 3})
        assert cut == [(1, 1)] and pushed[-1] == []     # the stage's one cut is made: nothing to report
        teams[0].restored_stage = 1
        run({1})
        assert cut == [(1, 1)] and pushed[-1] == []
