"""Send one pickup (an add, with or without a drop) to the league's site: Yahoo's add form, Fantrax's claim dialog.

    python submit_pickup.py "<add>" ["<drop>"] [--league <id>] [--apply]   # default: print the request, send nothing

Two steps, for the page (POST /api/submit-pickup) and the terminal alike: `prepare` checks the move, builds the request and
returns a token; `confirm` sends exactly that request, once. An add / drop can't be undone, so: a token works once, for
TOKEN_TTL seconds; the running app does not send a move it has tried again (SENT_HOLD; a terminal run knows only itself); `_post` never retries, follows a redirect or signs in again; and only the site's own record of the move
counts as done, anything else is 'unknown'. Who may call it: backend/app.py `_tailnet_submit`."""
import argparse
import json
import os
import re
import secrets
import threading
import time
from html.parser import HTMLParser

import live_roster
import pull_fantrax
import pull_yahoo
import waiver_bids
from fantasy_database import Player
from fantasy_team_helper import get_all_my_team_players, get_all_taken_players, get_team_by_abv, get_undroppable_players
from projections import norm_name

TOKEN_TTL = 120   # seconds to confirm
SENT_HOLD = 3 * 86400   # a tried move is refused this long: a claim waits up to two days, and until then both players still look free to move
YAHOO_FIELDS = {'crumb', 'stage', 'stat1', 'stat2', 'apid', 'dpid', 'faab', 'submit_add_player'}   # all its confirm form has had
SITES = {'yahoo': 'Yahoo', 'fantrax': 'Fantrax'}
YAHOO = 'https://basketball.fantasysports.yahoo.com'
REPLY = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.cache', 'last_submit.json')   # the site's last answer, to read an 'unknown'
_pending = {}   # league id -> {'token', 'until', 'move', 'request'}: one at a time, so an older token dies with a new one
_sent = {}      # (league id, add, drop) -> when it went out
_lock = threading.Lock()


class Refused(Exception):
    """Not sent, and why."""


def _not_sent(lg, add, drop):
    if time.time() - _sent.get((lg.id, add, drop), float('-inf')) < SENT_HOLD:
        raise Refused(f'already tried: check {SITES[lg.platform]}')


def _check(lg, add, drop):
    """(my team, add, drop as Players): he is free, the drop is mine and droppable, on the roster the site shows now."""
    if lg.platform not in SITES or not lg.platform_league_id:
        raise Refused('this league has no site to submit to')
    live_roster.refresh_my_team(lg)
    if live_roster.status(lg.id)['error']:
        raise Refused(f"can't read my {SITES[lg.platform]} roster now")
    team = get_team_by_abv(lg, lg.my_team)
    if team is None or not team.platform_team_id or team.eliminated_stage:
        raise Refused('no team of mine in play')
    players = [Player.get_or_none(Player.name == name) if name else None for name in (add, drop)]
    if players[0] is None or (drop and players[1] is None):
        raise Refused(f'no player named {drop if players[0] else add}')
    add, drop = players[0].name, players[1] and players[1].name   # MySQL finds 'trae young ' too, the checks below don't
    if add in get_all_taken_players(lg):
        raise Refused(f'{add} is on a team')
    if drop and drop not in get_all_my_team_players(lg):
        raise Refused(f'{drop} is not on my roster')
    if drop and drop in get_undroppable_players(lg):
        raise Refused(f"{drop} is marked can't drop")
    return team, *players


def _bid(lg, add):
    """The model's bid. None to quote (waiver_bids.prices) = no submit: the ceiling it knows can be my whole budget."""
    bid = (waiver_bids.prices(lg, [add]).get(add) or {}).get('bid')
    if bid is None:
        raise Refused(f'no bid price for {add}: bid on {SITES[lg.platform]}')
    return bid


class _Form(HTMLParser):
    """The action and fields of Yahoo's confirm form. One that is no plain input keeps its tag, so it is in nobody's YAHOO_FIELDS."""
    def __init__(self, page):
        super().__init__()
        self.inside, self.action, self.fields = False, None, {}
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'form':
            self.inside = a.get('id') == 'add-drop-players-form'
            self.action = a.get('action') if self.inside else self.action
        elif self.inside and tag in ('input', 'select', 'textarea', 'button') and a.get('name'):
            self.fields[a['name'] if tag == 'input' else f"{tag} {a['name']}"] = a.get('value') or ''

    def handle_endtag(self, tag):
        self.inside = self.inside and tag != 'form'


def _yahoo_request(lg, team, add, drop):
    """Yahoo's confirm page (a GET changes nothing) as the POST its button makes. A `faab` field = he takes a bid."""
    if not add.yahoo_id or (drop and not drop.yahoo_id):
        raise Refused('no Yahoo id for one of them')
    league, want = lg.platform_league_id, {'apid': str(add.yahoo_id), 'dpid': str(drop.yahoo_id) if drop else ''}
    for fresh in (False, True):   # sent to sign in: the login is re-read from Firefox once, as pull_yahoo.fetch does
        page = pull_yahoo._web_session(fresh).get(f'{YAHOO}/nba/{league}/addplayer', timeout=60, allow_redirects=False,
                                                  params={k: v for k, v in want.items() if v})
        if page.status_code == 200:
            break
    else:
        raise Refused(f'Yahoo answered {page.status_code}: sign in to Yahoo in Firefox, then try again')
    form = _Form(page.text)
    action = f'/nba/{league}/{team.platform_team_id}/addplayer'
    if (form.action != action or form.fields.get('stage') != '2' or not form.fields.get('crumb') or not form.fields.get('submit_add_player')
            or {k: form.fields.get(k, '') for k in want} != want or set(form.fields) - YAHOO_FIELDS):
        raise Refused("Yahoo's page is not the confirm form for this move")
    bid = _bid(lg, add.name) if 'faab' in form.fields else None
    if bid is not None:
        form.fields['faab'] = str(bid)
    return {'url': YAHOO + action, 'data': form.fields}, bid, 'claim' in form.fields['submit_add_player'].lower()


def _yahoo_result(lg, team, move, since):
    """'done' / 'claimed' once Yahoo's transaction list has this very move of mine, else None."""
    league, claim = lg.platform_league_id, move['claim']
    want = {('add', move['add_id'])} | ({('drop', move['drop_id'])} if move['drop'] else set())
    root = pull_yahoo.fetch(f"league/nba.l.{league}/transactions;team_key=nba.l.{league}.t.{team.platform_team_id};type={'waiver' if claim else 'add'}")
    text, number = pull_yahoo._text, pull_yahoo._int
    for tx in root.iter(f"{{{pull_yahoo.NS['y']}}}transaction"):
        got = {(text(p, 'y:transaction_data/y:type'), number(p, 'y:player_id')) for p in tx.findall('y:players/y:player', pull_yahoo.NS)}
        if got != want or (move['bid'] is not None and number(tx, 'y:faab_bid') != move['bid']):
            continue
        if claim and text(tx, 'y:status') == 'pending':
            return 'claimed'
        if not claim and text(tx, 'y:status') == 'successful' and (number(tx, 'y:timestamp') or 0) >= since - 60:   # 60: the clocks differ
            return 'done'
    return None


def _fantrax_request(lg, team, add, drop):
    """The claim as their dialog posts it. The slot and status he lands in come from getClaimDropConfirmInfo, the read
    their site makes before it shows the Submit button."""
    s, league, tid = pull_fantrax.session(), lg.platform_league_id, team.platform_team_id
    surname = re.sub(r' (Jr\.?|Sr\.?|II|III|IV)$', '', add.name).split()[-1]
    table = pull_fantrax.call(s, league, 'getPlayerStats', statusOrTeamFilter='ALL_AVAILABLE', maxResultsPerPage='500', pageNumber='1',
                              searchName=surname)
    status = [c.get('shortName') for c in table['tableHeader']['cells']].index('Sta')
    free = [(r['scorer']['scorerId'], r['cells'][status].get('content', '')) for r in table['statsTable']
            if norm_name(r['scorer']['name']) == norm_name(add.name)]
    if len(free) != 1:
        raise Refused(f'{add.name} is not among the available players on Fantrax')
    (add_id, wire), drop_id = free[0], None
    if drop:
        rows = [r['scorer'] for t in pull_fantrax.roster_info(league, tid)['tables'] for r in t['rows'] if r.get('scorer')]
        drop_id = next((r['scorerId'] for r in rows if norm_name(r['name']) == norm_name(drop.name)), None)
        if drop_id is None:
            raise Refused(f'{drop.name} is not on my Fantrax roster')
    claim = wire.startswith('W')
    bid = _bid(lg, add.name) if claim and lg.waivers['faab_budget'] else None
    move = {'type': 'CLAIM', 'scorerId': add_id, 'teamId': tid, **({} if bid is None else {'bid': bid})}
    out = [{'type': 'DROP', 'scorerId': drop_id, 'teamId': tid}] if drop else []
    info = pull_fantrax.call(s, league, 'getClaimDropConfirmInfo', transactionSets=[{'transactions': [move, *out]}])
    rows = info.get('confirmResponses') or []
    if info.get('txResponses') or len(rows) != 1 or [(rows[0].get(k) or {}).get('scorerId') for k in ('claimScorer', 'dropScorer')] != [add_id, drop_id]:
        raise Refused(f"Fantrax won't take it: {_said(info) or 'no confirm screen'}")
    slot = {'positionId': 'defaultPosId', 'claimToStatusId': 'defaultStatusId', 'claimRosterActionId': 'defaultClaimRosterActionId'}
    move.update({k: rows[0][v] for k, v in slot.items() if rows[0].get(v) is not None}, doConfirm=True)
    data = {'leagueId': league, 'transactionSets': [{'transactions': [move, *out]}]}
    return {'url': pull_fantrax.URL, 'params': {'leagueId': league}, 'json': {'msgs': [{'method': 'createClaimDrop', 'data': data}]}}, bid, claim


def _said(data):
    return ' '.join(str(m) for t in data.get('txResponses') or [] for m in [t.get('genericMessage'), *(t.get('detailMessages') or [])] if m)


def _fantrax_result(reply):
    """('done' / 'claimed' / None, what Fantrax said) from createClaimDrop's answer: one plain success, nothing beside it."""
    data = reply.json()['responses'][0].get('data') or {}
    codes = [(r.get('code'), r.get('extraCode')) for r in data.get('txResponses') or []]
    good = {('EXECUTED', None): 'done', ('ACCEPTED_WAITING_FOR_CLAIM_RESOLUTION', None): 'claimed'}
    return good.get(codes[0]) if len(codes) == 1 else None, _said(data)


def _post(platform, request):
    """The one write in this file."""
    s = pull_yahoo._web_session() if platform == 'yahoo' else pull_fantrax.session()
    return s.post(timeout=60, allow_redirects=False, **request)


def prepare(lg, add, drop=None):
    """What would be sent, and the token that sends it. Nothing is sent."""
    team, a, d = _check(lg, add, drop)
    add, drop = a.name, d and d.name
    _not_sent(lg, add, drop)
    try:
        request, bid, claim = (_yahoo_request if lg.platform == 'yahoo' else _fantrax_request)(lg, team, a, d)
    except (Exception, SystemExit) as e:   # the pull helpers raise SystemExit on a dead login
        raise e if isinstance(e, Refused) else Refused(f'{SITES[lg.platform]}: {e}')
    move = {'add': add, 'drop': drop, 'bid': bid, 'claim': claim, 'add_id': a.yahoo_id, 'drop_id': d and d.yahoo_id}
    token = secrets.token_urlsafe(24)
    with _lock:
        _pending[lg.id] = {'token': token, 'until': time.time() + TOKEN_TTL, 'move': move, 'request': request}
    return {'token': token, 'site': SITES[lg.platform], 'league': lg.name, 'add': add, 'drop': drop, 'bid': bid, 'claim': claim}


def confirm(lg, token, add, drop=None, bid=None):
    """Send what `prepare` returned this token for. {'status': 'done' | 'claimed' | 'unknown', 'detail'}; Refused = not sent."""
    with _lock:   # taken out before anything is sent: a second confirm finds nothing
        p = _pending.get(lg.id)
        if not p or not token or p['token'] != token:
            raise Refused('already sent, or not prepared')
        del _pending[lg.id]
    move = p['move']
    if time.time() > p['until']:
        raise Refused('took too long: start again')
    if (add, drop, bid) != (move['add'], move['drop'], move['bid']):
        raise Refused('not the move that was prepared')
    team, _, _ = _check(lg, add, drop)
    with _lock:
        _not_sent(lg, add, drop)
        _sent[(lg.id, add, drop)] = time.time()
    site, since, status, said = SITES[lg.platform], time.time(), None, ''
    try:
        reply = _post(lg.platform, p['request'])
        _keep(reply)
        if lg.platform == 'fantrax':
            status, said = _fantrax_result(reply)
        else:
            for wait in (1, 3, 5):   # its list may lag the form
                time.sleep(wait)
                status = _yahoo_result(lg, team, move, since)
                if status:
                    break
    except (Exception, SystemExit) as e:   # it may have gone through
        said = str(e)[:200]
    print(f'submit {site} {add} / {drop} bid {bid}: {status or "unknown"} {said}', flush=True)
    return {'status': status or 'unknown', 'detail': '' if status else f'Unknown, check {site}. {said}'.strip()}


def _keep(reply):
    try:
        os.makedirs(os.path.dirname(REPLY), exist_ok=True)
        with open(REPLY, 'w', encoding='utf-8') as f:
            json.dump({'at': time.strftime('%Y-%m-%d %H:%M:%S'), 'status': reply.status_code, 'location': reply.headers.get('Location'), 'body': reply.text}, f)
    except OSError as e:
        print(f'submit: reply not kept: {e}')


if __name__ == '__main__':
    from leagues import get_league
    parser = argparse.ArgumentParser(description='Submit one pickup to Yahoo / Fantrax. Prints the request unless --apply.')
    parser.add_argument('add')
    parser.add_argument('drop', nargs='?')
    parser.add_argument('--league', help='our league id (default: the active one)')
    parser.add_argument('--apply', action='store_true', help='really send it: this cannot be undone')
    args = parser.parse_args()
    league = get_league(args.league)
    try:
        plan = prepare(league, args.add, args.drop)
        request = json.loads(json.dumps(_pending[league.id]['request']))
        if 'crumb' in request.get('data', {}):
            request['data']['crumb'] = '<redacted>'
        print(json.dumps({**plan, 'token': '<redacted>'}), '\nPOST (with the saved login)', json.dumps(request, indent=2))
        print(confirm(league, plan['token'], plan['add'], plan['drop'], plan['bid']) if args.apply else 'dry run: nothing sent (--apply sends it)')
    except Refused as e:
        raise SystemExit(f'not sent: {e}')
