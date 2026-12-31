"""Who may write to the app (backend/app.py `_public_site_is_read_only`).

    py -m pytest test_public_writes.py

Every request uses a method its path has no handler for, so 405 means the guard let it through and nothing runs.
"""
from types import SimpleNamespace

import pytest

import backend.app as web
import live_roster
import pulls
import submit_pickup
from backend.app import PORT, SUBMIT_PATH, app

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


TAILNET = 'machine.example.ts.net:8444'
SERVE = {'Host': TAILNET, 'Origin': f'https://{TAILNET}', 'X-Forwarded-For': '100.64.0.1'}   # as `tailscale serve` passes it on


@pytest.mark.parametrize('path, headers, status', [
    (SUBMIT_PATH, SERVE, 405),
    (SUBMIT_PATH, {'Host': LOCAL, 'Origin': f'http://{LOCAL}'}, 403),
    (SUBMIT_PATH, {'Host': LOCAL}, 403),
    (SUBMIT_PATH, {**SERVE, 'Cf-Ray': 'x'}, 403),
    (SUBMIT_PATH, {**SERVE, 'Cf-Connecting-Ip': '203.0.113.9'}, 403),
    (SUBMIT_PATH, {**SERVE, 'Cf-Visitor': 'x', 'Tailscale-User-Login': 'owner@example.com'}, 403),
    (SUBMIT_PATH, {**TUNNEL, 'Origin': f'https://{SITE}', 'Tailscale-User-Login': 'owner@example.com'}, 403),
    (SUBMIT_PATH, {**SERVE, 'Host': SITE}, 403),
    (SUBMIT_PATH, {**SERVE, 'Host': SITE, 'Origin': f'https://{SITE}'}, 403),
    (SUBMIT_PATH, {**SERVE, 'Host': 'machine.example.ts.net'}, 403),
    (SUBMIT_PATH, {k: v for k, v in SERVE.items() if k != 'Origin'}, 403),
    (SUBMIT_PATH, {**SERVE, 'Origin': 'https://evil.example'}, 403),
    (SUBMIT_PATH, {**SERVE, 'Origin': f'http://{TAILNET}'}, 403),
    (EDIT, SERVE, 403),
    ('/api/undroppable', SERVE, 403),
    (SUBMIT_PATH + '/', SERVE, 403),
])
def test_only_the_tailnet_page_submits_a_pickup(monkeypatch, path, headers, status):
    """Owner, 2026-12-28: "allow submit on tailscale". A submit drops a real player and can't be undone: never from the public
    site, whatever it forges, and the tailnet gets no other write the public site lacks."""
    monkeypatch.setattr(web, 'TAILNET_HOST', TAILNET)
    assert app.test_client().delete(path, headers=headers).status_code == status


def test_no_tailnet_host_no_submit_over_tailscale(monkeypatch):
    """FANTASY_TAILNET_HOST unset = off, also for a request with an empty Host."""
    monkeypatch.setattr(web, 'TAILNET_HOST', '')
    for host in (TAILNET, ''):
        assert app.test_client().delete(SUBMIT_PATH, headers={**SERVE, 'Host': host, 'Origin': f'https://{host}'}).status_code == 403


def test_a_pickup_is_sent_once_and_only_as_confirmed(monkeypatch):
    """An add / drop can't be undone: nothing goes out before the confirm, a token sends its own move once, and an answer that
    is not a plain success is 'unknown', never done and never sent again."""
    sent, now, answer = [], [1000.0], [{'code': 'EXECUTED'}]

    def post(platform, request):
        sent.append(request)
        if answer[0] is None:
            raise TimeoutError('no answer')
        return SimpleNamespace(json=lambda: {'responses': [{'data': {'txResponses': answer}}]})
    league = SimpleNamespace(id='x', name='X', platform='fantrax')
    monkeypatch.setattr(submit_pickup, '_post', post)
    monkeypatch.setattr(submit_pickup, '_keep', lambda reply: None)
    monkeypatch.setattr(submit_pickup, '_check', lambda lg, *names: (None, *(n and SimpleNamespace(name=n, yahoo_id=1) for n in names)))
    monkeypatch.setattr(submit_pickup, '_fantrax_request', lambda lg, team, add, drop: ({'json': 'the claim'}, 5, True))
    monkeypatch.setattr(submit_pickup, '_sent', {})
    monkeypatch.setattr(submit_pickup.time, 'time', lambda: now[0])
    monkeypatch.setattr(web, 'current_league', lambda: league)
    monkeypatch.setattr(web, 'TAILNET_HOST', TAILNET)
    call = lambda **body: app.test_client().post(SUBMIT_PATH, json=body, headers=SERVE)   # noqa: E731

    def ready():
        shown = call(add='A', drop='B').json
        return {k: shown[k] for k in ('token', 'add', 'drop', 'bid')}

    first = ready()
    for wrong in ({'add': 'C'}, {'drop': 'C'}, {'drop': None}, {'bid': 6}, {'token': 'guess'}, {'token': None}):
        assert call(**{**ready(), **wrong}).status_code == 409
    assert call(**first).status_code == 409   # a newer prepare replaced it
    late = ready()
    now[0] += submit_pickup.TOKEN_TTL + 1
    assert call(**late).status_code == 409
    assert sent == []

    good = ready()
    assert call(**good).json['status'] == 'done' and sent == [{'json': 'the claim'}]
    assert call(**good).status_code == 409 and len(sent) == 1
    assert call(add='A', drop='B').status_code == 409   # the card was closed and opened again: a claim still looks unsent
    for n, bad in enumerate((None, {'code': 'ERROR'}, {'code': 'EXECUTED', 'extraCode': 'PROMPT_FOR_OVERRIDE'}, {}), start=2):
        answer[0] = bad
        now[0] += submit_pickup.SENT_HOLD + 1
        again = ready()
        assert call(**again).json['status'] == 'unknown' and call(**again).status_code == 409 and len(sent) == n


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
