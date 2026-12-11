"""pull_yahoo's parsers on XML shaped like Yahoo's Fantasy API v2 responses (no network, no DB).

    py -m pytest test_pull_yahoo.py
"""
import xml.etree.ElementTree as ET

from datetime import date

from pull_yahoo import parse_bids, parse_rosters, parse_slots, parse_waiver_rules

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

SETTINGS = f"""<?xml version="1.0" encoding="UTF-8"?>
<fantasy_content {NS}><league><settings><roster_positions>
  <roster_position><position>PG</position><count>1</count></roster_position>
  <roster_position><position>G</position><count>1</count></roster_position>
  <roster_position><position>C</position><count>2</count></roster_position>
  <roster_position><position>Util</position><count>2</count></roster_position>
  <roster_position><position>BN</position><count>4</count></roster_position>
  <roster_position><position>IL</position><count>2</count></roster_position>
</roster_positions></settings></league></fantasy_content>"""


def test_rosters_keep_slot_positions_and_cant_cut():
    [team] = parse_rosters(ET.fromstring(ROSTERS.encode()))
    assert (team['team_id'], team['name']) == ('3', 'Team Three')
    luka, center = team['players']
    assert luka == {'name': 'Luka Dončić', 'positions': ['PG', 'SG', 'G'], 'undroppable': True, 'status': '', 'il': False}
    assert center == {'name': 'Test Center', 'positions': ['C'], 'undroppable': False, 'status': '', 'il': False}


def test_settings_starting_slots():
    assert parse_slots(ET.fromstring(SETTINGS.encode())) == ['PG', 'G', 'C', 'C', 'UTIL', 'UTIL']


def test_injured_list_slot_and_weekly_adds():
    xml = f"""<fantasy_content {NS}><league><teams><team><team_id>11</team_id><name>T</name>
      <roster_adds><coverage_type>week</coverage_type><coverage_value>1</coverage_value><value>4</value></roster_adds>
      <roster><players>
        <player><name><full>Bench Guy</full></name><eligible_positions><position>C</position></eligible_positions>
          <selected_position><position>BN</position></selected_position></player>
        <player><name><full>Hurt Guy</full></name><eligible_positions><position>C</position><position>IL</position></eligible_positions>
          <selected_position><position>IL</position></selected_position></player>
      </players></roster></team></teams></league></fantasy_content>"""
    [team] = parse_rosters(ET.fromstring(xml.encode()))
    assert (team['adds_used'], team['adds_week']) == (4, 1)
    assert [p['il'] for p in team['players']] == [False, True]


def test_faab_balance_priority_and_waiver_rules():
    xml = f"""<fantasy_content {NS}><league><teams><team><team_id>1</team_id><name>T</name>
      <waiver_priority>6</waiver_priority><faab_balance>68</faab_balance><roster><players/></roster></team></teams>
      <settings><waiver_type>FR</waiver_type><uses_faab>1</uses_faab><waiver_time>2</waiver_time>
      <max_weekly_adds>5</max_weekly_adds></settings></league></fantasy_content>"""
    root = ET.fromstring(xml.encode())
    [team] = parse_rosters(root)
    assert (team['faab_balance'], team['waiver_priority']) == (68, 6)
    assert parse_waiver_rules(root) == {'tiebreak': 'priority', 'min_bid': 0, 'claims_per_week': 5, 'period_days': 2,
                                        'uses_faab': True}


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
