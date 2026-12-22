"""pull_yahoo's parsers on XML shaped like Yahoo's Fantasy API v2 responses (no network, no DB).

    py -m pytest test_pull_yahoo.py
"""
import xml.etree.ElementTree as ET

from datetime import date

from pull_yahoo import parse_bids, parse_rosters

NS = 'xmlns="http://fantasysports.yahooapis.com/fantasy/v2/base.rng"'

ROSTERS = f"""<?xml version="1.0" encoding="UTF-8"?>
<fantasy_content {NS}><league><league_key>nba.l.1</league_key><teams count="1">
  <team><team_key>nba.l.1.t.3</team_key><team_id>3</team_id><name>Team Three</name>
    <roster><players count="2">
      <player><player_key>nba.p.1</player_key><name><full>Luka Dončić</full></name>
        <eligible_positions><position>PG</position><position>SG</position><position>G</position>
          <position>Util</position></eligible_positions><is_undroppable>1</is_undroppable></player>
      <player><player_key>nba.p.2</player_key><name><full>Test Center</full></name>
        <eligible_positions><position>C</position><position>Util</position><position>IL</position></eligible_positions>
        <is_undroppable>0</is_undroppable></player>
    </players></roster></team>
</teams></league></fantasy_content>"""


def test_rosters_keep_slot_positions_and_cant_cut():
    [team] = parse_rosters(ET.fromstring(ROSTERS.encode()))
    assert (team['team_id'], team['name']) == ('3', 'Team Three')
    luka, center = team['players']
    assert luka == {'name': 'Luka Dončić', 'positions': ['PG', 'SG', 'G'], 'undroppable': True, 'status': '', 'il': False}
    assert center == {'name': 'Test Center', 'positions': ['C'], 'undroppable': False, 'status': '', 'il': False}


def test_winning_bids_only_waiver_adds_on_the_eastern_date():
    # 1796871600 = 2026-12-10 03:00 UTC = Dec 9 22:00 Eastern: the claim's day is Dec 9
    def tx(status, bid, ts, players):
        return (f"<transaction><type>add/drop</type><status>{status}</status><timestamp>{ts}</timestamp>"
                + (f"<faab_bid>{bid}</faab_bid>" if bid is not None else '') + f"<players>{players}</players></transaction>")
    add = ("<player><name><full>Christian Braun</full></name><transaction_data><type>add</type>"
           "<source_type>waivers</source_type><destination_team_key>478.l.1.t.11</destination_team_key></transaction_data></player>")
    drop = ("<player><name><full>Jordan Poole</full></name><transaction_data><type>drop</type>"
            "<source_type>team</source_type></transaction_data></player>")
    fa_add = add.replace('waivers', 'freeagents')
    xml = (f"<fantasy_content {NS}><league><transactions>" + tx('successful', 26, 1796871600, add + drop)
           + tx('successful', 0, 1796871600, fa_add) + tx('failed', 30, 1796871600, add) + tx('successful', None, 1796871600, add)
           + "</transactions></league></fantasy_content>")
    assert parse_bids(ET.fromstring(xml.encode())) == [{'player': 'Christian Braun', 'bid': 26, 'day': date(2026, 12, 9), 'team_id': '11'}]
