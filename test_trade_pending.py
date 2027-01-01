"""Rule (owner 2027-01-01): what Yahoo holds as my proposed trade is what the board marks, and an offer that needs a drop
links with it (without one Yahoo stops on a page whose Continue only reloads it)."""
import xml.etree.ElementTree as ET
from types import SimpleNamespace

import pytest

import lineup_optimizer
import pull_yahoo
import trade_board
from fantasy_database import FantasyTeam, FantasyTeamPlayer, League, Player, TradeOffer
from pull_yahoo import NS, parse_pending_trades
from trade_board import forced_drops


def _player(pid, source, dest):
    return (f'<player><player_id>{pid}</player_id><transaction_data><source_team_key>9.l.1.t.{source}</source_team_key>'
            f'<destination_team_key>{f"9.l.1.t.{dest}" if dest else ""}</destination_team_key></transaction_data></player>')


def test_a_pending_trade_reads_as_who_goes_where():
    root = ET.fromstring(f'<fantasy_content xmlns="{NS["y"]}"><transaction><transaction_key>9.l.1.pt.4</transaction_key>'
                         '<type>pending_trade</type><trader_team_key>9.l.1.t.11</trader_team_key>'
                         '<tradee_team_key>9.l.1.t.2</tradee_team_key><players>'
                         + _player(1, 11, 2) + _player(2, 2, 11) + _player(3, 11, None) + '</players></transaction></fantasy_content>')
    assert parse_pending_trades(root) == [{'key': '9.l.1.pt.4', 'trader': '11', 'tradee': '2', 'players': [(1, '11'), (2, '2')]}]


def test_players_given_from_il_free_no_spot():
    active, value = ['A', 'B', 'C'], {'A': 30.0, 'B': 10.0, 'C': 20.0}
    assert forced_drops(active, 3, ['Hurt1', 'Hurt2'], ['New'], value) == ['B']
    assert forced_drops(active, 3, ['Hurt1', 'Hurt2'], ['New'], value, flagged={'B'}) == ['C']
    assert forced_drops(active, 3, ['A', 'B'], ['New'], value) == []


def test_marking_from_yahoo_never_overrides_me_or_loses_a_trade(monkeypatch):
    """Rule: what I ticked stands; an offer gone from Yahoo is not a no the bars learn from, and becomes accepted when the
    rosters show it."""
    peewee = pytest.importorskip('peewee')
    db = peewee.SqliteDatabase(':memory:')
    models = [League, FantasyTeam, Player, FantasyTeamPlayer, TradeOffer]
    lg = SimpleNamespace(id='t', platform='yahoo', platform_league_id='1', my_team='ME', missing_trade_finder=lambda: None)
    listed = [('9.l.1.pt.4', 1, 2)]   # (key, my player, their player)

    def fetch(path):
        body = ''.join(f'<transaction><transaction_key>{k}</transaction_key><type>pending_trade</type>'
                       f'<trader_team_key>9.l.1.t.11</trader_team_key><tradee_team_key>9.l.1.t.2</tradee_team_key>'
                       f'<players>{_player(a, 11, 2)}{_player(b, 2, 11)}</players></transaction>' for k, a, b in listed)
        return ET.fromstring(f'<fantasy_content xmlns="{NS["y"]}">{body}</fantasy_content>')
    mine = ['Out']
    monkeypatch.setattr(pull_yahoo, 'fetch', fetch)
    monkeypatch.setattr(lineup_optimizer, '_roster', lambda team: list(mine))
    monkeypatch.setattr(trade_board, '_market_now', lambda *a, **k: {'they': 2.0, 'get': 20.0, 'give': 22.0})
    with db.bind_ctx(models, bind_refs=False, bind_backrefs=False):
        db.create_tables(models)
        for tid, abv in (('11', 'ME'), ('2', 'YOU')):
            FantasyTeam.create(name=abv, abv=abv, platform_team_id=tid, league='t')
        Player.insert_many([{'id': 1, 'name': 'Out', 'yahoo_id': 1}, {'id': 2, 'name': 'In', 'yahoo_id': 2}]).execute()
        row = lambda: TradeOffer.get()   # noqa: E731
        trade_board.record_pending(lg)
        assert row().status == 'offered' and row().sent_share == 0.1
        TradeOffer.update(status='declined').execute()   # my tick
        trade_board.record_pending(lg)
        assert row().status == 'declined'
        TradeOffer.update(status='offered').execute()
        listed.clear()
        trade_board.record_pending(lg)
        assert row().status == 'declined' and row().sent_share is None   # gone, not on the rosters: no bar learns
        mine[:] = ['In']
        trade_board.record_pending(lg)
        assert row().status == 'accepted' and row().sent_share == 0.1
