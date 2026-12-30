"""Rule (owner 2026-12-30): two lesser players don't add up to a star. The offer board summed each player's value and counted
his last 10 games as half: it told the owner a league mate would take a fill-in plus a hot mid player for a star (+30% for
them), and a fill-in or two plus a good young player for a slumping big name."""
from trade_finder import VIEW_LINE, room_market, view_fpg

# (season, last-10) FPTS a game on the board the owner read
LINES = {'star': (46.0, 43.0), 'big_name': (39.9, 32.2), 'fifth': (22.5, 21.2), 'hot_mid': (37.3, 48.5),
         'young': (36.6, 34.4), 'spare': (29.0, 29.0), 'fill_in': (26.3, 28.7), 'cut': (25.2, 24.8)}
MV = {p: max(0.0, view_fpg(*s) - VIEW_LINE) for p, s in LINES.items()}


def test_the_offers_the_owner_called_silly():
    assert room_market(MV, ['fill_in', 'hot_mid'], ['star'], [])['they'] < 0   # "an instant refusal"
    for give, get in ((['fill_in', 'young'], ['big_name']), (['fill_in', 'young', 'spare'], ['big_name', 'fifth'])):
        m = room_market(MV, give, get, ['cut'])
        assert m['they'] < 0.10 * m['get'], (give, get, m)   # under the board's bar
