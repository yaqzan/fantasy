"""Rule (owner 2026-12-26): with an open roster spot a pickup drops nobody. The guillotine page said "add Eason, drop Edwards" with 9 of 10
spots filled: Edwards was out, so dropping him tied with the open spot."""
from types import SimpleNamespace

from lineup_optimizer import drop_options


def test_an_open_spot_drops_nobody():
    league = SimpleNamespace(roster_size=3)
    assert drop_options(league, ['Star, out', 'B']) == [None]
    assert drop_options(league, ['Star, out', 'B', 'C'], keep={'B'}) == ['Star, out', 'C']
