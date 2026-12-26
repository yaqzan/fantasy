from datetime import date
from types import SimpleNamespace

import game_log


def test_an_espn_final_is_stored_in_nba_team_codes(monkeypatch):
    """2026-12-26: Christmas lines said GS where the season said GSW, so the keep rule read a trade, locked Gui Santos,
    and the week plan could not drop him for DiVincenzo."""
    stored = []

    class Query:
        def __init__(self, rows=()):
            self.rows = list(rows)

        def where(self, *a):
            return self

        def order_by(self, *a):
            return self

        def distinct(self):
            return self

        def tuples(self):
            return self.rows

        def scalar(self):
            return None

        def count(self):
            return 0

    field = type('Field', (), {'__eq__': lambda *a: True, '__lt__': lambda *a: True, '__ge__': lambda *a: True,
                               '__and__': lambda *a: True, '__hash__': object.__hash__})()
    player = SimpleNamespace(gp=0, stats_season=None, save=lambda: None)
    monkeypatch.setattr(game_log, 'Game', SimpleNamespace(select=lambda *a: Query(), date=field))
    monkeypatch.setattr(game_log, 'Player', SimpleNamespace(get_or_none=lambda *a: player, id=field))
    monkeypatch.setattr(game_log, 'GameLine', SimpleNamespace(
        select=lambda *a: Query(), get_or_none=lambda *a: None, game_date=field, season=field, player_id=field,
        replace=lambda **k: stored.append(k['team']) or SimpleNamespace(execute=lambda: None)))
    monkeypatch.setattr(game_log, 'DB', SimpleNamespace(atomic=lambda: __import__('contextlib').nullcontext()))
    monkeypatch.setattr(game_log, 'recompute', lambda *a: None)
    line = {'game_id': 1, 'team': 'GS', 'W': 1, 'MIN': 20, 'BLKA': 0, 'TECH': 0, **{c: 0 for c in game_log.BOX}}
    assert game_log.fold_espn(date(2026, 12, 25), [(1, line)], season='2026-27') == (1, 0)
    assert stored == ['GSW']
