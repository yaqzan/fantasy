"""Owner 2026-12-26: a one-pickup league's claim refills at the platform's Monday midnight (Fantrax Eastern, Yahoo
Pacific)."""
from datetime import date, datetime, timezone
from types import SimpleNamespace

from matchup_view import bid_hold, claim_reset


def test_claim_reset():
    monday = date(2026, 12, 28)
    utc = lambda platform, claims=1: (at := claim_reset(SimpleNamespace(platform=platform, claims_per_week=claims), monday)) and at.astimezone(timezone.utc)
    assert utc('fantrax') == datetime(2026, 12, 28, 5, tzinfo=timezone.utc)
    assert utc('yahoo') == datetime(2026, 12, 28, 8, tzinfo=timezone.utc)
    assert utc('yahoo', claims=5) is None and utc('manual') is None


def test_hold_for_the_bids():
    """Owner 2026-12-26: in a guillotine stage's first week the one pickup waits for the 3 pm bids, not midnight."""
    weeks = [{'start': d} for d in ('2026-12-21', '2026-12-28', '2027-01-04', '2027-01-11')]
    league = SimpleNamespace(platform='fantrax', claims_per_week=1, waivers={'faab_budget': 1000}, stage_weeks=[3, 3],
                             weeks=lambda: weeks)
    assert bid_hold(league, date(2027, 1, 11)).astimezone(timezone.utc) == datetime(2027, 1, 11, 20, tzinfo=timezone.utc)
    assert bid_hold(league, date(2026, 12, 21)) is None   # the season's first stage: nobody has been cut
    assert bid_hold(league, date(2027, 1, 4)) is None
