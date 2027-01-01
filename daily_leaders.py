"""Daily Leaders: every NBA stat line of a date, live, scored by one league's rules.

Source: ESPN's public site API, one scoreboard call plus one summary per game. cdn.nba.com refuses
this host (403) and stats.nba.com box scores stay empty until well after a game ends, so neither
can be live. ESPN's play-by-play gives what its box score lacks: times blocked (a block play's
first participant is the shooter) and technical fouls.

Throttled: a date is refetched at most every REFRESH_SECONDS, only its unfinished games; a finished
game is kept for the life of the process. A background poller (start_poller) keeps today and last
night's late games current whether or not anyone has the page open, so it is ready when opened,
and starts the nightly season-stats refresh once a night is final (nightly_stats.py).
"""
import re
import threading
import time
from datetime import date, datetime, timedelta
from statistics import mean
from zoneinfo import ZoneInfo

import requests

from leagues import CATEGORY_CATALOG, fantasy_points

ESPN = 'https://site.api.espn.com/apis/site/v2/sports/basketball/nba'
REFRESH_SECONDS = 75        # a live slate is refetched this often (was 5 min until 2026-10-20: a 15-game night is ~2,200 ESPN calls at 75 s, ~550 at 300; ~0.9 s CPU per 5 games)
IDLE_REFRESH_SECONDS = 3 * 3600  # a slate with nothing started yet (tip-off times can move)
NEAR_TIP_REFRESH_SECONDS = 3600  # ... hourly once the first tip is less than that away
OVERDUE_SECONDS = 2 * 60    # a page request fetches itself when the poller is this late (stalled, machine slept)
MIN_SLEEP, MAX_SLEEP = 30, 3 * 3600  # the poller sleeps until the next thing is due, within these
CHANNEL_CHECK_HOURS = (7, 10, 12, 14, 16)  # Eastern: scoreboard recheck before tip-off, when TV channels (broadcasts) get filled in
FORCE_FLOOR_SECONDS = 60    # the Refresh button can't go faster than this
SCALE_SECONDS = 60 * 60     # league pools and the name index change slowly
NBA_TZ = ZoneInfo('America/New_York')  # an NBA "day" is an Eastern-time date

_lock = threading.Lock()
_days = {}    # date -> {'fetched': epoch, 'scoreboard': [...], 'games': {event id: parsed summary}}
_cache = {}   # key -> (epoch, value), for _cached
_tips = {}    # date -> _tipped() at the last fetch
_dnp = {}     # event id -> [{espn id, name, team, reason}]: box-score players who didn't play (kept off the stat lines)


def _cached(key, build, ttl=SCALE_SECONDS):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    value = build()
    _cache[key] = (time.time(), value)
    return value


def nba_today():
    return datetime.now(NBA_TZ).date()


# ---------------------------------------------------------------- ESPN

def _session():
    """One kept-alive connection, retried with backoff: ESPN drops a TLS handshake now and then
    (SSL EOF on 2 of 6 calls, 2026-10-09)."""
    from requests.adapters import HTTPAdapter
    from urllib3.util.retry import Retry
    session = requests.Session()
    retry = Retry(total=3, backoff_factor=1.0, status_forcelist=(429, 500, 502, 503, 504), allowed_methods=('GET',))
    session.mount('https://', HTTPAdapter(max_retries=retry))
    return session


_http = _session()


_calls = {}   # Eastern date -> ESPN calls made from here (retries not counted): tune REFRESH_SECONDS against the ~2,500 a day guess


def _get(path, **params):
    today = nba_today()
    _calls[today] = _calls.get(today, 0) + 1
    for old in [d for d in _calls if d < today - timedelta(days=7)]:
        del _calls[old]
    resp = _http.get(f'{ESPN}/{path}', params=params, timeout=15)
    resp.raise_for_status()
    return resp.json()


def _scoreboard(day):
    """[{id, state, detail, start, teams: [{abbr, score, home, winner}]}] for one date."""
    games = []
    for event in _get('scoreboard', dates=day.strftime('%Y%m%d')).get('events', []):
        comp = event['competitions'][0]
        status = comp['status']['type']
        games.append({
            'id': event['id'],
            'state': status['state'],          # pre | in | post
            # ESPN season type: 1 preseason, 2 regular season, 3 playoffs, 5 play-in
            'preseason': (event.get('season') or {}).get('type') == 1,
            'season_type': (event.get('season') or {}).get('type'),
            'cup_final': (comp.get('type') or {}).get('abbreviation') == 'CC',  # in no regular-season stats
            'detail': status.get('shortDetail') or status.get('detail'),
            'period': comp['status'].get('period'), 'clock': comp['status'].get('displayClock'),
            'start': event.get('date'),
            # [{market: national|home|away, names: [...]}]; thin until close to tip-off, so it is refetched with the board
            'broadcasts': [{'market': b.get('market'), 'names': b.get('names') or []} for b in comp.get('broadcasts') or []],
            'teams': [{'abbr': c['team']['abbreviation'], 'name': c['team'].get('displayName'),
                       'score': int(c['score']) if c.get('score') else None,
                       'home': c['homeAway'] == 'home', 'winner': c.get('winner')}
                      for c in comp['competitors']],
        })
    return games


def _made_attempted(text):
    made, _, attempted = (text or '0-0').partition('-')
    return int(made or 0), int(attempted or 0)


TECH_RE = re.compile(r'technical foul', re.I)  # not "makes technical free throw"
NOT_PLAYER_TECH_RE = re.compile(r'second|delay|team|coach|bench', re.I)  # defensive 3 seconds etc.


def _summary(game):
    """{espn athlete id: stat line} for one game, from ESPN's summary (box score + play-by-play)."""
    data = _get('summary', event=game['id'])
    winners = {t['abbr']: t['winner'] for t in game['teams']} if game['state'] == 'post' else {}
    teams = [t['abbr'] for t in game['teams']]
    lines, dnp = {}, []
    on_court = {}  # ESPN team id -> athlete ids on the floor now (starters, then every substitution replayed)
    for team in data.get('boxscore', {}).get('players', []):
        abbr = team['team']['abbreviation']
        block = team['statistics'][0] if team.get('statistics') else None
        if not block:
            continue
        keys = block['names']
        on_court[team['team']['id']] = {a['athlete']['id'] for a in block['athletes'] if a.get('starter')}
        for athlete in block['athletes']:
            if athlete.get('didNotPlay') or not athlete.get('stats'):
                if athlete.get('didNotPlay'):
                    dnp.append({'espn_id': athlete['athlete']['id'], 'name': athlete['athlete']['displayName'],
                                'team': abbr, 'reason': (athlete.get('reason') or '').lower().capitalize()})
                continue
            s = dict(zip(keys, athlete['stats']))
            minutes = int(s.get('MIN') or 0) if str(s.get('MIN', '')).isdigit() else 0
            if not minutes:
                continue
            fgm, fga = _made_attempted(s.get('FG'))
            fg3m, fg3a = _made_attempted(s.get('3PT'))
            ftm, fta = _made_attempted(s.get('FT'))
            num = lambda k: int(str(s.get(k) or 0).lstrip('+') or 0)
            info = athlete['athlete']
            lines[info['id']] = {
                'espn_id': info['id'], 'name': info['displayName'], 'team': abbr,
                'opp': next((t for t in teams if t != abbr), None), 'starter': athlete.get('starter', False),
                'MIN': minutes, 'PTS': num('PTS'), 'REB': num('REB'), 'AST': num('AST'), 'STL': num('STL'),
                'BLK': num('BLK'), 'TOV': num('TO'), 'PF': num('PF'), 'OREB': num('OREB'), 'DREB': num('DREB'),
                'PLUS_MINUS': num('+/-'), 'FGM': fgm, 'FGA': fga, 'FG3M': fg3m, 'FG3A': fg3a, 'FTM': ftm, 'FTA': fta,
                'BLKA': 0, 'TECH': 0, 'W': (1 if winners[abbr] else 0) if abbr in winners else None,
            }
    for play in data.get('plays', []):
        if (play.get('type') or {}).get('text') == 'Substitution':  # participants: [enters, exits]
            floor = on_court.get((play.get('team') or {}).get('id'))
            who = [p.get('athlete', {}).get('id') for p in play.get('participants', [])]
            if floor is not None and len(who) == 2:
                floor.discard(who[1])
                floor.add(who[0])
            continue
        text = play.get('text') or ''
        people = [p.get('athlete', {}).get('id') for p in play.get('participants', [])]
        if not people or people[0] not in lines:
            continue
        if ' blocks ' in text and len(people) >= 2:
            lines[people[0]]['BLKA'] += 1
        elif TECH_RE.search(text) and not NOT_PLAYER_TECH_RE.search(text):
            lines[people[0]]['TECH'] += 1
    _dnp[game['id']] = dnp
    live = game['state'] == 'in'
    floors = set().union(*on_court.values()) if on_court else set()
    for line in lines.values():
        line['ON'] = (line['espn_id'] in floors) if live else None  # on the floor right now (None: not live)
        tens = sum(line[k] >= 10 for k in ('PTS', 'REB', 'AST', 'STL', 'BLK'))
        line['DD2'], line['TD3'] = int(tens >= 2), int(tens >= 3)
    return lines


def _started(cur):
    """A game is on or has just ended and isn't stored as final yet."""
    now = datetime.now().astimezone()
    return any(g['state'] == 'in' or (g['state'] == 'post' and g['id'] not in cur['final'])
               or (g['state'] == 'pre' and g['start'] and datetime.fromisoformat(g['start'].replace('Z', '+00:00')) <= now)
               for g in cur['scoreboard'])


def _all_final(cur):
    return bool(cur['scoreboard']) and all(g['state'] == 'post' and g['id'] in cur['final'] for g in cur['scoreboard'])


def _due(cur, floor):
    """Should a cached day be refetched? Never once every game is stored final."""
    if cur is None:
        return True
    if _all_final(cur):
        return False
    return time.time() - cur['fetched'] >= floor


def _next_channel_check(after):
    """Epoch of the first CHANNEL_CHECK_HOURS Eastern slot strictly after `after`."""
    t = datetime.fromtimestamp(after, NBA_TZ)
    for day in (t.date(), t.date() + timedelta(days=1)):
        for h in CHANNEL_CHECK_HOURS:
            slot = datetime.combine(day, datetime.min.time(), NBA_TZ).replace(hour=h)
            if slot > t:
                return slot.timestamp()


def due_at(cur):
    """Epoch when the poller next refetches a day, or None once every game is final: while a game
    is on, REFRESH_SECONDS after the last fetch; before tip-off, the first tip (or the idle
    recheck, if sooner)."""
    if cur is None:
        return 0.0
    if _all_final(cur):
        return None
    if _started(cur):
        return cur['fetched'] + REFRESH_SECONDS
    tips = [datetime.fromisoformat(g['start'].replace('Z', '+00:00')).timestamp()
            for g in cur['scoreboard'] if g['state'] == 'pre' and g.get('start')]
    # Within IDLE_REFRESH_SECONDS of tip-off, recheck hourly: a game moved earlier shows up within the hour.
    near = tips and min(tips) - time.time() < IDLE_REFRESH_SECONDS
    # Broadcasts are announced a few hours before tip-off, so also recheck at fixed morning/afternoon slots.
    return min([cur['fetched'] + (NEAR_TIP_REFRESH_SECONDS if near else IDLE_REFRESH_SECONDS),
                _next_channel_check(cur['fetched'])] + tips)


def _polled_days():
    today = nba_today()
    return (today - timedelta(days=1), today)


def slate(day, force=False, poll=False):
    """The date's games and stat lines. The poller owns today and yesterday (refetched at due_at);
    a page request only fetches a day nobody has cached, another day after REFRESH_SECONDS while it
    has unfinished games, today/yesterday when the poller is OVERDUE_SECONDS late (a stalled
    thread or a slept machine can't leave a halftime check empty), or anything with force
    (FORCE_FLOOR_SECONDS)."""
    cur = _days.get(day)
    if cur and not poll and not force and day in _polled_days() and (due_at(cur) or time.time()) + OVERDUE_SECONDS >= time.time():
        return cur   # without the lock: the poller holds it for seconds while it asks ESPN about every live game
    with _lock:
        cur = _days.get(day)
        if poll:
            stale = cur is None or (due_at(cur) is not None and time.time() >= due_at(cur))
        elif force:
            stale = _due(cur, FORCE_FLOOR_SECONDS)
        else:
            due = due_at(cur) if cur is not None else 0.0
            stale = (cur is None or (day not in _polled_days() and _due(cur, REFRESH_SECONDS))
                     or (day in _polled_days() and due is not None and time.time() > due + OVERDUE_SECONDS))
        if stale:
            games = dict(cur['games']) if cur else {}
            finished = set(cur['final']) if cur else set()
            board = _scoreboard(day)
            for g in board:
                if g['state'] == 'pre' or g['id'] in finished:
                    continue
                try:
                    games[g['id']] = _summary(g)
                except requests.RequestException as e:  # keep its last lines; not final, so retried
                    print(f'daily leaders: game {g["id"]}: {e}')
                    continue
                if g['state'] == 'post':
                    finished.add(g['id'])
                    _fold(day, g, games[g['id']])
            new_finals = finished - (set(cur['final']) if cur else set())
            cur = {'fetched': time.time(), 'scoreboard': board, 'games': games, 'final': finished}
            _days[day] = cur
            if day in _polled_days():
                tips, before = _tipped(cur), _tips.get(day, [])
                _tips[day] = tips
                if new_finals or tips != before:
                    _rebuild_pages(day, 'box scores' if new_finals else 'tip-off')
        return cur


def tip_offs(day):
    """{team display name: ISO start} of one date for a page being built: the held slate, else one short try at ESPN outside the
    slate lock, so an outage holds up neither the page nor the poller. Raises requests.RequestException."""
    cur = _days.get(day)
    if cur:
        games = [(g['start'], [t['name'] for t in g['teams']]) for g in cur['scoreboard']]
    else:
        resp = requests.get(f'{ESPN}/scoreboard', params={'dates': day.strftime('%Y%m%d')}, timeout=4)
        resp.raise_for_status()
        games = [(e.get('date'), [c['team'].get('displayName') for c in e['competitions'][0]['competitors']])
                 for e in resp.json().get('events', [])]
    return {name: start.replace('Z', '+00:00') for start, names in games if start for name in names}


def _tipped(cur):
    """The scheduled start times of a slate that have come (week_actuals.started), so one page rebuild per start time."""
    from week_actuals import started
    return sorted({g.get('start') or '' for g in cur['scoreboard'] if started(g)})


def game_marks():
    """[(day, start times that have come, final box scores held, corrections to them)] of today and yesterday, for page_cache.fingerprint: a
    tip-off closes that game's players to pickups, drops and lineups; the live score in between is left out."""
    return [(d.isoformat(), _tips.get(d, []), sorted((_days.get(d) or {}).get('final', ())), _rechecks.get(d, {}).get('changed', 0))
            for d in _polled_days()]


def _rebuild_pages(day, why):
    """Games of today or last night tipped off, went final or were corrected: rebuild the cached Matchup pages."""
    import canon
    import page_cache
    canon.forget(day)   # the platform's lineups and points for the day, up to 90 s old
    page_cache.after_pull(why)


MORNING_AFTER_HOUR = 8      # Eastern: a game night lasts until this hour the next morning


def board_window():
    """{from, until} (ISO): the box scores lead Tonight from the first scheduled tip-off to
    MORNING_AFTER_HOUR. from None = no games; past `until` the answer is out of date; None = slates not read yet. The page
    compares it with its own clock, so an old answer still switches on time. Poller's cache only, no lock: /api/fantasy
    must not wait on ESPN."""
    now = datetime.now(NBA_TZ)
    at = lambda day, hour: datetime.combine(day, datetime.min.time(), NBA_TZ).replace(hour=hour)
    for day in _polled_days():
        cur = _days.get(day)
        if cur is None:
            return None
        until = at(day + timedelta(days=1), MORNING_AFTER_HOUR)
        starts = [datetime.fromisoformat(g['start'].replace('Z', '+00:00')) for g in cur['scoreboard'] if g.get('start')]
        if starts and now < until:
            return {'from': min(starts).isoformat(), 'until': until.isoformat()}
    return {'from': None, 'until': at(now.date() + timedelta(days=1), 0).isoformat()}


def _iso_due(t):
    """A due time as the page's next refetch: never in the past; None stays None."""
    return datetime.fromtimestamp(max(t, time.time())).astimezone().isoformat() if t is not None else None


def tonight_slate():
    """{date, games} of today from the poller's cache (no lock, as board_window), or None before it has them: the tiles
    over Tonight's pickups, whatever date the board shows."""
    today = nba_today()
    cur = _days.get(today)
    return {'date': today.isoformat(), 'games': cur['scoreboard']} if cur else None


def tonight_before_tip():
    """tonight_slate while no game has started, else None: it travels in the /api/fantasy config, whose ETag a live
    score would change every REFRESH_SECONDS."""
    t = tonight_slate()
    return t if t and all(g['state'] == 'pre' for g in t['games']) else None


RECHECK_AFTER_FINAL = (30 * 60, 3 * 3600)   # seconds after a night's last game went final: refetch every final box score
RECHECK_MORNING_HOUR = 9                     # Eastern, the morning after: the last refetch (the stat-correction window is over)
_rechecks = {}  # NBA date -> {'final_at': epoch every game was first seen final, 'done': refetches made}


def _recheck_times(day, final_at):
    morning = datetime.combine(day + timedelta(days=1), datetime.min.time(), NBA_TZ).replace(hour=RECHECK_MORNING_HOUR).timestamp()
    return [final_at + s for s in RECHECK_AFTER_FINAL] + [max(morning, final_at + RECHECK_AFTER_FINAL[-1] + 60)]


def recheck(day, cur):
    """ESPN corrects a box score (FGA, REB, STL...) for hours after it calls the game final, but `slate` freezes a game
    at its first final fetch: a stale FGA fed the Fantrax-totals check and Daily Leaders until a restart. Until the
    recheck times pass we use ESPN's first lines; then every final game is refetched at `RECHECK_AFTER_FINAL` after the
    night's last game went final and again the next morning at RECHECK_MORNING_HOUR Eastern. A game whose lines changed
    replaces the held ones (season stats are rebuilt by the guarded nightly NBA pull). (The NBA's own game log can't be the referee: it is
    pulled right at the buzzer and a late game can sit in it half-played.) Returns the epoch of the next recheck or None."""
    if cur is None or not cur['final'] or not _all_final(cur):
        return None
    st = _rechecks.setdefault(day, {'final_at': time.time(), 'done': 0})
    times = _recheck_times(day, st['final_at'])
    if st['done'] >= len(times):
        return None
    if time.time() < times[st['done']]:
        return times[st['done']]
    changed = 0
    for g in cur['scoreboard']:
        if g['id'] not in cur['final']:
            continue
        try:
            lines = _summary(g)
        except requests.RequestException as e:
            print(f'daily leaders: recheck {g["id"]}: {e}')
            if changed:
                _rebuild_pages(day, 'box score corrections')
            return time.time() + REFRESH_SECONDS   # same pass again soon; `done` unchanged
        if lines != cur['games'].get(g['id']):
            with _lock:
                cur['games'][g['id']] = lines
            changed += 1
            st['changed'] = st.get('changed', 0) + 1
    st['done'] += 1
    if changed:
        _rebuild_pages(day, 'box score corrections')
    print(f'daily leaders: {day} recheck {st["done"]}/{len(times)}: {changed} of {len(cur["final"])} box scores changed')
    return times[st['done']] if st['done'] < len(times) else None


def poll_once():
    """One poller pass: today, and yesterday until its late games are final. Returns the epoch the
    next pass is due: the soonest day refetch, stats-refresh check, box-score recheck, or Eastern midnight (a new day
    to watch)."""
    import nightly_stats
    wake = []
    for day in _polled_days():
        try:
            cur = slate(day, poll=True)
            nightly_stats.tick(day, cur, on_done=_after_stats)
            wake += [due_at(cur), nightly_stats.next_check(day), recheck(day, cur)]
        except Exception as e:  # ESPN down or slow: try again soon
            print(f'daily leaders poll {day}: {e}')
            wake.append(time.time() + REFRESH_SECONDS)
    import page_cache
    page_cache.maybe_warm()   # once per NBA date and at server start
    today = nba_today()
    for day in [d for d in _days if d < today - timedelta(days=7)]:
        _days.pop(day, None)
        _tips.pop(day, None)  # browsed old dates don't pile up
    midnight = datetime.combine(today + timedelta(days=1), datetime.min.time(), NBA_TZ).timestamp() + 60
    return min([w for w in wake if w is not None] + [midnight])


def _after_stats():
    """The nightly stats refresh finished: drop the stale caches, rebuild the offer boards on the new stats (trade_board).
    The Lineup Optimizer pages were rebuilt when the pull itself ended (pulls.pull)."""
    _forget_stats()
    import trade_board
    trade_board.nightly()


def _forget_stats():
    """Season stats just changed (nightly_stats): rebuild pools, baselines and scales on next use."""
    for key in [k for k in _cache if k[0] in ('stats', 'by_name', 'scale', 'names')]:
        _cache.pop(key, None)


_poller = None


def start_poller():
    """Run poll_once in a daemon thread (once per process), sleeping until the next thing is due
    (MIN_SLEEP..MAX_SLEEP): a 5-minute rhythm only while games are on, one wake at tip-off,
    otherwise a few a day."""
    global _poller
    if _poller is not None:
        return
    def loop():
        while True:
            try:
                wake = poll_once()
            except Exception as e:
                print(f'daily leaders poller: {e}')
                wake = time.time() + REFRESH_SECONDS
            finally:   # reconnects next pass: a dropped connection otherwise fails every fold and the nightly board rebuild until a restart
                from fantasy_database import DB
                if not DB.is_closed():
                    DB.close()
            time.sleep(max(MIN_SLEEP, min(MAX_SLEEP, wake - time.time())))
    _poller = threading.Thread(target=loop, name='daily-leaders-poller', daemon=True)
    _poller.start()


_folds = {}  # NBA date -> {'folded': n, 'skipped': n} from ESPN folds this process


def _fold(day, game, lines):
    """A regular-season game just went final: fold its lines into season totals now (game_log.py),
    so averages don't wait for stats.nba.com. Never raises into the poller."""
    if game.get('season_type') != 2 or not str(game.get('detail') or '').startswith('Final'):
        return
    try:
        from game_log import fold_espn
        from projections import norm_name
        names = _name_index()
        folded, skipped = fold_espn(day, [(names.get(norm_name(l['name'])), {**l, 'game_id': game['id']})
                                          for l in lines.values()])
        tally = _folds.setdefault(day, {'folded': 0, 'skipped': 0})
        tally['folded'] += folded
        tally['skipped'] += skipped
        if folded:
            _forget_stats()
    except Exception as e:
        print(f'daily leaders: fold {game["id"]}: {e}')


SCOREBOARD_FLIP_HOUR = 12  # Eastern: last night's games until noon, then tonight's slate


def default_day():
    """Yesterday's results until SCOREBOARD_FLIP_HOUR (Eastern), then today's slate."""
    now = datetime.now(NBA_TZ)
    return now.date() - timedelta(days=1) if now.hour < SCOREBOARD_FLIP_HOUR else now.date()


# ---------------------------------------------------------------- scoring

def _ratio(cat, line):
    """(rate, attempts) of a ratio category in one stat line."""
    spec = CATEGORY_CATALOG[cat]
    attempts = sum(coef * (line.get(stat) or 0) for stat, coef in spec['attempts'])
    if not attempts:
        return None, 0.0
    made = {'FG%': line['FGM'], 'FT%': line['FTM'], 'EFG%': line['FGM'] + 0.5 * line['FG3M'],
            'TS%': line['PTS'] / 2, 'PPS': line['PTS']}[cat]
    return made / attempts, attempts


def game_value(cat, line):
    """What one stat line puts into category `cat` (ratios: see _ratio)."""
    if cat == 'AST-TOV':
        return line['AST'] - line['TOV']
    if cat == 'NFT':
        return 2 * line['FTM'] - line['FTA']
    if cat == 'WIN%':
        return line['W']
    return line.get(cat)


def league_stats(league):
    """league_player_stats, cached SCALE_SECONDS per league and its settings."""
    from player_stats import league_player_stats
    return _cached(('stats', league.id, str(league.settings)), lambda: league_player_stats(league))


def league_scale(league):
    """{category: (mean, sd, pool rate)} for scoring one game in a category league.

    The mean is the league's scaling pool's per-game average (the same pool as player value,
    calculate_overall_scores). The SD is the SINGLE-GAME noise from the matchup model
    (CATEGORY_CATALOG `noise` / `attempt_sd`, wins as a coin flip), not the spread between players'
    season averages: a game's z then says how far it moved a week's matchup in that category, and
    one double-double or one technical doesn't read as a 3-SD season.
    Uses this season's stats once a pool has qualified, else the projection."""
    from player_stats import SCALING_POOL_FACTOR

    def build():
        stats = league_stats(league)
        n = '' if any(s.get('ELIGIBLE') for s in stats.values()) else '_proj'
        size = round(league.teams_alive * league.roster_size * SCALING_POOL_FACTOR)
        pool = sorted((s for s in stats.values() if s.get(f'ELIGIBLE{n}')),
                      key=lambda s: s.get(f'VALUE{n}') or 0, reverse=True)[:size]
        avg = lambda stat: mean((s.get(f'{stat}{n}') or 0) for s in pool) if pool else 0.0
        scale = {}
        for cat in league.categories:
            spec = CATEGORY_CATALOG[cat]
            if spec['kind'] == 'wins':
                q = avg(cat)
                scale[cat] = (q, (q * (1 - q)) ** 0.5, None)
            elif spec['kind'] == 'ratio':
                att = {id(s): sum(c * (s.get(f'{st}{n}') or 0) for st, c in spec['attempts']) for s in pool}
                total = sum(att.values())
                rate = sum((s.get(f'{cat}{n}') or 0) * att[id(s)] for s in pool) / total if total else 0.0
                scale[cat] = (0.0, spec['attempt_sd'] * (total / len(pool)) ** 0.5 if pool else 0.0, rate)
            else:
                var = sum(c * (1.0 if st is None else abs(avg(st))) for st, c in spec['noise'])
                scale[cat] = (avg(cat), var ** 0.5, None)
        return scale
    return _cached(('scale', league.id, str(league.settings)), build)


def score_line(line, league, scale):
    """(value, {category: z}). Points leagues: the league's fantasy points, no z. Category leagues:
    per category (game value - pool mean) / single-game SD, capped at +/-Z_CAP, summed. A ratio
    counts as impact, attempts x (rate - pool rate), as in player value. Wins count once final."""
    from player_stats import Z_CAP
    if league.is_points:
        return fantasy_points(line, league.point_weights), {}
    inverse = set(league.inverse_categories)
    cap = Z_CAP if len(league.categories) > 1 else float('inf')
    zs = {}
    for cat in league.categories:
        mu, sd, pool_rate = scale[cat]
        if pool_rate is not None:
            rate, attempts = _ratio(cat, line)
            value = attempts * (rate - pool_rate) if attempts else 0.0
        else:
            value = game_value(cat, line)
        if value is None or not sd:
            zs[cat] = None
            continue
        sign = -1.0 if cat in inverse else 1.0
        zs[cat] = round(max(-cap, min(cap, sign * (value - mu) / sd)), 2)
    return round(sum(z for z in zs.values() if z is not None), 2), zs


# ---------------------------------------------------------------- signals

PACE_MIN_MINUTES = 6        # no pace call on a shorter stint
PACE_THRESHOLD = 1.5        # |pace| for an arrow (see pace)
MINUTES_UP_RATIO, MINUTES_UP_MIN = 1.25, 5   # minutes flag: 25% and 5 minutes over his usual
PACE_SKIP = {'WIN%', 'DD2', 'TD3', 'PLUS_MINUS'}  # team results and thresholds don't pro-rate


def _by_name(league):
    from projections import norm_name
    return _cached(('by_name', league.id, str(league.settings)),
                   lambda: {norm_name(name): st for name, st in league_stats(league).items()})


def pace(line, base, league, scale):
    """How far ahead of his own per-minute norm a player is tonight, in SDs, or None.

    Expected so far = his projected per-game line x (minutes tonight / projected minutes), so a
    hot first quarter counts as hot. Each category is (tonight - expected) / the single-game noise
    for that many minutes (variance grows with minutes, so a short stint needs a bigger surge);
    categories are capped at +/-3 and summed / sqrt(count), about N(0,1) for an ordinary night.
    Points leagues: the same on fantasy points. Baseline: the projection (`_proj`, the only
    timeframe with minutes)."""
    usual = base.get('MIN_proj') or 0
    if line['MIN'] < PACE_MIN_MINUTES or usual < 1:
        return None
    f = line['MIN'] / usual
    get = lambda stat: abs(base.get(f'{stat}_proj') or 0)
    if league.is_points:
        expected = fantasy_points({k: base.get(f'{k}_proj') or 0 for k in league.point_weights}, league.point_weights)
        coef = CATEGORY_CATALOG['FPTS']['noise'][0][1]
        var = coef * abs(expected) * f
        return round((fantasy_points(line, league.point_weights) - expected * f) / var ** 0.5, 2) if var > 0 else None
    inverse = set(league.inverse_categories)
    zs = []
    for cat in league.categories:
        if cat in PACE_SKIP:
            continue
        spec = CATEGORY_CATALOG[cat]
        if spec['kind'] == 'ratio':
            pool_rate = scale[cat][2]
            rate, att = _ratio(cat, line)
            got = att * (rate - pool_rate) if att else 0.0
            att_usual = sum(c * get(st) for st, c in spec['attempts'])
            exp = f * att_usual * ((base.get(f'{cat}_proj') or pool_rate) - pool_rate)
            var = f * att_usual * spec['attempt_sd'] ** 2
        else:
            got = game_value(cat, line)
            exp = f * (base.get(f'{cat}_proj') or 0)
            var = f * sum(c * (1.0 if st is None else get(st)) for st, c in spec['noise'])
        if got is None or var <= 0:
            continue
        sign = -1.0 if cat in inverse else 1.0
        zs.append(max(-3.0, min(3.0, sign * (got - exp) / var ** 0.5)))
    return round(sum(zs) / len(zs) ** 0.5, 2) if zs else None


def signals(line, base, league, scale, streaks_on, preseason=False):
    """{pace, pace_signal, min_usual, minutes_up, streak, trend} for one stat line; base = his stats row."""
    from player_stats import TREND_SHOW, week_trend
    if not base:
        return {'pace': None, 'pace_signal': None, 'min_usual': None, 'minutes_up': False, 'streak': None, 'trend': None}
    p = pace(line, base, league, scale)
    usual = base.get('MIN_proj') or 0
    streak = None
    # The same read as Player Rankings' badge (player_stats.week_trend): his week-clock minutes vs his projection, in
    # FPTS a game in points leagues. The old last-10 vs season OVR gap was mostly noise (projections.md "Quick reads").
    t = week_trend(base, league.is_points) if streaks_on else None
    if t:
        diff = t['fpts'] if league.is_points and t.get('fpts') is not None else t['min']   # as PlayerTable
        streak = 'hot' if diff >= TREND_SHOW else 'cold' if diff <= -TREND_SHOW else None
    return {
        'pace': p,
        'pace_signal': None if p is None else 'up' if p >= PACE_THRESHOLD else 'down' if p <= -PACE_THRESHOLD else None,
        'min_usual': round(usual, 1) if usual else None,
        # Preseason minutes are rotations (starters sit second halves), not roles: no minutes flag.
        'minutes_up': (not preseason and bool(usual) and line['MIN'] >= usual * MINUTES_UP_RATIO
                       and line['MIN'] - usual >= MINUTES_UP_MIN),
        'streak': streak,
        'trend': t,
    }


# ---------------------------------------------------------------- the page

def _name_index():
    from projections import name_index
    return _cached(('names',), name_index)


def owners(league):
    """{NBA player id: (team abbreviation, team name, manager name)} for the league's rostered players."""
    from fantasy_database import FantasyTeam, FantasyTeamPlayer
    rows = (FantasyTeamPlayer.select(FantasyTeamPlayer.player_id, FantasyTeam.abv, FantasyTeam.name, FantasyTeam.owner_name)
            .join(FantasyTeam).where(FantasyTeam.league == league.id).tuples())
    return {pid: (abv, name, owner) for pid, abv, name, owner in rows}


def my_players_everywhere():
    """NBA player ids on my team in ANY league, so Daily Leaders highlights them whichever league is selected."""
    from leagues import list_leagues
    ids = set()
    for lg in list_leagues():
        ids |= {pid for pid, (abv, _, _) in owners(lg).items() if abv and abv == lg.my_team}
    return ids


def _result(game, abbr):
    """'W 112-108' (own score first) for a finished game."""
    me = next((t for t in game['teams'] if t['abbr'] == abbr), None)
    them = next((t for t in game['teams'] if t['abbr'] != abbr), None)
    if not me or not them or me['score'] is None or them['score'] is None:
        return None
    return f"{'W' if me['winner'] else 'L'} {me['score']}-{them['score']}"


def _opponent_abv(league, day):
    """Abbreviation of the team I face in the fantasy week containing `day`, or None."""
    weeks = league.weeks()
    week = weeks[0] if weeks else None  # before the season: the first week
    for entry in weeks:
        if entry['start'] <= day.isoformat():
            week = entry
    return (week or {}).get('opponent') or None


BOX_COLUMN_STATS = {'PTS': ('PTS',), 'REB': ('REB',), 'AST': ('AST',), 'STL': ('STL',), 'BLK': ('BLK',),
                    'FG3M': ('FG3M',), 'FG': ('FGM', 'FGA'), 'FT': ('FTM', 'FTA'), 'TOV': ('TOV',)}
TINT_MIN_MINUTES, TINT_MIN_POOL = 10, 8


def _tint_box_columns(players, weights):
    """Points leagues have no category z, so colour each box-score column by what it paid in fantasy
    points tonight against the rest of the day's rotation (lines of TINT_MIN_MINUTES+): p['z'][column]
    = (points from that column - pool mean) / pool SD, same scale as the category z tints. Columns the
    league doesn't score get no entry, so they stay plain."""
    def paid(p, stats):
        return sum((p.get(s) or 0) * weights.get(s, 0) for s in stats)
    pool = [p for p in players if (p.get('MIN') or 0) >= TINT_MIN_MINUTES]
    if len(pool) >= TINT_MIN_POOL:   # the total too: p['value_z'] colours the FPTS cell
        vals = [p['value'] for p in pool]
        mean = sum(vals) / len(vals)
        sd = (sum((v - mean) ** 2 for v in vals) / len(vals)) ** 0.5
        if sd:
            for p in players:
                p['value_z'] = round((p['value'] - mean) / sd, 2)
    for col, stats in BOX_COLUMN_STATS.items():
        if not any(weights.get(s) for s in stats) or len(pool) < TINT_MIN_POOL:
            continue
        vals = [paid(p, stats) for p in pool]
        mean = sum(vals) / len(vals)
        sd = (sum((v - mean) ** 2 for v in vals) / len(vals)) ** 0.5
        if not sd:
            continue
        for p in players:
            p['z'][col] = round(max(-3.0, min(3.0, (paid(p, stats) - mean) / sd)), 2)


def daily_leaders(league, day=None, force=False):
    from projections import norm_name
    day = day or default_day()
    s = slate(day, force=force)
    from player_stats import is_preseason, season_first_game, season_window
    scale = None if league.is_points else league_scale(league)
    names, owned, bases = _name_index(), owners(league), _by_name(league)
    from fantasy_team_helper import get_waiver_ids
    waivers = get_waiver_ids(league)   # a free row on waivers is yellow, not green
    mine_any = my_players_everywhere()
    streaks_on = not is_preseason()
    states = {t['abbr']: g for g in s['scoreboard'] for t in g['teams']}
    versus = _opponent_abv(league, day)
    players = []
    for lines in s['games'].values():
        for line in lines.values():
            value, zs = score_line(line, league, scale)
            pid = names.get(norm_name(line['name']))
            team = owned.get(pid)
            game = states.get(line['team'])
            players.append({
                **line, 'player_id': pid, 'value': value, 'z': zs, 'mine_any': pid in mine_any,
                'owner': ('mine' if team[0] == league.my_team else 'taken') if team else 'free',
                'owner_abv': team[0] if team else None, 'owner_name': team[1] if team else None,
                'owner_person': team[2] if team else None,
                'waiver_until': waivers[pid].isoformat() if not team and pid in waivers else None,
                'vs_me': bool(team and versus and team[0] == versus),
                'game_state': game['state'] if game else None,
                'game_period': game['period'] if game else None, 'game_clock': game['clock'] if game else None,
                'game_result': _result(game, line['team']) if game and game['state'] == 'post' else None,
                'on_court': line.get('ON'),
                'preseason': bool(game and game.get('preseason')),
                **signals(line, bases.get(norm_name(line['name'])), league, scale, streaks_on,
                          preseason=bool(game and game.get('preseason'))),
            })
    if league.is_points:
        _tint_box_columns(players, league.point_weights)
    players.sort(key=lambda p: p['value'], reverse=True)
    # Rostered players who sat out a finished game: listed last, no value.
    for g in s['scoreboard']:
        if g['state'] != 'post':
            continue
        for d in _dnp.get(g['id'], []):
            pid = names.get(norm_name(d['name']))
            team = owned.get(pid)
            if not team and pid not in mine_any:
                continue
            team = team or (None, None, None)
            players.append({
                **{k: 0 for k in ('MIN', 'PTS', 'REB', 'AST', 'STL', 'BLK', 'TOV', 'PF', 'FGM', 'FGA', 'FG3M',
                                  'FG3A', 'FTM', 'FTA', 'TECH', 'BLKA', 'DD2', 'TD3', 'PLUS_MINUS', 'OREB', 'DREB')},
                'espn_id': d['espn_id'], 'name': d['name'], 'team': d['team'],
                'opp': next((t['abbr'] for t in g['teams'] if t['abbr'] != d['team']), None),
                'player_id': pid, 'value': 0, 'z': {}, 'dnp': True, 'dnp_reason': d['reason'],
                'mine_any': pid in mine_any,
                'owner': 'free' if team[0] is None else 'mine' if team[0] == league.my_team else 'taken',
                'owner_abv': team[0], 'owner_name': team[1], 'owner_person': team[2], 'vs_me': bool(versus and team[0] == versus),
                'waiver_until': waivers[pid].isoformat() if team[0] is None and pid in waivers else None,
                'game_state': 'post', 'game_period': g.get('period'), 'game_clock': g.get('clock'),
                'game_result': _result(g, d['team']), 'on_court': None, 'preseason': bool(g.get('preseason')),
            })
    tonight = tonight_slate()
    if tonight:   # its own refetch time: a finished board has none, and the tiles still move
        tonight['next_refresh_at'] = _iso_due(due_at(_days[nba_today()]))
    live = any(g['state'] == 'in' for g in s['scoreboard'])
    pending = any(g['state'] != 'post' for g in s['scoreboard'])
    fetched = datetime.fromtimestamp(s['fetched']).astimezone()
    return {
        'date': day.isoformat(), 'today': nba_today().isoformat(), 'board_window': board_window(), 'tonight': tonight,
        'fetched_at': fetched.isoformat(),
        'next_refresh_at': _iso_due(due_at(s) if day in _polled_days() else (s['fetched'] + REFRESH_SECONDS if pending else None)),
        'refresh_seconds': REFRESH_SECONDS, 'live': live, 'espn_calls_today': _calls.get(nba_today(), 0),
        'games': s['scoreboard'], 'players': players,
        'scoring': 'points' if league.is_points else 'categories',
        'preseason': any(g.get('preseason') for g in s['scoreboard']),
        'season_start': (lambda d: d.isoformat() if d else None)(season_first_game()),
        'season_range': [d.isoformat() for d in season_window() or ()] or None,
        'stats_refresh': __import__('nightly_stats').status().get(day.isoformat()),
        'espn_folded': _folds.get(day),
    }
