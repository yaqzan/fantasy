"""Read Fantrax data with the owner's saved login (fantraxloggedin.cookie, gitignored).

- projections: Fantrax's season projections (per game) for every player it projects, stored as
  source 'fantrax' in `player_projections`. Any league of the season works; the stats come from
  the "Standard" group, so the league's own categories don't matter.
- techs: technical fouls per player per past season (Fantrax "Extra" stats), stored in
  `player_seasons.tech`: the history technical-foul projections are built from. Fantrax projects
  no technicals itself (they're all 0).

    python pull_fantrax.py projections --league <fantrax league id of this season>
    python pull_fantrax.py techs --league <any Fantrax NBA league id> [--seasons 2023-24 2024-25 2025-26]
- teams: link our teams to Fantrax's permanent team ids (a team without one, by its current name) and take its
  names. Once linked, `rosters` keeps the names itself. Dry run unless --apply.

    python pull_fantrax.py teams --league <fantrax league id> [--apply]
- rosters: print Fantrax transactions not seen before, then make each team's roster exactly
  Fantrax's (teams by Fantrax team id; a kept or traded player keeps his draft price), and sync team and manager names, the
  waiver rules, who is on waivers until when, each team's claim budget left, every winning bid (leagues.md "Waivers and
  FAAB") and each finished week's matchup result (`matchup_results`, leagues.md "Records"), and eliminate the teams a
  guillotine's commissioner has just cut (leagues.md "Guillotine leagues"). No --league
  = every Fantrax league with a platform_league_id. The "Fantasy Fantrax Rosters" task runs it
  hourly with --apply (ops/windows/install-fantrax-task.ps1).

    python pull_fantrax.py rosters [--league <fantrax league id>] [--apply] [--log FILE]
- trades: every executed trade (players, from/to team ids, date) into .cache/fantrax_trades.json, additive; the
  first run walks every page, later ones stop at a stored trade. No --league = every Fantrax league. Dry run unless --apply.

    python pull_fantrax.py trades [--league <fantrax league id>] [--apply]
Read-only on Fantrax. If Fantrax rejects the saved login, it is re-read from Firefox once
(browser_cookie3; log in to fantrax.com in Firefox if that fails too).
"""
import threading
import argparse
import re
import json
import os
import pickle
import time
from contextlib import nullcontext

import requests
from peewee import DatabaseError

import pulls
from fantasy_database import DB, FantasyTeam, FantasyTeamPlayer, Player, PlayerSeason
from fantasy_team_helper import eliminate_team
from leagues import list_leagues, sync_rules
from projections import name_index, norm_name, season_label, store

ROOT = os.path.dirname(os.path.abspath(__file__))
COOKIE = os.path.join(ROOT, 'fantraxloggedin.cookie')
URL = 'https://www.fantrax.com/fxpa/req'
# Fantrax's season codes ("SEASON_<code>_YEAR_TO_DATE"), from its player-stats season list.
SEASON_CODES = {'2018-19': '40x', '2019-20': '40z', '2020-21': '41b', '2021-22': '41d', '2022-23': '41f',
                '2023-24': '41h', '2024-25': '41j', '2025-26': '41l', '2026-27': '41n'}
STANDARD = {'GP': 'gp', 'MIN': 'min', 'FGM': 'fgm', 'FGA': 'fga', 'FTM': 'ftm', 'FTA': 'fta', '3PTM': 'fg3m',
            'REB': 'reb', 'AST': 'ast', 'ST': 'stl', 'BLK': 'blk', 'TO': 'tov', 'PTS': 'pts'}


def session():
    if not os.path.exists(COOKIE):
        raise SystemExit(f'no saved Fantrax login ({COOKIE}); see fantrax_client.py')
    s = requests.Session()
    s.headers['User-Agent'] = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:128.0) Gecko/20100101 Firefox/128.0'
    for c in pickle.load(open(COOKIE, 'rb')):
        s.cookies.set(c['name'], c['value'], domain=c.get('domain'), path=c.get('path', '/'))
    return s


_cookie_lock = threading.Lock()   # canon fetches days on several threads; a stale login must refresh once, not 4 times at once


def refresh_cookie():
    with _cookie_lock:
        return _refresh_cookie()


def _refresh_cookie():
    """Re-save the Fantrax login from Firefox's cookie store (the browser that is logged in)."""
    import browser_cookie3
    from pull_yahoo import firefox_cookie_file
    jar = browser_cookie3.firefox(cookie_file=firefox_cookie_file(), domain_name='fantrax.com')
    cookies = [{'name': c.name, 'value': c.value, 'domain': c.domain, 'path': c.path} for c in jar]
    if not cookies:
        raise SystemExit('Firefox has no fantrax.com cookies; log in to fantrax.com in Firefox')
    with open(COOKIE, 'wb') as f:
        pickle.dump(cookies, f)
    return session()


def call(s, league_id, method, **data):
    """One Fantrax request; its response data. A page error (usually an expired login) re-reads
    the login from Firefox once and retries; the session's cookies are replaced in place."""
    for attempt in (1, 2):
        reply = s.post(URL, params={'leagueId': league_id}, timeout=60,
                       json={'msgs': [{'method': method, 'data': {'leagueId': league_id, **data}}]})
        reply.raise_for_status()
        response = reply.json()['responses'][0]
        if not response.get('pageError'):
            return response['data']
        if attempt == 1:
            s.cookies = refresh_cookie().cookies
    raise SystemExit(f"Fantrax {method}: {response['pageError']} (if it's the login: log in to fantrax.com in Firefox)")


def player_table(s, league_id, season_or_projection, group):
    """Every row of Fantrax's player-stats table: [(name, {column: text})]."""
    rows, page, pages = [], 1, 1
    while page <= pages:
        data = {'leagueId': league_id, 'statusOrTeamFilter': 'ALL', 'pageNumber': str(page),
                'maxResultsPerPage': '500', 'scoringCategoryType': group, 'seasonOrProjection': season_or_projection}
        reply = s.post(URL, params={'leagueId': league_id}, json={'msgs': [{'method': 'getPlayerStats', 'data': data}]},
                       timeout=90)
        reply.raise_for_status()
        response = reply.json()['responses'][0]
        if response.get('pageError'):
            raise SystemExit(f"Fantrax: {response['pageError']} (log in again in the browser and re-save the cookie)")
        table = response['data']
        columns = [c.get('shortName') for c in table['tableHeader']['cells']]
        for r in table['statsTable']:
            rows.append((r['scorer']['name'], dict(zip(columns, [c.get('content') for c in r['cells']]))))
        pages = table['paginatedResultSet']['totalNumPages']
        page += 1
        time.sleep(1)
    return rows


def _num(text):
    try:
        return float(str(text).replace(',', ''))
    except ValueError:
        return None


def pull_projections(league_id, season):
    s, index = session(), name_index()
    rows, unmatched = [], []
    for name, cells in player_table(s, league_id, f'PROJECTION_0_{SEASON_CODES[season]}_SEASON', '1'):
        line = {ours: _num(cells.get(theirs)) for theirs, ours in STANDARD.items()}
        if not line['gp'] or not line['pts']:
            continue
        pid = index.get(norm_name(name))
        if pid is None:
            unmatched.append(name)
            continue
        rows.append({'player_id': pid, 'name': name, **line})
    store(season, 'fantrax', rows)
    print(f'fantrax: {len(rows)} players for {season}, {len(unmatched)} unmatched'
          + (f" ({', '.join(unmatched[:10])}{'...' if len(unmatched) > 10 else ''})" if unmatched else ''))


def pull_techs(league_id, seasons):
    s, index = session(), name_index()
    for season in seasons:
        stored = {p.player_id: p for p in PlayerSeason.select().where(PlayerSeason.season == season)}
        matched = 0
        with DB.atomic():
            for name, cells in player_table(s, league_id, f'SEASON_{SEASON_CODES[season]}_YEAR_TO_DATE', '2'):
                techs = _num(cells.get('TF'))
                pid = index.get(norm_name(name))
                if techs is None or pid not in stored:
                    continue
                PlayerSeason.update(tech=int(techs)).where((PlayerSeason.season == season)
                                                           & (PlayerSeason.player_id == pid)).execute()
                matched += 1
        total = sum(p.tech or 0 for p in PlayerSeason.select().where(PlayerSeason.season == season))
        print(f'{season}: technicals for {matched} players ({total} in all)')


def sync_teams(fantrax_league_id, apply):
    league = next((lg for lg in list_leagues() if lg.platform == 'fantrax' and lg.platform_league_id == fantrax_league_id), None)
    if league is None:
        raise SystemExit(f'no Fantrax league here has platform_league_id {fantrax_league_id}')
    reply = session().post(URL, params={'leagueId': fantrax_league_id}, timeout=60,
                           json={'msgs': [{'method': 'getStandings', 'data': {'leagueId': fantrax_league_id}}]})
    reply.raise_for_status()
    response = reply.json()['responses'][0]
    if response.get('pageError'):
        raise SystemExit(f"Fantrax: {response['pageError']} (log in again in the browser and re-save the cookie)")
    theirs = {tid: info['name'] for tid, info in response['data']['fantasyTeamInfo'].items()}
    teams = list(FantasyTeam.select().where(FantasyTeam.league == league.id))
    changed = rename_teams(teams, theirs, apply)
    print(f'{changed} change(s)' + ('' if apply else ' (dry run; pass --apply)'))


def rename_teams(teams, theirs, apply):
    """Give our teams Fantrax's names (theirs: {Fantrax team id: name}), linking a team without an id by its name. A name
    another team here still holds is skipped (unique per league): next run, once that one has changed; two teams that swap names stay. The number of changes."""
    by_id = {t.platform_team_id: t for t in teams if t.platform_team_id}
    by_name = {t.name: t for t in teams if not t.platform_team_id}
    changes = []
    for tid, name in theirs.items():
        team = by_id.get(tid) or by_name.get(name)
        if team is None:
            print(f'  no team here for Fantrax {tid} "{name}"; set its platform_team_id by hand')
            continue
        if team.platform_team_id != tid or team.name != name:
            changes.append((team, tid, name))
    for team in teams:
        if team.platform_team_id and team.platform_team_id not in theirs:
            print(f'  {team.name} ({team.abv}): id {team.platform_team_id} is not in the Fantrax league')
    taken = {t.name for t in teams}
    for team, tid, name in changes:
        clash = name in taken and name != team.name
        print(f'  {team.abv}: "{team.name}" -> "{name}"' + ('' if team.platform_team_id else f'  (link {tid})')
              + ('  SKIPPED, name taken by another team' if clash else ''))
        if apply and not clash:
            was, team.platform_team_id, team.name = (team.platform_team_id, team.name), tid, name
            try:
                team.save()
            except DatabaseError as e:   # equal but for case or accents to MySQL: a name must not stop the roster sync
                team.platform_team_id, team.name = was
                print(f'    not stored: {e}')
                continue
            taken.add(name)
    return len(changes)


def sync_draft(fantrax_league_id, apply):
    """Copy Fantrax's draft picks (team and auction price) onto the draft board. Fantrax is the
    result, so a pick it lists replaces what the board has for that player; players Fantrax hasn't
    sold are left alone (hand entries stay)."""
    league = next((lg for lg in list_leagues() if lg.platform == 'fantrax' and lg.platform_league_id == fantrax_league_id), None)
    if league is None:
        raise SystemExit(f'no Fantrax league here has platform_league_id {fantrax_league_id}')
    data = call(session(), fantrax_league_id, 'getDraftResults')   # an expired login is re-read from Firefox
    names = {s['scorerId']: s['name'] for s in data['scorers']}
    teams = {t.platform_team_id: t for t in FantasyTeam.select().where(FantasyTeam.league == league.id) if t.platform_team_id}
    team_ids = [t.id for t in FantasyTeam.select().where(FantasyTeam.league == league.id)]
    index = name_index()
    picks = [p for p in data['orderedPicks'] if p.get('scorerId') and p.get('winningTeamId')]
    sold = {p['scorerId'] for p in picks}
    changes = 0
    for p in picks:
        name = names.get(p['scorerId'], p['scorerId'])
        team = teams.get(p['winningTeamId'])
        player = Player.get_or_none(Player.id == index.get(norm_name(name)))
        price = int(p['winningBid']) if p.get('winningBid') is not None else None
        if team is None or player is None:
            print(f"  #{p['overallPickNumber']} {name} ${price}: SKIPPED, "
                  + ('no team here with Fantrax id ' + p['winningTeamId'] if team is None else 'no such player here'))
            continue
        held = FantasyTeamPlayer.get_or_none((FantasyTeamPlayer.player_id == player.id)
                                             & FantasyTeamPlayer.fantasy_team_id.in_(team_ids))
        if held and held.fantasy_team_id_id == team.id and held.price == price:
            continue
        changes += 1
        print(f"  #{p['overallPickNumber']} {player.name} -> {team.name} ${price}"
              + (f'  (board had {held.fantasy_team_name} ${held.price})' if held else ''))
        if apply:
            with DB.atomic():
                FantasyTeamPlayer.delete().where((FantasyTeamPlayer.player_id == player.id)
                                                 & FantasyTeamPlayer.fantasy_team_id.in_(team_ids)).execute()
                FantasyTeamPlayer.create(player_id=player, fantasy_team_id=team, player_name=player.name,
                                         fantasy_team_name=team.name, price=price)
    up = [names[s] for s in names if s not in sold]
    for name in up:     # on the block means unsold: a board entry is a pick Fantrax undid
        player = Player.get_or_none(Player.id == index.get(norm_name(name)))
        held = player and FantasyTeamPlayer.get_or_none((FantasyTeamPlayer.player_id == player.id)
                                                        & FantasyTeamPlayer.fantasy_team_id.in_(team_ids))
        if held:
            changes += 1
            print(f'  {player.name} is back on the block: off {held.fantasy_team_name} ${held.price}')
            if apply:
                FantasyTeamPlayer.delete().where((FantasyTeamPlayer.player_id == player.id)
                                                 & FantasyTeamPlayer.fantasy_team_id.in_(team_ids)).execute()
    print(f"{time.strftime('%H:%M:%S')} {len(picks)} picks, {changes} new/changed"
          + ('' if apply else ' (dry run; pass --apply)') + (f"; on the block: {', '.join(up)}" if up else ''))


def sync_schedule(fantrax_league_id, apply):
    """Our league schedule from Fantrax's scoring periods: each week's start and my opponent
    (teams matched by Fantrax team id). Playoff weeks, and weeks whose opponent was cut in an earlier
    guillotine stage, keep a blank opponent (seeding decides it / the field is the opponent), and
    playoff weeks already here are kept; playoffs.first_week is filled when it is unset."""
    from datetime import datetime
    from leagues import update_league
    league = next((lg for lg in list_leagues() if lg.platform == 'fantrax' and lg.platform_league_id == fantrax_league_id), None)
    if league is None:
        raise SystemExit(f'no Fantrax league here has platform_league_id {fantrax_league_id}')
    reply = session().post(URL, params={'leagueId': fantrax_league_id}, timeout=60,
                           json={'msgs': [{'method': 'getMatchups', 'data': {'leagueId': fantrax_league_id}}]})
    reply.raise_for_status()
    response = reply.json()['responses'][0]
    if response.get('pageError'):
        raise SystemExit(f"Fantrax: {response['pageError']} (log in again in the browser and re-save the cookie)")
    teams = list(FantasyTeam.select().where(FantasyTeam.league == league.id))
    abv = {t.platform_team_id: t.abv for t in teams if t.platform_team_id}
    mine = next((t.platform_team_id for t in teams if t.abv == league.my_team), None)
    if not mine:
        raise SystemExit(f'my team ({league.my_team!r}) has no Fantrax team id; run pull_fantrax.py teams first')
    # guillotine: a team cut after stage N was a real opponent only in weeks of stages 1..N; later weeks
    # the opponent is the whole field, so a cut team there is stored as no opponent
    stage_weeks = (league.settings.get('elimination') or {}).get('stage_weeks') or []
    cut_from = {t.abv: sum(stage_weeks[:t.eliminated_stage]) for t in teams if t.eliminated_stage and stage_weeks}
    schedule, first_playoff = [], None
    for period in response['data']['periods']:
        start = datetime.strptime(period['dateRange'].split(' - ')[0], '%a %b %d, %Y').date().isoformat()
        opponent = ''
        if period.get('isPlayoffs'):
            first_playoff = first_playoff or period['number']
        else:
            for m in period['matchups']:
                ids = (m['awayTeam'].get('id'), m['homeTeam'].get('id'))
                if mine in ids:
                    theirs = ids[1] if ids[0] == mine else ids[0]
                    opponent = abv.get(theirs)
                    if opponent is None:
                        raise SystemExit(f'week {period["number"]}: no team here with Fantrax id {theirs}')
                    if opponent in cut_from and period['number'] > cut_from[opponent]:
                        print(f'  week {period["number"]}: {opponent} is eliminated, stored as no opponent')
                        opponent = ''
        schedule.append([start, opponent])
    old = dict(league.schedule)
    # Fantrax's matchup list runs past the league's real playoff rounds (WSOP: 4 listed, 2 played),
    # so playoff weeks already set here are kept as they are.
    first_start = schedule[first_playoff - 1][0] if first_playoff else None
    if first_start and any(start >= first_start for start in old):
        schedule = [e for e in schedule if e[0] < first_start] + sorted([s, o] for s, o in old.items() if s >= first_start)
    for i, (start, opponent) in enumerate(schedule, 1):
        was = old.get(start)
        note = '' if was == opponent else ('  (new week)' if was is None else f'  (was {was or "blank"})')
        print(f'  week {i:2} {start}  {opponent or "-"}{note}')
    for start in sorted(set(old) - {s for s, _ in schedule}):
        print(f'  {start}: not a Fantrax week, dropped')
    settings = dict(league.settings, schedule=schedule)
    if first_playoff and not league.settings['playoffs']['first_week']:
        settings['playoffs'] = dict(league.settings['playoffs'], first_week=first_playoff)
        print(f'  playoffs start week {first_playoff}')
    if apply:
        update_league(league.id, settings=settings)
    print(f'{len(schedule)} weeks' + ('' if apply else ' (dry run; pass --apply)'))


TX_SEEN = os.path.join(ROOT, '.cache', 'fantrax_transactions_seen.json')


def transactions(s, fantrax_league_id):
    """Fantrax's transaction log, oldest first: [{id, date, day, team, team_id, text, bids: [(player, $)]}]. Claims/drops and trades are
    separate views. A set's first row carries the date (and a claim's team); its other rows only
    their player. Trade rows each name the player's from and to team."""
    from datetime import datetime
    sets = {}
    for view in (None, 'TRADE'):
        extra = {'view': view} if view else {}
        data = call(s, fantrax_league_id, 'getTransactionDetailsHistory', maxResultsPerPage='200', **extra)
        for row in data['table']['rows']:
            if row.get('executed') is False or row.get('deleted'):
                continue
            cells = {c.get('key'): c.get('content') for c in row.get('cells', [])}
            team_id = next((c.get('teamId') for c in row.get('cells', []) if c.get('key') == 'team'), None)
            tx = sets.setdefault(row['txSetId'], {'id': row['txSetId'], 'date': None, 'team': None, 'team_id': None,
                                                  'moves': [], 'bids': []})
            tx['date'] = tx['date'] or cells.get('date')
            tx['team'] = tx['team'] or cells.get('team')
            tx['team_id'] = tx['team_id'] or team_id   # the permanent id: the name is the team's name back then
            name = row['scorer']['name']
            if row.get('claimType') == 'WW' and row.get('transactionCode') == 'CLAIM' and _num(cells.get('bid') or '') is not None:
                tx['bids'].append((name, int(_num(cells['bid']))))   # a won waiver bid
            tx['moves'].append(f"{name} {cells['from']} -> {cells['to']}" if view
                               else {'CLAIM': '+', 'DROP': '-'}.get(row.get('transactionCode'), f"{row.get('transactionCode')} ") + name)
    for tx in sets.values():
        tx['text'] = (f"{tx['team']}: " if tx['team'] else 'trade: ') + ', '.join(tx['moves'])
    when = lambda tx: datetime.strptime(tx['date'], '%a %b %d, %Y, %I:%M%p') if tx['date'] else datetime.min
    for tx in sets.values():
        tx['day'] = when(tx).date() if tx['date'] else None
    return sorted(sets.values(), key=when)


TRADES = os.path.join(ROOT, '.cache', 'fantrax_trades.json')


def parse_trades(data):
    """Executed trades on one page of getTransactionDetailsHistory view=TRADE, in page order (newest first):
    [{id, date (ISO), period, moves: [{player, player_id, from, from_id, to, to_id}]}]. period is Fantrax's 'week' cell,
    the scoring period (a day in daily leagues). One row per player moved; a set's first row carries the date. A row without a player id or a team id raises: a trade is never stored half-read."""
    from datetime import datetime
    trades = {}
    for row in data['table'].get('rows') or []:
        if row.get('executed') is False or row.get('deleted'):
            continue
        cells = {c.get('key'): c for c in row.get('cells', [])}
        scorer = row.get('scorer') or {}
        if not scorer.get('scorerId') or not (cells.get('from') or {}).get('teamId') or not (cells.get('to') or {}).get('teamId'):
            raise ValueError(f"trade {row.get('txSetId')}: a row without a player or team id: {scorer.get('name')!r}")
        tx = trades.setdefault(row['txSetId'], {'id': row['txSetId'], 'date': None, 'period': None, 'moves': []})
        if tx['date'] is None and (cells.get('date') or {}).get('content'):
            tx['date'] = datetime.strptime(cells['date']['content'], '%a %b %d, %Y, %I:%M%p').isoformat()
        if tx['period'] is None and (cells.get('week') or {}).get('content'):
            tx['period'] = int(cells['week']['content'])
        tx['moves'].append({'player': scorer['name'], 'player_id': scorer['scorerId'],
                            'from': cells['from'].get('content'), 'from_id': cells['from']['teamId'],
                            'to': cells['to'].get('content'), 'to_id': cells['to']['teamId']})
    return list(trades.values())


def sync_trades(fantrax_league_id, apply):
    """Store the league's executed trades in .cache/fantrax_trades.json (additive: a stored trade is never changed or
    removed). The first run walks every page and stamps the league complete; later runs stop at the first page that holds
    a stored trade (pages are newest first)."""
    store = json.load(open(TRADES)) if os.path.exists(TRADES) else {}
    held = store.get(fantrax_league_id) or {'complete': False, 'trades': []}
    known = {t['id'] for t in held['trades']}
    s, new, page, pages = session(), [], 1, 1
    while page <= pages:
        data = call(s, fantrax_league_id, 'getTransactionDetailsHistory', view='TRADE', maxResultsPerPage='200',
                    pageNumber=str(page))
        got = parse_trades(data)
        fresh = [t for t in got if t['id'] not in known]
        new += fresh
        known |= {t['id'] for t in fresh}
        if held['complete'] and len(fresh) < len(got):
            break
        pages = data['paginatedResultSet']['totalNumPages']
        page += 1
    for t in new:
        print(f"  {t['date']}  " + '; '.join(f"{m['player']} {m['from']} -> {m['to']}" for m in t['moves']))
    print(f'{fantrax_league_id}: {len(held["trades"]) + len(new)} trades, {len(new)} new'
          + ('' if apply else ' (dry run; pass --apply)'))
    if apply:
        store[fantrax_league_id] = {'complete': True, 'trades': new + held['trades']}
        os.makedirs(os.path.dirname(TRADES), exist_ok=True)
        with open(TRADES, 'w') as f:
            json.dump(store, f, indent=1)


def _rule_items(data):
    """{label: value} of every line on Fantrax's rules page (getLeagueRules)."""
    items = {}
    def walk(node):
        if isinstance(node, dict):
            if 'label' in node and 'value' in node:
                items.setdefault(node['label'], str(node['value']))
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
    walk(data)
    return items


def parse_rules(data):
    """Our `waivers` settings from getLeagueRules: weekly claims (FA and waiver claims share the count), the bid
    tiebreak, minimum bid, claim budget."""
    items = _rule_items(data)
    dollars = lambda label: _num(items.get(label, '').replace('$', ''))   # noqa: E731
    out = {}
    m = re.match(r'\s*(\d+)', items.get('Max # of claims per week', ''))
    if m:
        out['claims_per_week'] = int(m.group(1))
    if 'Bid tie-breaker' in items:
        out['tiebreak'] = 'standings' if 'lowest ranked' in items['Bid tie-breaker'].lower() else 'priority'
    if dollars('Minimum bid') is not None:
        out['min_bid'] = int(dollars('Minimum bid'))
    if dollars('Player claim budget') is not None:
        out['faab_budget'] = int(dollars('Player claim budget'))
    return out


def parse_league_rules(data):
    """{league_rules path: value} from getLeagueRules: every rule Fantrax publishes and keeps honest. Not its playoff team
    count (matchups are entered by hand and the field is stale: leagues.md) nor stages, byes and the FAAB cap (league rules)."""
    from datetime import datetime
    items = _rule_items(data)
    out = {f'waivers.{k}': v for k, v in parse_rules(data).items()}
    def count(label):
        text = items.get(label, '').strip()
        return 0 if text == 'Not Used' else int(text) if text.isdigit() else None
    for path, label in (('num_teams', 'Maximum # of teams'), ('roster.size', 'Maximum Total Players'),
                        ('roster.active', 'Maximum Active Players'), ('roster.il_slots', 'Maximum Injury Reserve Players'),
                        ('waivers.period_days', '# of days players remain on waivers for')):
        if count(label) is not None:
            out[path] = count(label)
    matchup = items.get('Scoring System', '')
    if matchup.startswith('Head-to-Head'):
        out['scoring.matchup'] = 'most_categories' if 'Most Categories' in matchup else 'each_category'
    if items.get('Trade Deadline Date') == 'Not Used':
        out['trades.deadline'] = ''
    elif items.get('Trade Deadline Date'):
        found = re.search(r'([A-Z][a-z]{2}) (\d{1,2}), (\d{4})', items['Trade Deadline Date'])
        if found:
            out['trades.deadline'] = datetime.strptime(' '.join(found.groups()), '%b %d %Y').date().isoformat()
        else:
            print(f"  trade deadline not read: {items['Trade Deadline Date']!r}")
    return out


def claim_budget(roster_data):
    """A team's claim budget left ($) from its getTeamRosterInfo answer, None when Fantrax shows none."""
    for item in ((roster_data.get('miscData') or {}).get('salaryInfo') or {}).get('info') or []:
        if item.get('key') == 'claimBudget':
            return int(float(item.get('value') or 0))
    return None


_my_team_synced = {}   # league id -> time of the last one-team refresh
_roster_info = {}      # (league id, team id) -> (fetched at, getTeamRosterInfo answer)
ROSTER_INFO_TTL = 15   # seconds: the roster refresh and claims-left (fantrax_canon) share one call


def roster_info(league_id, team_id, ttl=ROSTER_INFO_TTL):
    """getTeamRosterInfo for one team: the roster and \"Claims Remaining (Week)\" in one answer, cached `ttl` s so opening a
    page makes one Fantrax call, not one per reader."""
    hit = _roster_info.get((league_id, team_id))
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    data = call(session(), league_id, 'getTeamRosterInfo', teamId=team_id)
    _roster_info[(league_id, team_id)] = (time.time(), data)
    return data


def sync_my_team(league, ttl=60):
    """Fantrax is the source of truth: make MY roster in the DB exactly Fantrax's now (one call; `sync_rosters` covers
    every team and the transaction log). Returns change lines ([] = equal), None when throttled or unreachable."""
    from fantasy_team_helper import get_team_by_abv, league_team_ids
    if league.platform != 'fantrax' or time.time() - _my_team_synced.get(league.id, 0) < ttl:
        return None
    team = get_team_by_abv(league, league.my_team)
    if team is None or not team.platform_team_id:
        return None
    try:
        data = roster_info(league.platform_league_id, team.platform_team_id)
    except (Exception, SystemExit) as e:
        print(f'fantrax my-team sync: {e}')
        from live_roster import SyncFailed
        raise SyncFailed(str(e)) from e
    index = name_index()
    players = {p.id: p for p in Player.select(Player.id, Player.name)}
    want = {}
    for table in data['tables']:
        for row in table['rows']:
            if row.get('scorer') and index.get(norm_name(row['scorer']['name'])) in players:
                want[index[norm_name(row['scorer']['name'])]] = players[index[norm_name(row['scorer']['name'])]]
    if not want:   # an empty answer never wipes a roster
        return None
    _my_team_synced[league.id] = time.time()
    team_ids = league_team_ids(league)
    held = {f.player_id_id: f for f in FantasyTeamPlayer.select().where(FantasyTeamPlayer.fantasy_team_id.in_(team_ids))}
    have = {pid for pid, f in held.items() if f.fantasy_team_id_id == team.id}
    adds, drops = [want[pid] for pid in want if pid not in have], [players[pid] for pid in have - set(want) if pid in players]
    if adds or drops:
        import fantrax_canon
        fantrax_canon.forget_claims(league, team.platform_team_id)
        with DB.atomic():
            FantasyTeamPlayer.delete().where((FantasyTeamPlayer.fantasy_team_id == team.id)
                                             & FantasyTeamPlayer.player_id.in_([p.id for p in drops] or [0])).execute()
            for p in adds:   # off any other team in this league first; a traded player keeps his price
                price = held[p.id].price if p.id in held else None
                FantasyTeamPlayer.delete().where((FantasyTeamPlayer.player_id == p.id)
                                                 & FantasyTeamPlayer.fantasy_team_id.in_(team_ids)).execute()
                FantasyTeamPlayer.create(player_id=p.id, fantasy_team_id=team, player_name=p.name,
                                         fantasy_team_name=team.name, price=price)
    return [f'+{p.name}' for p in adds] + [f'-{p.name}' for p in drops]


def parse_results(data, today):
    """[{week, team_id, opp_id, score, opp_score}] for every week that ended before `today`, from getStandings view=SCHEDULE:
    one table per week (in week order), rows paired 0-1, 2-3... The score is the 'Pts' cell (categories won, a tie half; the
    first W/L/T cells count categories and a category is headed W too, so cells are read by position)."""
    from datetime import datetime
    out = []
    for week, table in enumerate(data['tableList'], 1):
        end = datetime.strptime(table['subCaption'].strip('()').split(' - ')[1], '%a %b %d, %Y').date()
        if end >= today:
            continue
        col = [c.get('shortName') for c in table['header']['cells']].index('Pts')
        rows = table['rows']
        for a, b in zip(rows[0::2], rows[1::2]):
            (ia, sa), (ib, sb) = [(r['fixedCells'][0].get('teamId'), _num(r['cells'][col].get('content', '').split(' ')[0]))
                                  for r in (a, b)]
            if ia and ib and sa is not None and sb is not None:
                out += [{'week': week, 'team_id': ia, 'opp_id': ib, 'score': sa, 'opp_score': sb},
                        {'week': week, 'team_id': ib, 'opp_id': ia, 'score': sb, 'opp_score': sa}]
    return out


def sync_results(s, fantrax_league_id, league, teams, apply):
    """Every finished week's head-to-head result (matchup_results). Guillotine: a team cut after stage N has no result
    after that stage's last week (Fantrax pairs cut teams with each other in filler weeks: 4.5-4.5 Pts ties, every category
    0, shown as T). Filler rows stored before the team was marked eliminated are deleted (--apply)."""
    from datetime import date
    from fantasy_database import MatchupResult
    by_id = {t.platform_team_id: t for t in teams if t.platform_team_id}
    stage_weeks = (league.settings.get('elimination') or {}).get('stage_weeks') or []
    cut_after = {t.id: sum(stage_weeks[:t.eliminated_stage]) for t in teams if t.eliminated_stage and stage_weeks}
    rows = []
    for r in parse_results(call(s, fantrax_league_id, 'getStandings', view='SCHEDULE'), date.today()):
        team, opp = by_id.get(r['team_id']), by_id.get(r['opp_id'])
        if team is None:
            print(f"  week {r['week']}: no team here with Fantrax id {r['team_id']}, result skipped")
            continue
        if r['week'] > cut_after.get(team.id, r['week']):
            continue
        rows.append({'week': r['week'], 'team': team, 'opponent': opp, 'score': r['score'], 'opp_score': r['opp_score'],
                     'w': int(r['score'] > r['opp_score']), 'l': int(r['score'] < r['opp_score']),
                     't': int(r['score'] == r['opp_score'])})
    MatchupResult.store(league, rows, apply)
    stale = [r for r in MatchupResult.select().where(MatchupResult.league == league.id)
             if r.week > cut_after.get(r.team_id, r.week)]
    if stale:
        print(f'  results: {len(stale)} post-cut filler team-weeks to delete')
        if apply:
            MatchupResult.delete().where(MatchupResult.id.in_([r.id for r in stale])).execute()


def eliminate_cut_teams(league, teams, empty, today, apply):
    """Guillotine: mark the teams the commissioner has just cut, so their players show as bid targets without anyone
    doing it by hand (owner, 2026-12-27). Cut = Fantrax shows the roster with nobody on it (`empty`, team ids) AND, on
    the record of the last stage to end (wins + ties/2, then category points), the team is no worse off than the
    `per_stage`'th worst is: an empty answer alone never cuts a team, and a tie goes to whom the commissioner emptied.
    A team whose elimination was undone is left alone. While the stage still owes a cut, an emptied team that fails the
    record test is pushed to the owner (--apply)."""
    from fantasy_database import MatchupResult
    stages, weeks = league.stage_weeks, league.weeks()
    per_stage = league.settings['elimination']['per_stage']
    if not per_stage or len(weeks) < sum(stages):
        return
    ended = [k for k in range(1, len(stages)) if weeks[sum(stages[:k]) - 1]['end'] < today.isoformat()]
    if not ended:
        return
    stage = ended[-1]
    record = {t.id: [0, 0, 0] for t in teams if (t.eliminated_stage or stage) >= stage}   # [wins, points, weeks]
    for r in MatchupResult.select().where((MatchupResult.league == league.id) & MatchupResult.week.between(
            sum(stages[:stage - 1]) + 1, sum(stages[:stage]))):
        if r.team_id in record:
            row = record[r.team_id]
            row[0] += r.w + r.t / 2
            row[1] += r.score or 0
            row[2] += 1
    if any(row[2] < stages[stage - 1] for row in record.values()):
        return      # the stage's last results aren't in yet
    standing = {tid: (wins, points) for tid, (wins, points, _) in record.items()}
    line = sorted(standing.values())[per_stage - 1]
    cut = sorted((t for t in teams if t.id in empty and not t.eliminated_stage and t.restored_stage != stage
                  and standing[t.id] <= line), key=lambda t: standing[t.id])
    owed = per_stage - sum(t.eliminated_stage == stage for t in teams)
    cut = cut[:max(owed, 0)]
    for team in cut:
        print(f'  {team.abv} ({team.name}): cut after stage {stage} (nobody left on Fantrax), eliminated')
        if apply:
            eliminate_team(team, stage)
    if not apply:
        return
    strays = [t for t in teams if owed > len(cut) and t.id in empty and t not in cut and not t.eliminated_stage
              and t.restored_stage != stage]
    try:    # called with nothing wrong too: that is how Pharos learns it cleared. A push never breaks the sync.
        import pharos
        pharos.incident(f'cut-{league.id}', {t.name: f'empty on Fantrax, not bottom {per_stage} here' for t in strays},
                        source='fantasy', noun='cut check')
    except Exception as e:
        print(f'  cut check: pharos: {e}')


def waiver_date(tooltip, today):
    """The day a player clears, from his status tooltip "Waiver Wire - Off Mon Dec 28, 3:00 PM EST" (no year: the
    coming one). Raises on anything else: a waiver player must never be stored as a free agent."""
    from datetime import datetime
    found = re.search(r'Off \w{3} (\w{3} \d{1,2}),', tooltip or '')
    if not found:
        raise ValueError(f'Fantrax waiver status not read: {tooltip!r}')
    day = datetime.strptime(f'{found.group(1)} {today.year}', '%b %d %Y').date()
    return day.replace(year=today.year + 1) if (today - day).days > 180 else day


def waiver_players(s, league_id, today):
    """{name: the day he clears} for every player on Fantrax's waiver wire: the `Sta` column of the available players
    ("FA", or "W <small>(Mon)</small>" with the date in its tooltip). None when Fantrax lists nobody at all."""
    out, listed, page, pages = {}, 0, 1, 1
    while page <= pages:
        data = call(s, league_id, 'getPlayerStats', statusOrTeamFilter='ALL_AVAILABLE', maxResultsPerPage='500',
                    pageNumber=str(page))
        status = [c.get('shortName') for c in data['tableHeader']['cells']].index('Sta')
        for row in data['statsTable']:
            cell = row['cells'][status]
            if cell.get('content', '').startswith('W'):
                out[row['scorer']['name']] = waiver_date(cell.get('toolTip'), today)
        listed += len(data['statsTable'])
        pages = data['paginatedResultSet']['totalNumPages']
        page += 1
    return out if listed else None


def sync_waivers(s, fantrax_league_id, league, index, players, apply):
    """Make `league_player_flags.waiver_until` Fantrax's waiver wire: set for a player on it, cleared once he is a free
    agent or on a team (as pull_yahoo.py sync does)."""
    from datetime import date
    from fantasy_database import LeaguePlayerFlag
    from fantasy_team_helper import set_league_flags
    wire = waiver_players(s, fantrax_league_id, date.today())
    if wire is None:
        print('  waivers: Fantrax listed no available players, dates kept')
        return
    want = {index[norm_name(n)]: day for n, day in wire.items() if index.get(norm_name(n)) in players}
    have = {f.player_id: f.waiver_until for f in LeaguePlayerFlag.select()
            .where((LeaguePlayerFlag.league == league.id) & LeaguePlayerFlag.waiver_until.is_null(False))}
    changed = sorted((pid for pid in set(want) | set(have) if want.get(pid) != have.get(pid) and pid in players),
                     key=lambda pid: players[pid].name)
    if apply:
        for pid in changed:
            set_league_flags(league, pid, waiver_until=want.get(pid))
    print(f'  waivers: {len(want)} players, {len(changed)} date(s) to update'
          + ''.join(f"\n    {players[p].name}: {f'on waivers until {want[p]:%a %m-%d}' if p in want else 'off waivers'}"
                    for p in changed))


def sync_rosters(fantrax_league_id, apply):
    """Print transactions not seen before, then make every team's roster exactly Fantrax's."""
    league = next((lg for lg in list_leagues() if lg.platform == 'fantrax' and lg.platform_league_id == fantrax_league_id), None)
    if league is None:
        raise SystemExit(f'no Fantrax league here has platform_league_id {fantrax_league_id}')
    s = session()
    seen = json.load(open(TX_SEEN)) if os.path.exists(TX_SEEN) else {}
    log = transactions(s, fantrax_league_id)
    new = [tx for tx in log if tx['id'] not in set(seen.get(fantrax_league_id, []))]
    print(f"{time.strftime('%Y-%m-%d %H:%M')} {league.name}: {len(log)} transactions, {len(new)} new")
    for tx in new:
        print(f"  {tx['date']}  {tx['text']}")

    import waiver_bids
    league = sync_rules(league.id, parse_league_rules(call(s, fantrax_league_id, 'getLeagueRules')), apply)
    teams = list(FantasyTeam.select().where(FantasyTeam.league == league.id))
    team_ids = [t.id for t in teams]
    index = name_index()
    players = {p.id: p for p in Player.select(Player.id, Player.name)}
    held = {f.player_id_id: f for f in FantasyTeamPlayer.select().where(FantasyTeamPlayer.fantasy_team_id.in_(team_ids))}
    unmatched, changes, empty, names = set(), 0, set(), {}
    for team in teams:
        if not team.platform_team_id:
            print(f'  {team.abv}: no Fantrax team id, skipped (pull_fantrax.py teams links it)')
            continue
        if team.eliminated_stage and team.owner_name:
            continue
        data = call(s, fantrax_league_id, 'getTeamRosterInfo', teamId=team.platform_team_id)
        names = {t['id']: t['name'] for t in data.get('fantasyTeams') or []}   # every team's, in each answer
        owner = (((data.get('teamHeadingInfo') or {}).get('owners') or {}).get('value') or '')[:64]
        if owner and owner != team.owner_name:
            print(f'  {team.abv}: manager "{team.owner_name or ""}" -> "{owner}"')
            if apply:
                team.owner_name = owner
                team.save()
        if team.eliminated_stage:   # guillotine: Fantrax still lists cut teams (and lets them bid); they hold nobody here
            continue
        if apply and claim_budget(data) != team.faab_balance:
            team.faab_balance = claim_budget(data)
            team.save()
        want = {}
        slots = [row for table in data['tables'] for row in table['rows']]
        if slots and not any(row.get('scorer') for row in slots):
            empty.add(team.id)      # every slot open: what a cut team looks like
        for row in slots:
            if row.get('scorer'):       # empty slots have none
                pid = index.get(norm_name(row['scorer']['name']))
                if pid in players:
                    want[pid] = players[pid]
                else:
                    unmatched.add(row['scorer']['name'])
        if not want:        # an empty answer never wipes a roster
            print(f'  {team.abv}: Fantrax returned no players, skipped')
            continue
        have = {pid for pid, f in held.items() if f.fantasy_team_id_id == team.id}
        adds = [want[pid] for pid in want if pid not in have]
        drops = [players[pid] for pid in have - set(want) if pid in players]
        if not adds and not drops:
            continue
        changes += len(adds) + len(drops)
        print(f'  {team.abv} ({team.name}): '
              + ', '.join([f'+{p.name}' + (f' (from {held[p.id].fantasy_team_name})' if p.id in held else '') for p in adds]
                          + [f'-{p.name}' for p in drops]))
        if apply:
            with DB.atomic():
                FantasyTeamPlayer.delete().where((FantasyTeamPlayer.fantasy_team_id == team.id)
                                                 & FantasyTeamPlayer.player_id.in_([p.id for p in drops] or [0])).execute()
                for p in adds:      # off any other team in this league first; a traded player keeps his price
                    price = held[p.id].price if p.id in held else None
                    FantasyTeamPlayer.delete().where((FantasyTeamPlayer.player_id == p.id)
                                                     & FantasyTeamPlayer.fantasy_team_id.in_(team_ids)).execute()
                    FantasyTeamPlayer.create(player_id=p.id, fantasy_team_id=team, player_name=p.name,
                                             fantasy_team_name=team.name, price=price)
    if unmatched:
        print(f"  no NBA player here for: {', '.join(sorted(unmatched))}")
    if names:
        rename_teams(teams, names, apply)
    by_id = {t.platform_team_id: t for t in teams if t.platform_team_id}
    waiver_bids.store(league, [{'player': name, 'bid': bid, 'day': tx['day'], 'team': by_id.get(tx['team_id']),
                                'team_name': tx['team'] or ''} for tx in log if tx['day'] for name, bid in tx['bids']],
                      lambda n: players.get(index.get(norm_name(n))), apply)
    sync_results(s, fantrax_league_id, league, teams, apply)
    if league.is_guillotine:
        from datetime import date
        eliminate_cut_teams(league, teams, empty, date.today(), apply)
    sync_waivers(s, fantrax_league_id, league, index, players, apply)
    if apply:
        seen[fantrax_league_id] = [tx['id'] for tx in log]
        os.makedirs(os.path.dirname(TX_SEEN), exist_ok=True)
        with open(TX_SEEN, 'w') as f:
            json.dump(seen, f)
    print(f'  {changes} roster change(s)' + ('' if apply else ' (dry run; pass --apply)'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Fantrax projections and technical-foul history.')
    parser.add_argument('what', choices=['projections', 'techs', 'teams', 'draft', 'schedule', 'rosters', 'trades'])
    parser.add_argument('--league', help="a Fantrax NBA league id (projections: this season's; rosters: default all)")
    parser.add_argument('--season', default=season_label())
    parser.add_argument('--apply', action='store_true', help='teams, draft, schedule, rosters, trades: write the changes')
    parser.add_argument('--log', metavar='FILE', help='append all output to FILE (scheduled runs)')
    parser.add_argument('--watch', type=int, metavar='SECONDS', help='draft: repeat every N seconds until Ctrl+C')
    parser.add_argument('--seasons', nargs='+', default=['2023-24', '2024-25', '2025-26'])
    args = parser.parse_args()
    if args.log:
        import sys
        sys.stdout = sys.stderr = open(args.log, 'a', encoding='utf-8', buffering=1)
    if not args.league and args.what not in ('rosters', 'trades'):
        parser.error('--league is required')
    if args.what == 'rosters':
        ids = [args.league] if args.league else [lg.platform_league_id for lg in list_leagues()
                                                 if lg.platform == 'fantrax' and lg.platform_league_id]
        all_ok = True
        with pulls.pull('fantrax') if args.apply else nullcontext():
            for league_id in ids:
                try:
                    sync_rosters(league_id, args.apply)
                except requests.RequestException as e:
                    all_ok = False
                    print(f"{time.strftime('%Y-%m-%d %H:%M')} {league_id}: Fantrax unreachable: {e}")
                except ValueError as e:   # an answer we can't read stops this league, not the next one
                    all_ok = False
                    print(f"{time.strftime('%Y-%m-%d %H:%M')} {league_id}: {e}")
        if args.apply and all_ok and args.log:   # the watchdog alerts when this stamp goes stale
            open(args.log + '.ok', 'w').close()
    elif args.what == 'trades':
        for league_id in [args.league] if args.league else [lg.platform_league_id for lg in list_leagues()
                                                             if lg.platform == 'fantrax' and lg.platform_league_id]:
            sync_trades(league_id, args.apply)
    elif args.what == 'draft':
        while True:
            try:
                sync_draft(args.league, args.apply)
            except requests.RequestException as e:      # one bad poll shouldn't end a draft-long watch
                print(f"{time.strftime('%H:%M:%S')} Fantrax unreachable: {e}")
            except SystemExit as e:                     # nor a rejected login: Firefox may be logged in again by the next poll
                if not args.watch:
                    raise
                print(f"{time.strftime('%H:%M:%S')} {e}")
            if not args.watch:
                break
            time.sleep(args.watch)
    elif args.what == 'schedule':
        sync_schedule(args.league, args.apply)
    elif args.what == 'teams':
        sync_teams(args.league, args.apply)
    elif args.what == 'projections':
        pull_projections(args.league, args.season)
    else:
        pull_techs(args.league, args.seasons)
