"""Rules (owner 2026-12-24): the Matchup pages stay cached through live games and are rebuilt when a game's final box score comes
in; the rebuild runs right after a data pull, and never while another pull is still writing."""
import time
from types import SimpleNamespace

import daily_leaders
import page_cache
import pulls


def test_a_page_is_kept_through_a_live_game_until_its_box_score_is_final(monkeypatch):
    league = SimpleNamespace(id='x', name='x', settings={}, platform='yahoo')
    today = daily_leaders.nba_today()
    slate = {'fetched': 0, 'scoreboard': [{'id': '1', 'state': 'in'}], 'games': {'1': {'pts': 10}}, 'final': set()}
    monkeypatch.setattr(daily_leaders, '_days', {today: slate})
    monkeypatch.setattr(page_cache, '_table_times', lambda: ({}, True))
    monkeypatch.setattr(page_cache, '_store', {})
    built = []
    page = lambda: page_cache.serve(league, ('plan',), lambda: (built.append(1) or len(built), 200))[0]  # noqa: E731
    assert page() == 1
    slate['games']['1'] = {'pts': 30}   # the live score moves
    assert page() == 1
    slate['final'].add('1')
    assert page() == 2


def test_the_rebuild_waits_for_a_pull_still_writing_and_is_not_lost(monkeypatch, tmp_path):
    warmed = []
    monkeypatch.setattr(pulls, 'LOCKS', tmp_path)
    monkeypatch.setattr(page_cache, 'serving', True)
    monkeypatch.setattr(page_cache, 'SETTLE', 0.02)
    monkeypatch.setattr(page_cache, '_table_times', lambda: ({}, True))
    monkeypatch.setattr(page_cache, 'warm', lambda: warmed.append(1))
    with pulls.writing('rotation'):
        page_cache.after_pull('yahoo')
        time.sleep(0.3)
        assert warmed == []
    deadline = time.time() + 5   # the rotation poller found nothing new, so it asks for nothing itself
    while page_cache._warming and time.time() < deadline:
        time.sleep(0.02)
    assert warmed == [1]
