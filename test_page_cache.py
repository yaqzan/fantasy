"""Rules (owner 2026-12-24): the Matchup pages stay cached through live games and are rebuilt when games tip off and when a
game's final box score comes in; the rebuild runs right after a data pull, and never while another pull is still writing."""
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import daily_leaders
import page_cache
import pulls


def test_a_page_is_kept_through_a_live_game_but_not_past_a_tip_off_or_a_final(monkeypatch):
    league = SimpleNamespace(id='x', name='x', settings={}, platform='yahoo')
    today = daily_leaders.nba_today()
    at = lambda hours: (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()  # noqa: E731
    board = [{'id': '1', 'state': 'pre', 'start': at(1)}, {'id': '2', 'state': 'pre', 'start': at(4)}]
    slate = {'fetched': 0, 'scoreboard': board, 'games': {}, 'final': set()}
    monkeypatch.setattr(daily_leaders, '_days', {today: slate})
    monkeypatch.setattr(daily_leaders, '_tips', {})
    monkeypatch.setattr(page_cache, '_stored_inputs', lambda league: ({}, True))
    monkeypatch.setattr(page_cache, '_store', {})
    built = []

    def page():
        daily_leaders._tips[today] = daily_leaders._tipped(slate)   # what each fetch of the slate does
        return page_cache.serve(league, ('plan',), lambda: (built.append(1) or len(built), 200))[0]
    assert page() == 1
    board[0]['start'] = at(0)           # its scheduled time comes: locked, though ESPN still says 'pre'
    assert page() == 2
    board[0]['state'] = 'in'
    slate['games']['1'] = {'pts': 30}   # it tips, the live score moves
    assert page() == 2
    slate['final'].add('1')
    assert page() == 3
    board[1]['start'] = at(-0.1)        # the late game (its own time: games due together share one rebuild)
    assert page() == 4


def test_the_rebuild_waits_for_a_pull_still_writing_and_is_not_lost(monkeypatch, tmp_path):
    warmed = []
    monkeypatch.setattr(pulls, 'LOCKS', tmp_path)
    monkeypatch.setattr(page_cache, 'serving', True)
    monkeypatch.setattr(page_cache, 'SETTLE', 0.02)
    monkeypatch.setattr(page_cache, '_table_times', lambda: ({}, set()))
    monkeypatch.setattr(page_cache, 'warm', lambda: warmed.append(1))
    with pulls.writing('rotation'):
        page_cache.after_pull('yahoo')
        time.sleep(0.3)
        assert warmed == []
    deadline = time.time() + 5   # the rotation poller found nothing new, so it asks for nothing itself
    while page_cache._warming and time.time() < deadline:
        time.sleep(0.02)
    assert warmed == [1]
