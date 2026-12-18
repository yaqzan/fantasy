"""Read Fantrax data with the owner's saved login (fantraxloggedin.cookie, gitignored).

- projections: Fantrax's season projections (per game) for every player it projects, stored as
  source 'fantrax' in `player_projections`. Any league of the season works; the stats come from
  the "Standard" group, so the league's own categories don't matter.
- techs: technical fouls per player per past season (Fantrax "Extra" stats), stored in
  `player_seasons.tech`: the history technical-foul projections are built from. Fantrax projects
  no technicals itself (they're all 0).

    python pull_fantrax.py projections --league <fantrax league id of this season>
    python pull_fantrax.py techs --league <any Fantrax NBA league id> [--seasons 2023-24 2024-25 2025-26]
- teams: keep our team names in step with Fantrax, matched by Fantrax's permanent team id (names
  change, ids don't). Teams without an id are linked by their current name. Dry run unless --apply.

    python pull_fantrax.py teams --league <fantrax league id> [--apply]
- injuries: Fantrax's injury list with its estimated return dates, snapshotted into `fantrax_injuries` (one row per
  injured player per day). The nightly pull runs it (pull_api_data.pull_all_data); dry run unless --apply.

    python pull_fantrax.py injuries [--league <fantrax league id>] [--apply]
- rosters: print Fantrax transactions not seen before, then make each team's roster exactly
  Fantrax's (teams by Fantrax team id; a kept or traded player keeps his draft price), and sync the
  waiver rules, each team's claim budget left and every winning bid (leagues.md "Waivers and FAAB"). No --league
  = every Fantrax league with a platform_league_id. The "Fantasy Fantrax Rosters" task runs it
  hourly with --apply (ops/windows/install-fantrax-task.ps1).

    python pull_fantrax.py rosters [--league <fantrax league id>] [--apply] [--log FILE]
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

import requests

from fantasy_database import DB, FantasyTeam, FantasyTeamPlayer, Player, PlayerSeason
from leagues import list_leagues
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
    jar = browser_cookie3.firefox(domain_name='fantrax.com')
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


def scorer_rows(s, league_id, season_or_projection, group):
    """Every row of Fantrax's player-stats table, raw: [(columns, row)] (row['scorer'] holds the name and the icons)."""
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
        rows.extend((columns, r) for r in table['statsTable'])
        pages = table['paginatedResultSet']['totalNumPages']
        page += 1
        time.sleep(1)
    return rows


def player_table(s, league_id, season_or_projection, group):
    """Every row of Fantrax's player-stats table: [(name, {column: text})]."""
    return [(r['scorer']['name'], dict(zip(columns, [c.get('content') for c in r['cells']])))
            for columns, r in scorer_rows(s, league_id, season_or_projection, group)]


# Fantrax's injury icon on a player row (typeId 1 = game-time decision, 30 = out), tooltip
# "Ankle - Out Indefinitely - Expected return Dec 26" (the return part is missing on some).
INJURY_ICONS = {'1', '30'}
_TIP = re.compile(r'^(?P<type>.+?) - (?P<status>.+?)(?: - Expected return (?P<month>[A-Z][a-z]{2}) (?P<day>\d{1,2}))?$')


def parse_injury(tooltip, today=None):
    """(injury type, status, return date or None) from a Fantrax injury tooltip; None if it isn't one. The date has no year:
    the next occurrence, allowing the estimate to be up to 60 days stale."""
    from datetime import date, datetime, timedelta
    today = today or date.today()
    m = _TIP.match((tooltip or '').strip())
    if not m:
        return None
    back = None
    if m.group('month'):
        try:
            back = datetime.strptime(f"{m.group('month')} {m.group('day')} {today.year}", '%b %d %Y').date()
        except ValueError:
            back = None
        if back and back < today - timedelta(days=60):
            back = back.replace(year=back.year + 1)
    return m.group('type'), m.group('status'), back


def pull_injuries(league_id=None, season=None, apply=True):
    """Snapshot today's Fantrax injury list (status + estimated return date) into `fantrax_injuries`, one row per injured
    player, replacing today's earlier snapshot (a player Fantrax cleared drops out). Any Fantrax league works. Returns rows
    written. The call is 3 pages of the player table: the nightly pull runs it every night, so no estimate is older than a day."""
    from datetime import date, datetime
    from fantasy_database import FantraxInjury
    league_id = league_id or next((lg.platform_league_id for lg in list_leagues()
                                   if lg.platform == 'fantrax' and lg.platform_league_id), None)
    if not league_id:
        raise SystemExit('no Fantrax league with a platform_league_id')
    season = season or season_label()
    index, today, now, rows, unmatched = name_index(), date.today(), datetime.now(), [], []
    for _, r in scorer_rows(session(), league_id, f'SEASON_{SEASON_CODES[season]}_YEAR_TO_DATE', '1'):
        sc = r['scorer']
        for icon in sc.get('icons', []):
            parsed = icon.get('typeId') in INJURY_ICONS and parse_injury(icon.get('tooltip'), today)
            if not parsed:
                continue
            pid = index.get(norm_name(sc['name']))
            if pid is None:
                unmatched.append(sc['name'])
            rows.append({'snapshot_date': today, 'scorer_id': sc['scorerId'], 'player_id': pid, 'name': sc['name'][:64],
                         'team': sc.get('teamShortName'), 'injury_type': parsed[0][:32], 'status': parsed[1][:32],
                         'return_date': parsed[2], 'tooltip': icon['tooltip'][:120], 'fetched_at': now})
            break
    print(f'{len(rows)} injured on Fantrax, {sum(1 for r in rows if r["return_date"])} with a return date'
          + (f'; unmatched: {", ".join(unmatched)}' if unmatched else ''))
    if apply and rows:     # an empty list is a bad read (it is never empty in season): keep what we have
        with DB.atomic():
            FantraxInjury.delete().where(FantraxInjury.snapshot_date == today).execute()
            for i in range(0, len(rows), 200):
                FantraxInjury.insert_many(rows[i:i + 200]).execute()
    return len(rows)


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
            team.platform_team_id, team.name = tid, name
            team.save()
            taken.add(name)
    print(f'{len(changes)} change(s)' + ('' if apply else ' (dry run; pass --apply)'))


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


def parse_rules(data):
    """Our `waivers` settings from getLeagueRules: weekly claims (FA and waiver claims share the count), the bid
    tiebreak, minimum bid, claim budget. Fantrax processes waivers on set days: no per-player waiver period."""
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
    waiver_bids.sync_rules(league, parse_rules(call(s, fantrax_league_id, 'getLeagueRules')), apply)
    teams = list(FantasyTeam.select().where(FantasyTeam.league == league.id))
    team_ids = [t.id for t in teams]
    index = name_index()
    players = {p.id: p for p in Player.select(Player.id, Player.name)}
    held = {f.player_id_id: f for f in FantasyTeamPlayer.select().where(FantasyTeamPlayer.fantasy_team_id.in_(team_ids))}
    unmatched, changes = set(), 0
    for team in teams:
        if not team.platform_team_id:
            print(f'  {team.abv}: no Fantrax team id, skipped (pull_fantrax.py teams links it)')
            continue
        if team.eliminated_stage:   # guillotine: Fantrax still lists cut teams (and lets them bid); they hold nobody here
            continue
        data = call(s, fantrax_league_id, 'getTeamRosterInfo', teamId=team.platform_team_id)
        if apply and claim_budget(data) != team.faab_balance:
            team.faab_balance = claim_budget(data)
            team.save()
        want = {}
        for table in data['tables']:
            for row in table['rows']:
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
    by_id = {t.platform_team_id: t for t in teams if t.platform_team_id}
    waiver_bids.store(league, [{'player': name, 'bid': bid, 'day': tx['day'], 'team': by_id.get(tx['team_id']),
                                'team_name': tx['team'] or ''} for tx in log if tx['day'] for name, bid in tx['bids']],
                      lambda n: players.get(index.get(norm_name(n))), apply)
    if apply:
        seen[fantrax_league_id] = [tx['id'] for tx in log]
        os.makedirs(os.path.dirname(TX_SEEN), exist_ok=True)
        with open(TX_SEEN, 'w') as f:
            json.dump(seen, f)
    print(f'  {changes} roster change(s)' + ('' if apply else ' (dry run; pass --apply)'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Fantrax projections and technical-foul history.')
    parser.add_argument('what', choices=['projections', 'techs', 'teams', 'draft', 'schedule', 'rosters', 'injuries'])
    parser.add_argument('--league', help="a Fantrax NBA league id (projections: this season's; rosters: default all)")
    parser.add_argument('--season', default=season_label())
    parser.add_argument('--apply', action='store_true', help='teams, draft, schedule, rosters: write the changes')
    parser.add_argument('--log', metavar='FILE', help='append all output to FILE (scheduled runs)')
    parser.add_argument('--watch', type=int, metavar='SECONDS', help='draft: repeat every N seconds until Ctrl+C')
    parser.add_argument('--seasons', nargs='+', default=['2023-24', '2024-25', '2025-26'])
    args = parser.parse_args()
    if args.log:
        import sys
        sys.stdout = sys.stderr = open(args.log, 'a', encoding='utf-8', buffering=1)
    if not args.league and args.what not in ('rosters', 'injuries'):
        parser.error('--league is required')
    if args.what == 'rosters':
        ids = [args.league] if args.league else [lg.platform_league_id for lg in list_leagues()
                                                 if lg.platform == 'fantrax' and lg.platform_league_id]
        all_ok = True
        for league_id in ids:
            try:
                sync_rosters(league_id, args.apply)
            except requests.RequestException as e:
                all_ok = False
                print(f"{time.strftime('%Y-%m-%d %H:%M')} {league_id}: Fantrax unreachable: {e}")
        if args.apply and all_ok and args.log:   # the watchdog alerts when this stamp goes stale
            open(args.log + '.ok', 'w').close()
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
    elif args.what == 'injuries':
        pull_injuries(args.league, args.season, args.apply)
    elif args.what == 'schedule':
        sync_schedule(args.league, args.apply)
    elif args.what == 'teams':
        sync_teams(args.league, args.apply)
    elif args.what == 'projections':
        pull_projections(args.league, args.season)
    else:
        pull_techs(args.league, args.seasons)
