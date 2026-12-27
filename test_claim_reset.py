"""Owner 2026-12-26: a one-pickup league's claim refills at the platform's Monday midnight (Fantrax Eastern, Yahoo
Pacific)."""
from datetime import date, datetime, timezone
from types import SimpleNamespace

from matchup_view import claim_reset


def test_claim_reset():
    monday = date(2026, 12, 28)
    utc = lambda platform, claims=1: (at := claim_reset(SimpleNamespace(platform=platform, claims_per_week=claims), monday)) and at.astimezone(timezone.utc)
    assert utc('fantrax') == datetime(2026, 12, 28, 5, tzinfo=timezone.utc)
    assert utc('yahoo') == datetime(2026, 12, 28, 8, tzinfo=timezone.utc)
    assert utc('yahoo', claims=5) is None and utc('manual') is None
