"""Who may write to the app (backend/app.py `_public_site_is_read_only`).

    py -m pytest test_public_writes.py

Every request uses a method its path has no handler for, so 405 means the guard let it through and nothing runs.
"""
import pytest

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
