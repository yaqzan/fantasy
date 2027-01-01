"""Offer board (owner 2026-12-08): the best trades that gain me a roster spot (x for x-1) without offering a scrub, ranked by
what they do to my title chances, with each offer's status (declined by the owner, accepted = seen on the rosters).

    python trade_board.py <league id>      (the API runs it in the background; ~10 min)

Pure math, no LLM: the trade finder's ILP plus season_odds' simulation. Rebuilt after each nightly stats refresh (nightly()),
when the page finds it stale (at most every AUTO_EVERY), or on Rebuild; the page reads the cached JSON.

1. Scrubs: my players keepers.keep_rule does not keep (no flag, under 1.25 x the best free agent off waivers by projection
   AND recent form, not new to his team). A partner can pick that up for free, so scrubs are never in an offer; the board
   shows the line. A category league: under the best free agent's VALUE (scrubs()).
2. Candidates: trade_finder.find_trades with every non-scrub as the anchor, 2 for 1 and 3 for 2, scrubs kept, the room's value
   of the deal a MIN_MARKET share win for the partner (trade_finder.market_values: FPG above a line, fitted on league trades).
   Drops due (IL players coming back to a full roster): trade_finder.find_offloads adds offers that give away players I'd drop
   anyway.
3. Ranking: season_odds on every candidate (a pending offer ties up the best ones; the rest must be rated too): my title and playoff chances and the
   partner's title chance before and after (a trade that feeds a contender shows), each side priced by roster_worth as the week
   plan prices moves: who sits, and the week's pickups in the spots left open (mine: my claims; his: the rate he really picks up at). Pending offers the search no longer
   finds are scored by trade_finder.evaluate_trade, so they keep their numbers. A category league has no season odds: rows
   rank by expected weekly wins (trade_finder_cats; payload `units` 'wins', points leagues 'fpts').
Result: .cache/trade_board_<league>.json. Statuses (STATUSES) live in the trade_offers table (set_status). While an offer is
`offered`, the page hides every other offer that shares one of my players or its partner, so what is left can be sent at once.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime
from urllib.parse import urlencode

ROOT = os.path.dirname(os.path.abspath(__file__))
MIN_MARKET = 0.10        # the partner must gain this share of what he gives, in the room's value (an even deal was rejected)
BAR_STEP = 0.05          # a manager who said no to a share needs this much more (partner_bars; judgement)
BAR_MAX = 0.30           # a learned bar never goes above this
FINDER_TOP = 12          # rows per anchor search
SEARCH_RATE = 12         # a player search rates its best this many (by FPTS/wk) with season odds; the rest show FPTS/wk
AUTO_EVERY = 6 * 3600    # the page refreshes a stale board by itself at most this often
STALE_LOCK = 20 * 60     # a run that left its lock this long ago is dead
# open; offered (sent, waiting: its players and partner are off the table for other offers, the page hides those);
# declined (ticked by the owner: its players are free again); accepted (seen on the rosters, or set by hand)
STATUSES = ('open', 'offered', 'declined', 'accepted')


def cache_path(league_id, ext='json'):
    return os.path.join(ROOT, '.cache', f'trade_board_{league_id}.{ext}')


def keepers_x():
    import keepers
    return keepers.LINE_X


def offer_key(partner, give, get):
    raw = f"{partner}|{','.join(sorted(give))}>{','.join(sorted(get))}"
    return hashlib.sha1(raw.encode('utf-8')).hexdigest()[:20]


def roster_fingerprint(lg):
    """Changes whenever any roster in the league changes (a trade, an add): the board was built on other rosters."""
    from fantasy_database import FantasyTeam, FantasyTeamPlayer
    rows = sorted((t.abv or '', p.player_name or '') for t in FantasyTeam.select().where(FantasyTeam.league == lg.id)
                  for p in FantasyTeamPlayer.select().where(FantasyTeamPlayer.fantasy_team_id == t.id))
    return hashlib.sha1(json.dumps(rows).encode('utf-8')).hexdigest()[:16]


# ---------------------------------------------------------------- build (the subprocess)

def forced_drops(active, size, give, get, value, flagged=()):
    """Who I must drop for the offer to fit: a player given from an IL slot frees no active spot. The least valuable first
    (`value`, the pricer's per player), never a can't-cut."""
    over = len([p for p in active if p not in give]) + len(get) - size
    return sorted((p for p in active if p not in give and p not in flagged), key=lambda p: (value.get(p, 0.0), p))[:max(over, 0)]

def yahoo_links(lg):
    """(partner, give, get, drop) -> Yahoo's review screen for that offer, players in, "Send Trade Proposal" unpressed (a plain
    GET of stage 3, or 4 with the players I drop, sends nothing: sending is Yahoo's own POST with its crumb; checked
    2027-01-01). Without the drop Yahoo stops on a "Players to Drop" page whose Continue just reloads it. None for another
    platform or a missing id."""
    from fantasy_database import FantasyTeam, Player
    if lg.platform != 'yahoo' or not lg.platform_league_id:
        return lambda partner, give, get, drop=(): None
    teams = {t.abv: t.platform_team_id for t in FantasyTeam.select().where(FantasyTeam.league == lg.id)}
    ids = {p.name: p.yahoo_id for p in Player.select(Player.name, Player.yahoo_id).where(Player.yahoo_id.is_null(False))}

    def link(partner, give, get, drop=()):
        mine, theirs = teams.get(lg.my_team), teams.get(partner)
        if not (mine and theirs and all(p in ids for p in [*give, *get, *drop])):
            return None
        query = [('stage', 4 if drop else 3), ('mid2', theirs)] + [('tpids[]', ids[p]) for p in give] + \
            [('tpids2[]', ids[p]) for p in get] + [('dpids[]', ids[p]) for p in drop]
        return f'https://basketball.fantasysports.yahoo.com/nba/{lg.platform_league_id}/{mine}/proposetrade?{urlencode(query)}'
    return link

def _season_odds(lg, log):
    """SeasonOdds, once more if Yahoo drops the line: without it the board has no title odds and no offload offers (2027-01-01)."""
    import requests
    from season_odds import SeasonOdds
    try:
        return SeasonOdds(lg, log=log)
    except requests.ConnectionError as e:
        log(f'season odds, trying again: {e}')
        time.sleep(30)
        return SeasonOdds(lg, log=log)

def scrubs(ctx, lg):
    """(line, reference player, his FPTS/g, my scrubs, my active players) from keepers.keep_rule: a scrub is a player it
    doesn't keep (not flagged, under the line by projection and recent form, not new to his team). A category league
    (keep_rule is points-only): a scrub is an unflagged player whose VALUE (the higher of projected and last-10) is under
    the best free agent's projected VALUE, that free agent healthy and not on waivers; the reference figure is that VALUE."""
    import keepers
    rule = keepers.keep_rule(lg)
    if lg.is_points:
        best, best_fpg = rule['reference'] or (None, 0.0)
        mine = [p for p in ctx.rosters[lg.my_team]['active'] if p in ctx.insts[0].players]
        return rule['line'] or 0.0, best, best_fpg, [p for p in mine if p not in rule['keep']], mine
    from fantasy_team_helper import get_injured_players, get_waiver_dates
    from player_stats import league_player_stats
    stats = league_player_stats(lg)
    owned = {p for tm in ctx.rosters.values() for p in tm['active'] + tm['il']}
    waivers, hurt = get_waiver_dates(lg), set(get_injured_players())
    pool = sorted(((float(s.get('VALUE_projected') or 0.0), p) for p, s in stats.items()
                   if p not in owned and p not in waivers and p not in hurt and (s.get('GP') or 0) > 0), reverse=True)
    line, best = pool[0] if pool else (0.0, None)

    def value(s):
        recent = float(s.get('VALUE_10') or 0.0) if (s.get('GP_10') or 0) >= keepers.RECENT_MIN_GP else float('-inf')
        return max(float(s.get('VALUE_projected') or 0.0), recent)
    mine = [p for p in ctx.rosters[lg.my_team]['active'] if p in stats]
    return line, best, line, [p for p in mine if p not in rule['keep'] and value(stats[p]) < line], mine


def build(league_id, log=print, want=None):
    """The nightly board, or with `want` a player search: every offer that brings me that player, rated the same way, written
    to the search file (the page's player search)."""
    import lineup_optimizer as lo
    import trade_finder as tf
    from leagues import get_league
    from player_stats import default_stat_type
    from season_odds import Unsupported
    t0 = time.time()
    lg = get_league(league_id)
    fingerprint = roster_fingerprint(lg)
    suffix = lo.timeframe_suffix(default_stat_type(lg))
    if lg.is_points:
        ctx = tf.context(lg, suffix)
    else:
        import trade_finder_cats
        ctx = trade_finder_cats.context(lg, suffix)
    if ctx is None:   # the season's end, not a failure
        log('done: no full week left')
        return None
    if lg.my_team not in ctx.rosters:
        raise SystemExit('no team set as mine')
    line, best, best_fpg, scrub, mine = scrubs(ctx, lg)
    if lg.is_points:
        out_now = {p for p in mine if ctx.player(p) and ctx.player(p).out}
    else:
        from fantasy_team_helper import get_injured_players
        out_now = set(get_injured_players())
    anchors = [p for p in mine if p not in scrub and p not in out_now]
    log(f'scrub line {line:.1f} ({best} {best_fpg:.1f}); scrubs {scrub}; anchors {anchors}')
    bars = partner_bars(lg.id)
    if bars:
        log(f'manager bars: {bars}')
    found = {}
    for x in (2, 3):
        for p in ([None] if want else anchors):   # a player search: one pass over my whole roster per size
            r = tf.find_trades(lg, [p] if p else [], keep=scrub, x=x, min_market=MIN_MARKET, bars=bars,
                               top=FINDER_TOP * 3 if want else FINDER_TOP, want=want)
            for t in r.get('trades', []):
                found[offer_key(t['partner'], t['give'], t['get'])] = t
            log(f'  {x} for {x - 1}, {p}: {len(r.get("trades", []))}')
    back = tf.returning(ctx, lg.my_team) if lg.is_points else []
    drops = max(len(ctx.rosters[lg.my_team]['active']) + len(back) - ctx.N, 0) if lg.is_points else 0
    spare, offloads = [], set()
    if drops:
        spare = scrub + back
        # one pass for my scrubs alone, then one per returner (he is in every offer of it): none is exempt
        for gives, kept, top in [(set(scrub), set(back), tf.OFFLOAD_KEEP)] + [({p}, set(), tf.OFFLOAD_BACK) for p in back]:
            for t in tf.find_offloads(lg, ctx, gives, back, bars=bars, min_market=MIN_MARKET, want=want, keep=kept,
                                      top=(4, 2) if want else top):
                key = offer_key(t['partner'], t['give'], t['get'])
                if key not in found:
                    found[key] = t
                    offloads.add(key)
        log(f'  {drops} drops due (back: {back}); offload offers: {len(offloads)}')
    from fantasy_database import TradeOffer   # pending offers are always rated, found by the search or not
    for o in ([] if want else TradeOffer.select().where((TradeOffer.league == lg.id) & (TradeOffer.status == 'offered'))):
        if o.key not in found:
            t = tf.evaluate_trade(lg, o.partner, json.loads(o.give_names or '[]'), json.loads(o.get_names or '[]'))
            if t:
                found[o.key] = t
                log(f'  pending {o.partner} {t["give"]} -> {t["get"]}: {t["me"]["week"]:{"+.0f" if lg.is_points else "+.3f"}}/wk')
    def gain(m):   # a category league ranks by the engine's key: wins, near-ties by categories
        return m['week'] if lg.is_points else m['week'] + lo.STAGE_TIEBREAK * m['cats']
    rows = sorted(found.values(), key=lambda t: -gain(t['me']))
    if want:   # offload offers have no FPTS figure to rank by before their odds: all rated
        mine_first = [t for t in rows if offer_key(t['partner'], t['give'], t['get']) not in offloads]
        rows = mine_first[:SEARCH_RATE] + [dict(t, unrated=True) for t in mine_first[SEARCH_RATE:]] + \
            [t for t in rows if offer_key(t['partner'], t['give'], t['get']) in offloads]
    odds, base, note = None, None, None
    if lg.is_points:   # season odds are points-only: a category league gets no note
        try:
            odds = _season_odds(lg, log)
            b = odds.run()
            me = odds.ix[lg.my_team]
            base = {'playoff': float(b['playoff'][me]), 'title': float(b['title'][me]),
                    'teams': {t: {'playoff': float(b['playoff'][i]), 'title': float(b['title'][i])} for t, i in odds.ix.items()}}
        except (Unsupported, SystemExit, Exception) as e:   # a lapsed Yahoo login (SystemExit) too: the FPTS ranking still lands
            note = f'no season odds: {e}'
            log(note)
            odds = None
    worth = {}   # {team: its pricer}
    if odds is not None:
        import title_odds
        from fantasy_team_helper import get_team_by_abv
        worth[lg.my_team] = title_odds._worth(lg, odds)[0]
    activity = None   # who still sets lineups (Yahoo daily rosters only): an offer to a manager who stopped likely goes unanswered
    if lg.platform == 'yahoo':
        try:
            import manager_activity
            activity = manager_activity.activity(lg)
        except (SystemExit, Exception) as e:   # a lapsed Yahoo login: the board still lands
            log(f'no manager activity: {e}')
    out, link = [], yahoo_links(lg)
    from fantasy_team_helper import get_undroppable_players
    flagged = set(get_undroppable_players(lg))
    active = ctx.rosters[lg.my_team]['active']
    for t in rows:
        drop = []
        if lg.is_points:
            value = worth[lg.my_team].value if worth else {p: d.fpts for p, d in ctx.insts[0].players.items()}
            drop = forced_drops(active, lg.roster_size, t['give'], t['get'], value, flagged)
        row = {'url': link(t['partner'], t['give'], t['get'], drop), 'drop': drop, 'key': offer_key(t['partner'], t['give'], t['get']), 'partner': t['partner'], 'partner_name': t['partner_name'],
               'give': t['give'], 'get': t['get'], 'cut': t['cut'], 'me': t['me'], 'market': t['market'],
               'partner_week': t['partner_week'], 'partner_adds': t.get('partner_adds'),
               'odds': None}
        if odds is not None and t['partner'] in odds.ix and not t.get('unrated'):
            if t['partner'] not in worth:
                worth[t['partner']] = worth[lg.my_team].of(t['partner'], get_team_by_abv(lg, t['partner']).pickup_rate or 0.0)
            mine_d = worth[lg.my_team].deltas([p for p in odds.rosters[lg.my_team] if p not in t['give']] + t['get'])
            their_d = worth[t['partner']].deltas([p for p in odds.rosters[t['partner']] if p not in t['get']] + t['give'])   # who he cuts is up to the pricer
            d1 = {w: {**mine_d[w], **their_d[w]} for w in mine_d}
            if row['key'] in offloads:
                row['me'] = {'week': round(sum(d1[w][lg.my_team] for w in d1) / max(len(d1), 1), 1)}
            r = odds.run(d1)
            me, them = odds.ix[lg.my_team], odds.ix[t['partner']]
            po = [w for w in odds.po_weeks if w in d1]
            row['odds'] = {'title': float(r['title'][me]), 'playoff': float(r['playoff'][me]),
                           'partner_title_before': base['teams'][t['partner']]['title'],
                           'partner_title_after': float(r['title'][them]),
                           'playoff_fpts': round(sum(d1[w][lg.my_team] for w in po) / max(len(po), 1), 1)}
            log(f"  odds {t['partner']} {t['give']} -> {t['get']}: {row['odds']['title']:.1%}")
        if row['odds'] or row['key'] not in offloads:   # an offload offer is only its odds
            out.append(row)
    out.sort(key=lambda r: (r['odds'] is None, -(r['odds']['title'] if r['odds'] else gain(r['me']))))
    payload = {'league': lg.id, 'built': datetime.now().isoformat(timespec='seconds'), 'seconds': round(time.time() - t0),
               'fingerprint': fingerprint, 'units': 'fpts' if lg.is_points else 'wins',
               'scrub_line': round(line, 1), 'scrub_margin': keepers_x() if lg.is_points else None,
               'best_free_agent': best, 'best_free_agent_fpg': round(best_fpg, 1), 'scrubs': scrub, 'anchors': anchors,
               'drops': drops, 'spare': spare,
               'min_market': MIN_MARKET, 'bars': bars, 'base': base, 'note': note, 'trades': out,
               'my_fpg': {p: round(ctx.insts[0].players[p].fpts, 1) for p in mine} if lg.is_points else None, 'want': want,
               'activity': activity}
    path = cache_path(lg.id, 'search.json' if want else 'json')
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(payload, f, indent=1)
    os.replace(tmp, path)
    log(f'done: {len(out)} trades, {payload["seconds"]} s')
    return payload


# ---------------------------------------------------------------- the API side

_procs = {}


def running(league_id, search=False):
    proc = _procs.get((league_id, search))
    if proc is not None:
        if proc.poll() is None:
            return True
        _procs.pop((league_id, search), None)   # two requests may get here at once
        if proc.returncode:
            print(f'trade board {league_id}: build died, exit {proc.returncode}', flush=True)
    lock = cache_path(league_id, 'search.lock' if search else 'lock')   # a run started by an earlier server process
    return os.path.exists(lock) and time.time() - os.path.getmtime(lock) < STALE_LOCK


def _keep_failed_log(path):
    """A run that never got to its `done` line died: its log moves to <name>.failed.log before the next run writes over it."""
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            died = '\ndone: ' not in '\n' + f.read()
        if died:
            os.replace(path, path[:-len('.log')] + '.failed.log')
    except OSError:   # no log yet
        pass


def start(league_id, want=None):
    """Start a build (or with `want`, a player search) in its own process (season_odds changes a module constant; the API
    keeps its own). False = one of that kind runs."""
    search = bool(want)
    if running(league_id, search):
        return False
    os.makedirs(os.path.join(ROOT, '.cache'), exist_ok=True)
    path = cache_path(league_id, 'search.log' if search else 'log')
    _keep_failed_log(path)
    log = open(path, 'w', encoding='utf-8')
    env = {**os.environ, 'PYTHONIOENCODING': 'utf-8'}
    _procs[(league_id, search)] = subprocess.Popen([sys.executable, os.path.join(ROOT, 'trade_board.py'), league_id] + ([want] if want else []), cwd=ROOT,
                                         stdout=log, stderr=subprocess.STDOUT, env=env,
                                         creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    log.close()
    return True


def search_targets(lg):
    """Other teams' players a search can price: active (not in an IL slot), not Out, with a game this season. trade_finder
    can't price an IL'd, Out or statless player, so offering him would wait a minute for a false "none"."""
    from fantasy_database import FantasyTeam, FantasyTeamPlayer, GameLine, Player
    from projections import season_label
    teams = [t.id for t in FantasyTeam.select(FantasyTeam.id).where((FantasyTeam.league == lg.id) & (FantasyTeam.abv != lg.my_team))]
    rows = list(FantasyTeamPlayer.select(FantasyTeamPlayer.player_id, FantasyTeamPlayer.player_name).where(   # raw ids, not objects
        FantasyTeamPlayer.fantasy_team_id.in_(teams or [0]) & (FantasyTeamPlayer.il == False)).tuples())  # noqa: E712
    ids = [pid for pid, _ in rows] or [0]
    out_ids = {p.id for p in Player.select(Player.id).where(Player.id.in_(ids) & (Player.injury_status == 'O'))}
    played = {g.player_id for g in GameLine.select(GameLine.player_id).where(GameLine.player_id.in_(ids) & (GameLine.season == season_label())).distinct()}
    return sorted(name for pid, name in rows if name and pid in played and pid not in out_ids)


def _offers(league_id):
    from fantasy_database import TradeOffer
    return list(TradeOffer.select().where(TradeOffer.league == league_id))


def _market_now(lg, key, partner, give, get, price=True):
    """The room's view of an offer as the page showed it (board or search cache), else priced now; None if it can't be."""
    for ext in ('json', 'search.json'):
        try:
            with open(cache_path(lg.id, ext), encoding='utf-8') as f:
                for t in json.load(f).get('trades', []):
                    if t.get('key') == key and t.get('market'):
                        return t['market']
        except (OSError, ValueError):
            pass
    if not price or lg.missing_trade_finder():
        return None
    try:
        import trade_finder as tf
        t = tf.evaluate_trade(lg, partner, list(give), list(get))
        return t['market'] if t else None
    except Exception:
        return None


def set_status(lg, key, status, partner='', give=(), get=(), price=True):
    """Marking an offer `offered` records what the partner saw (sent_share = market.they / market.get, partner_bars learns
    from it); back to `open` clears it (an undone send is not an answer)."""
    from fantasy_database import TradeOffer
    if status not in STATUSES:
        raise ValueError(f'status is one of {", ".join(STATUSES)}')
    row = TradeOffer.get_or_none((TradeOffer.league == lg.id) & (TradeOffer.key == key))
    extra = {}
    if status == 'offered' and not (row and row.status == 'offered' and row.sent_share is not None):
        m = _market_now(lg, key, partner or (row and row.partner), give or json.loads((row and row.give_names) or '[]'),
                        get or json.loads((row and row.get_names) or '[]'), price)
        extra = {'sent_at': datetime.now(), 'sent_market': json.dumps(m) if m else None,
                 'sent_share': round(m['they'] / m['get'], 4) if m and m.get('get') else None}
    elif status == 'open':
        extra = {'sent_at': None, 'sent_share': None, 'sent_market': None}
    if row is None:
        TradeOffer.create(league=lg.id, key=key, status=status, partner=partner, give_names=json.dumps(list(give)),
                          get_names=json.dumps(list(get)), updated=datetime.now(), **extra)
    else:
        TradeOffer.update(status=status, updated=datetime.now(), **extra, **({'partner': partner, 'give_names': json.dumps(list(give)),
                          'get_names': json.dumps(list(get))} if partner else {})).where(
            (TradeOffer.league == lg.id) & (TradeOffer.key == key)).execute()


def record_pending(lg, price=True):
    """Offers Yahoo holds as proposed by me become `offered` by themselves (owner 2027-01-01, going down the list: "gray out
    the ones that it can't be offered"); no click, so it works on the read-only public site too. One Yahoo call, run by the
    roster syncs. My ✕ on a listed offer stands. One marked here that Yahoo no longer lists: `accepted` if the rosters show
    it, else `declined` with no share (rejected, expired and withdrawn look alike, so no bar learns); it turns `accepted`
    when they show it later (a trade leaves the list before the rosters move). price=False (inside a web request): an offer
    not in the board cache is marked without pricing it. Returns change lines."""
    if lg.platform != 'yahoo' or lg.missing_trade_finder():
        return []
    import pull_yahoo
    from fantasy_database import FantasyTeam, Player, TradeOffer
    from lineup_optimizer import _roster
    teams = {t.platform_team_id: t for t in FantasyTeam.select().where(FantasyTeam.league == lg.id) if t.platform_team_id}
    me = next((tid for tid, t in teams.items() if t.abv == lg.my_team), None)
    if me is None:
        return []
    key = f'nba.l.{lg.platform_league_id}'
    root = pull_yahoo.fetch(f'league/{key}/transactions;team_key={key}.t.{me};type=pending_trade')
    names = {p.yahoo_id: p.name for p in Player.select(Player.name, Player.yahoo_id).where(Player.yahoo_id.is_null(False))}
    pending = [t for t in pull_yahoo.parse_pending_trades(root) if t['trader'] == me]
    listed, lines = {t['key'] for t in pending}, []   # by Yahoo's key: a name I can't read never closes a live offer

    def update(offer, **values):
        TradeOffer.update(**values).where((TradeOffer.league == lg.id) & (TradeOffer.key == offer)).execute()
    for t in pending:
        give = [names[i] for i, src in t['players'] if src == me and i in names]
        get = [names[i] for i, src in t['players'] if src == t['tradee'] and i in names]
        if t['tradee'] not in teams or len(give) + len(get) != len(t['players']):
            continue
        partner = teams[t['tradee']].abv
        offer = offer_key(partner, give, get)
        where = (TradeOffer.league == lg.id) & (TradeOffer.key == offer)
        row = TradeOffer.get_or_none(where)
        if row and row.status == 'declined' and json.loads(row.sent_market or '{}').get('yahoo') == t['key']:
            continue
        if row is None or row.status != 'offered':
            set_status(lg, offer, 'offered', partner, give, get, price=price)
            lines.append(f"trade offered: {partner} {', '.join(give)} -> {', '.join(get)}")
            row = TradeOffer.get(where)
        mark = {k: v for k, v in json.loads(row.sent_market or '{}').items() if k not in ('closed', 'share')}
        update(offer, sent_market=json.dumps({**mark, 'yahoo': t['key']}))
    mine = set(_roster(teams[me]))
    for row in TradeOffer.select().where((TradeOffer.league == lg.id) & TradeOffer.status.in_(['offered', 'declined'])):
        mark = json.loads(row.sent_market or '{}')
        give, get = json.loads(row.give_names or '[]'), json.loads(row.get_names or '[]')
        done = set(get) <= mine and not set(give) & mine
        if row.status == 'offered' and mark.get('yahoo') and mark['yahoo'] not in listed:
            status, share = ('accepted', row.sent_share) if done else ('declined', None)
            mark = {**mark, 'closed': mark.pop('yahoo'), 'share': row.sent_share}
        elif row.status == 'declined' and mark.get('closed') and done:
            status, share = 'accepted', mark.get('share')
        else:
            continue
        update(row.key, status=status, sent_share=share, sent_market=json.dumps(mark), updated=datetime.now())
        lines.append(f"trade {status}: {row.partner} {', '.join(give)} -> {', '.join(get)}")
    return lines


def partner_bars(league_id):
    """{partner: the share of what they give they must gain in the room's view} for managers who answered a sent offer
    (owner 2026-12-09: the bar is per manager). Rejected = offered then declined; accepted = accepted. A rejection at s
    lifts his bar to s + BAR_STEP; an acceptance at a caps it there (a rejection at or above a share he took was about
    the players, not the price: ignored). Between 0 and BAR_MAX (one no over a player he loves must not hide every
    offer to him). Everyone else: MIN_MARKET."""
    from fantasy_database import TradeOffer
    rej, acc = {}, {}
    for o in TradeOffer.select().where((TradeOffer.league == league_id) & TradeOffer.sent_share.is_null(False)):
        if o.status == 'declined':
            rej.setdefault(o.partner, []).append(o.sent_share)
        elif o.status == 'accepted':
            acc.setdefault(o.partner, []).append(o.sent_share)
    bars = {}
    for p in set(rej) | set(acc):
        floor = min(acc[p]) if p in acc else None
        no = [s for s in rej.get(p, []) if floor is None or s < floor]
        hi = max(no) + BAR_STEP if no else None
        bar = (max(MIN_MARKET, hi) if hi is not None else MIN_MARKET) if floor is None else \
            (min(floor, max(MIN_MARKET, hi)) if hi is not None else min(floor, MIN_MARKET))
        bars[p] = round(min(BAR_MAX, max(0.0, bar)), 4)
    return bars


def board(lg, autostart=True):
    """The last built board with each offer's status. An OFFERED offer whose players now sit on the other side (my roster
    holds what I'd get and none of what I'd give) is marked accepted (only offered ones: a smaller deal inside a bigger one
    that landed passes the same test). An offered or accepted offer a rebuild dropped is added back from the table
    (`gone`), so its players stay tied up and it can still be captured. A board built on other rosters is `stale`; a stale
    or missing one starts a rebuild by itself, at most every AUTO_EVERY seconds."""
    from fantasy_database import FantasyTeam
    from lineup_optimizer import _roster
    path = cache_path(lg.id)
    payload = None
    if os.path.exists(path):
        with open(path, encoding='utf-8') as f:
            payload = json.load(f)
    stale = payload is None or payload.get('fingerprint') != roster_fingerprint(lg)
    age = time.time() - os.path.getmtime(path) if payload else None
    started = False
    if autostart and (payload is None or (stale and age > AUTO_EVERY)):
        started = start(lg.id)
    offers = _offers(lg.id)
    statuses = {o.key: o.status for o in offers}
    search = None
    if os.path.exists(cache_path(lg.id, 'search.json')):
        with open(cache_path(lg.id, 'search.json'), encoding='utf-8') as f:
            search = json.load(f)
    if payload:
        listed = {t['key'] for t in payload['trades']}
        searched = {t['key']: t for t in (search or {}).get('trades', [])}
        for o in offers:
            if o.status in ('offered', 'accepted') and o.key not in listed:   # an offer sent from a search keeps its numbers
                payload['trades'].append(searched.get(o.key) or {'key': o.key, 'partner': o.partner, 'partner_name': '', 'gone': True,
                                          'give': json.loads(o.give_names or '[]'), 'get': json.loads(o.get_names or '[]')})
        me = FantasyTeam.get_or_none((FantasyTeam.league == lg.id) & (FantasyTeam.abv == lg.my_team))
        mine = set(_roster(me)) if me else set()
        for t in payload['trades']:
            if statuses.get(t['key']) == 'offered' and set(t['get']) <= mine and not (set(t['give']) & mine):
                set_status(lg, t['key'], 'accepted', t['partner'], t['give'], t['get'])
                statuses[t['key']] = 'accepted'
    teams = list(FantasyTeam.select().where(FantasyTeam.league == lg.id))
    return {'board': payload, 'statuses': statuses, 'stale': stale, 'running': running(lg.id) or started,
            'age_seconds': round(age) if age is not None else None,
            'owners': {t.abv: t.owner_name or t.name for t in teams},   # the page shows managers, not abbreviations
            'bars': partner_bars(lg.id),   # live: a no marked since the build already moves that manager's bar
            'targets': search_targets(lg),   # the player search's list
            'search': search, 'search_running': running(lg.id, True),
            'search_stale': bool(search) and search.get('fingerprint') != roster_fingerprint(lg)}


def _incident(key, failing):
    """One push when nightly boards start failing, one when they are back."""
    try:
        import pharos
        pharos.incident(f'trade-board-{key}', failing, source='fantasy', noun='trade board')
    except Exception as e:
        print(f'trade board nightly: pharos: {e}', flush=True)


def _watch(lg, proc):
    """Wait for a nightly build and say how it ended (a dead one's log: `_keep_failed_log`)."""
    import pharos
    path = cache_path(lg.id)
    died = proc.wait() != 0
    age = f'offers are from {pharos.ago(datetime.fromtimestamp(os.path.getmtime(path)))}' if os.path.exists(path) else 'no offers yet'
    _incident(lg.id, {lg.name: age} if died else {})


def nightly():
    """After the nightly stats refresh (daily_leaders' poller, nightly_stats on_done): rebuild every league's board on the new
    stats, one hidden process per league with a trade finder. A build that dies sends a push, and so does the next good one:
    the page would just keep showing the old board. Never raises (it rides on the poller)."""
    try:
        from leagues import list_leagues
        for lg in list_leagues():
            if lg.capabilities().get('trade_finder'):
                if start(lg.id):
                    threading.Thread(target=_watch, args=(lg, _procs[(lg.id, False)]), daemon=True).start()
                else:
                    print(f'trade board nightly: {lg.id} not started, a build is running or died under {STALE_LOCK // 60} min ago', flush=True)
        _incident('nightly', {})
    except Exception as e:   # the board is a courtesy: never break the poller
        print(f'trade board nightly: {e}')
        _incident('nightly', {'Nightly rebuild': 'did not start'})


def main(league_id, want=None):
    lock = cache_path(league_id, 'search.lock' if want else 'lock')
    os.makedirs(os.path.dirname(lock), exist_ok=True)
    with open(lock, 'w') as f:
        f.write(str(os.getpid()))
    try:
        build(league_id, log=lambda s: print(s, flush=True), want=want)
    finally:
        try:
            os.remove(lock)
        except OSError:
            pass


if __name__ == '__main__':
    if len(sys.argv) not in (2, 3):
        raise SystemExit('python trade_board.py <league id> [player to search offers for]')
    main(*sys.argv[1:])
