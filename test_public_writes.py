"""Who may write to the app (backend/app.py `_public_site_is_read_only`).

    py -m pytest test_public_writes.py

Every request uses a method its path has no handler for, so 405 means the guard let it through and nothing runs.
"""
from types import SimpleNamespace

import pytest

import live_roster
import pulls
from backend.app import PORT, app

LOCAL = f'127.0.0.1:{PORT}'
SITE = 'fantasy.example'
TUNNEL = {'Host': SITE, 'Cf-Ray': 'test'}
EDIT, PUBLIC = '/api/no-such-write', '/api/calculate-zscores'


@pytest.mark.parametrize('path, headers, status', [
    (EDIT, {'Host': LOCAL}, 405),
    (EDIT, {'Host': f'localhost:{PORT}', 'Origin': f'http://localhost:{PORT}'}, 405),
    (EDIT, {'Host': f'evil.example:{PORT}'}, 403),
    (EDIT, {'Host': f'evil.example:{PORT}', 'Origin': f'http://evil.example:{PORT}'}, 403),
    (EDIT, {'Host': LOCAL, 'Origin': 'https://evil.example'}, 403),
    (EDIT, {'Host': LOCAL, 'Origin': 'null'}, 403),
    (EDIT, TUNNEL, 403),
    (EDIT, {**TUNNEL, 'Origin': f'https://{SITE}'}, 403),
    (EDIT, {**TUNNEL, 'Host': LOCAL}, 403),
    (PUBLIC, TUNNEL, 405),
    (PUBLIC, {**TUNNEL, 'Origin': f'https://{SITE}'}, 405),
    (PUBLIC, {**TUNNEL, 'Origin': 'https://evil.example'}, 403),
])
def test_only_the_owner_on_this_machine_writes(path, headers, status):
    """AGENTS.md "Public and read-only" (owner 2026-12-19, after a visitor saved League settings through the open
    site): only PUBLIC_WRITES get in through the tunnel, and no other website gets a write in, by either door."""
    assert app.test_client().delete(path, headers=headers).status_code == status


def test_visitors_cannot_run_league_sync_after_league_sync(monkeypatch):
    """The pull-down's full sync is open to visitors and costs ~27 Yahoo calls on the owner's login: one at a time, and not
    again within FULL_EVERY (2026-12-26)."""
    running, started = [None], []

    def popen(*args, **kwargs):
        started.append(args)
        return SimpleNamespace(poll=lambda: running[0])
    monkeypatch.setattr(live_roster.subprocess, 'Popen', popen)
    monkeypatch.setattr(live_roster, '_full', {})
    monkeypatch.setattr(pulls, 'running', lambda: [])
    league = SimpleNamespace(platform='yahoo', platform_league_id='1')
    assert live_roster.sync_league(league) and live_roster.sync_league(league) and len(started) == 1
    running[0] = 0   # it is done
    assert not live_roster.sync_league(league) and len(started) == 1
    live_roster._full['yahoo']['at'] -= live_roster.FULL_EVERY
    monkeypatch.setattr(pulls, 'running', lambda: ['yahoo'])   # the hourly task is at it
    assert live_roster.sync_league(league) and len(started) == 1
