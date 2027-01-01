"""Phone pushes that can't wait: today's lineup leaving points on the bench (Yahoo daily-lineup leagues), and the
weekly pickup reset about to open (one-pickup leagues, `rush`).

Courtside weeks 1-5 (2026-10-20..11-21) lost ~214 FPTS to players benched with a game while a slot they fit sat empty or
held a player with no game, and ~157 FPTS scored from IL (owner asked for this push 2026-11-22). Two findings, each only
for a player whose game has not tipped and tips within `--lead` minutes:

- **gap**: more of today's playing players fit the starting slots than Yahoo has started (a bipartite matching on
  Yahoo's eligibility; locked players stay where they are). Names the benched players the fuller lineup starts.
- **il**: a player in IL / IL+ with a game today and no O / INJ tag (healthy or Q / GTD: he may play, and a healthy
  one in IL also blocks adds).

`rush`: in the 30 minutes before a one-pickup league's claim resets, one push with each claim card's pick and backup, and who to drop.

A finding is pushed once per day (state in `.cache/lineup_alert.json`); a new finding later in the day pushes again.
Dry run unless --apply (prints what it would push). Run every 15-30 min by the "Fantasy Lineup Alert" task
(`ops/windows/install-lineup-alert-task.ps1`).

    python lineup_alert.py [--league <id>] [--lead 90] [--apply] [--log ops/windows/logs/lineup_alert.log]
"""
import argparse
import json
import os
import sys
from datetime import date, datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, '.cache', 'lineup_alert.json')
OUT_TAGS = {'O', 'INJ', 'OFS', 'NA', 'SUSP'}          # Yahoo tags that mean he will not play
BENCH = {'BN', 'IL', 'IL+', 'NA', ''}
LEAD_MIN = 90


def nickname(team_full):
    """'Milwaukee Bucks' -> 'bucks', 'Portland Trail Blazers' -> 'blazers': unique per NBA team, same on Yahoo and ESPN."""
    return (team_full or '').strip().split(' ')[-1].lower()


def yahoo_day(lg, day):
    """[{name, slot, status, elig, team}] of my Yahoo roster on `day`."""
    import pull_yahoo as py
    from fantasy_team_helper import get_team_by_abv
    team = get_team_by_abv(lg, lg.my_team)
    root = py.fetch(f'team/nba.l.{lg.platform_league_id}.t.{team.platform_team_id}/roster;date={day.isoformat()}')
    return [{'name': py._text(p, 'y:name/y:full'), 'slot': py._text(p, 'y:selected_position/y:position'),
             'status': py._text(p, 'y:status'), 'team': py._text(p, 'y:editorial_team_full_name'),
             'elig': [e.text for e in p.findall('y:eligible_positions/y:position', py.NS)]}
            for p in root.iter(f"{{{py.NS['y']}}}player")]


def games_by_team(board):
    """{nickname: (start datetime UTC or None, state)} from ESPN's scoreboard."""
    out = {}
    for g in board:
        start = datetime.fromisoformat(g['start'].replace('Z', '+00:00')) if g.get('start') else None
        for t in g['teams']:
            out[nickname(t.get('name'))] = (start, g['state'])
    return out


def _match(players, slots):
    """Max-cardinality assignment of players (each {elig}) to slots (a list, repeats allowed): [(player index, slot index)].
    Kuhn's augmenting paths; 13 x 9 is tiny."""
    owner = [None] * len(slots)

    def try_(i, seen):
        for j, s in enumerate(slots):
            if s in players[i]['elig'] and j not in seen:
                seen.add(j)
                if owner[j] is None or try_(owner[j], seen):
                    owner[j] = i
                    return True
        return False
    # today's starters claim slots first (an augmenting path never unseats a matched player, so every bench player
    # matched after them adds a start), then the bench by projection
    order = sorted(range(len(players)), key=lambda i: (players[i]['slot'] in BENCH, -players[i].get('rank', 0)))
    for i in order:
        try_(i, set())
    return [(i, j) for j, i in enumerate(owner) if i is not None]


def findings(roster, games, slots, now, lead_min=LEAD_MIN, fpts=None):
    """{'gap': [...], 'il': [...], 'open': n} for one day. roster: yahoo_day rows; games: games_by_team; slots: the league's
    starting slots in Yahoo's names (PG .. C, Util); now: aware datetime; fpts {name: FPTS/g} orders who fills a gap."""
    fpts = fpts or {}

    def game(p):
        return games.get(nickname(p['team']))

    def plays(p):
        return game(p) is not None and p['status'] not in OUT_TAGS

    def locked(p):
        g = game(p)
        return g is not None and (g[1] != 'pre' or (g[0] is not None and g[0] <= now))

    def soon(p):
        g = game(p)
        return g is not None and g[1] == 'pre' and g[0] is not None and (g[0] - now).total_seconds() <= lead_min * 60

    started = [p for p in roster if p['slot'] not in BENCH]
    live_now = [p for p in started if plays(p)]
    # who can be in the lineup: locked starters stay, locked bench can't come in, IL players are their own finding
    pool = [p for p in roster if plays(p) and p['slot'] not in ('IL', 'IL+', 'NA') and (p['slot'] not in BENCH or not locked(p))]
    fixed = [p for p in started if locked(p)]
    free_slots = list(slots)
    for p in fixed:
        if p['slot'] in free_slots:
            free_slots.remove(p['slot'])
    rest = [dict(p, rank=fpts.get(p['name'], 0.0)) for p in pool if p not in fixed]
    best = _match(rest, free_slots)
    # starts gained = matched now - unlocked starters already playing (a locked starter, playing or OUT, keeps his slot)
    opened = len(best) - sum(1 for p in live_now if not locked(p))
    gap = [rest[i] for i, _ in best if rest[i]['slot'] in BENCH and soon(rest[i])] if opened > 0 else []
    il = [p for p in roster if p['slot'] in ('IL', 'IL+') and plays(p) and not locked(p) and soon(p)]
    return {'gap': gap, 'il': il, 'open': max(opened, 0)}


def _tip(p, games, now):
    import pharos
    start = games[nickname(p['team'])][0]
    return 'in ' + pharos.span((start - now).total_seconds())


def message(found, games, now):
    """(title, body) per Pharos's push rules, or None."""
    parts = []
    for p in found['il']:
        tag = f", {p['status']}" if p['status'] else ''
        parts.append(f"{p['name']} in IL{tag}, tips {_tip(p, games, now)}")
    for p in found['gap']:
        parts.append(f"{p['name']} on the bench, tips {_tip(p, games, now)}")
    if not parts:
        return None
    if found['gap'] and found['il']:
        title = 'Lineup gaps tonight'
    elif found['gap']:
        title = f"{found['open']} lineup slot{'s' if found['open'] != 1 else ''} open"
    else:
        title = 'Playing from IL tonight'
    return title, ' · '.join(parts)


RUSH_LEAD_MIN = 30   # the task runs every 15 min


def rush_targets(leagues_, now, lead_min=RUSH_LEAD_MIN):
    """[(league, week start, reset)] for the one-pickup leagues whose weekly claim opens within `lead_min`."""
    from matchup_view import claim_reset
    out = []
    for lg in leagues_:
        for w in lg.weeks() if lg.my_team else []:
            start = date.fromisoformat(w['start'])
            at = claim_reset(lg, start) if start.weekday() == 0 else None
            if at and timedelta(0) < at - now <= timedelta(minutes=lead_min):
                out.append((lg, w['start'], at))
    return out


def rush_picks(card, planned):
    """[(add, drop)]: the claim card's pick and backup among the players who are free agents at the reset (one still on waivers takes a
    bid, not a grab). Only the stage plan's own first pick may leave the week's chance flat: any other pick that doesn't
    raise it isn't on the page, so it isn't pushed."""
    every = card.get('claims') or []
    claims = [c for c in every if not c.get('on_waivers')]
    if not claims or not (planned and claims[0] is every[0] or claims[0]['drops'][0]['win_chance'] > card['win_chance'] + 0.001):
        return []
    return [(c['add'], c['drops'][0]['drop']) for c in claims[:2]]


def rush_text(picks):
    """'A, else B, drop X', or each with his own drop when they differ. No drop = an open spot."""
    drops = {drop for _, drop in picks}
    if len(drops) == 1:
        return ', else '.join(add for add, _ in picks) + ''.join(f', drop {d}' for d in drops if d)
    return ', else '.join(add + (f' (drop {drop})' if drop else '') for add, drop in picks)


def _claim_card(lg, week_start):
    """(card, is the stage plan's) the Matchup page shows for that week, from the running app."""
    import requests

    def get(path, **params):
        return requests.get(f'http://127.0.0.1:5001/api{path}', params=params, headers={'X-League': lg.id}, timeout=200)
    if lg.capabilities().get('guillotine'):
        r = get('/stage-plan')
        if r.status_code != 422:   # no stage in play: the page falls back to the ranking, so does this
            r.raise_for_status()
            card = (r.json().get('cards') or {}).get(week_start)
            if card:
                return card, True
    r = get('/pickups', week_start=week_start)
    r.raise_for_status()
    return r.json().get('claims') or {}, False


def rush(leagues_, apply, log, now=None):
    """Just before a weekly reset, one push naming each one-pickup league's pick and backup, and the drop."""
    from fantasy_team_helper import get_all_my_team_players
    from matchup_view import bid_hold
    now = now or datetime.now(timezone.utc)
    due = rush_targets(leagues_, now)
    if not due:
        return
    key = f'rush|{min(at for _, _, at in due).date()}'
    state = _load_state()
    if key in state:
        return
    parts = []
    for lg, week_start, _ in due:
        try:
            if bid_hold(lg, date.fromisoformat(week_start)):
                if get_all_my_team_players(lg):   # not a cut team
                    parts.append(f'{lg.name}: hold for the 3 pm bids')
                continue
            picks = rush_picks(*_claim_card(lg, week_start))
        except Exception as e:   # one league (cut team, no roster) must not silence the others
            log(f'{lg.id}: rush: {e}')
            continue
        if picks:
            parts.append(f'{lg.name}: {rush_text(picks)}')
    if not parts:
        return
    import pharos
    title = f"Pickups reset in {pharos.span((min(at for _, _, at in due) - now).total_seconds())}"
    body = ' · '.join(parts)
    if not apply:
        log(f'would push [{title}] {body}')
        return
    status, _ = pharos.send(title, body, source='fantasy', channel='digest')
    log(f'pushed [{title}] {body} -> {status}')
    if status in ('sent', 'muted', 'dry_run'):
        _save_state(dict(state, **{key: []}))


def _save_state(state):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    with open(STATE, 'w', encoding='utf-8') as f:
        json.dump(state, f)


def _load_state():
    try:
        with open(STATE, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def run(lg, apply, lead_min, log):
    import daily_leaders
    now = datetime.now(timezone.utc)
    day = daily_leaders.nba_today()
    games = games_by_team(daily_leaders._scoreboard(day))
    if not games:
        log(f'{lg.id}: no NBA games {day}')
        return
    if not any(st == 'pre' and t is not None and now < t and (t - now).total_seconds() <= lead_min * 60
               for t, st in games.values()):
        return   # nothing tips within the lead: no Yahoo call, no log line (runs every 15 min)
    slots = ['Util' if s == 'UTIL' else s for s in lg.slots]
    roster = yahoo_day(lg, day)
    fpts = {}
    try:
        import lineup_optimizer as lo
        from fantasy_team_helper import get_current_fantasy_week_dates
        ws, we, _ = get_current_fantasy_week_dates(lg)
        stats = lo.Week(lg, ws, we).stats if ws else {}
        fpts = {p['name']: float((stats.get(p['name']) or {}).get('FPTS_projected') or 0) for p in roster}
    except Exception as e:   # ordering only: a gap is still found without it
        log(f'{lg.id}: no projections for ordering ({e})')
    found = findings(roster, games, slots, now, lead_min, fpts)
    msg = message(found, games, now)
    if msg is None:
        log(f'{lg.id}: lineup ok ({len(roster)} players, {sum(1 for p in roster if games.get(nickname(p["team"])))} with games)')
        return
    state = _load_state()
    key = f'{lg.id}|{day}'
    sent = set(state.get(key, []))
    new = {f"{k}:{p['name']}" for k in ('gap', 'il') for p in found[k]} - sent
    if not new:
        log(f'{lg.id}: already pushed: {msg[1]}')
        return
    if not apply:
        log(f'{lg.id}: would push [{msg[0]}] {msg[1]}')
        return
    import pharos
    status, body = pharos.send(msg[0], msg[1], source='fantasy', channel='digest')
    log(f'{lg.id}: pushed [{msg[0]}] {msg[1]} -> {status}')
    if status in ('sent', 'muted', 'dry_run'):
        state = {k: v for k, v in state.items() if k.split('|')[-1] >= str(day)}   # keep today only
        state[key] = sorted(sent | new)
        _save_state(state)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--league', help='league id (default: every Yahoo league with daily lineups and my team set)')
    ap.add_argument('--lead', type=int, default=LEAD_MIN, help='minutes before a tip to start flagging (default 90)')
    ap.add_argument('--apply', action='store_true', help='send the push (default: print it)')
    ap.add_argument('--log', help='append output to this file and touch <log>.ok after a clean run')
    args = ap.parse_args()
    sys.path.insert(0, HERE)
    import leagues

    def log(line):
        line = f'{datetime.now():%Y-%m-%d %H:%M} {line}'
        print(line)
        if args.log:
            with open(args.log, 'a', encoding='utf-8') as f:
                f.write(line + '\n')
    targets = [leagues.get_league(args.league)] if args.league else leagues.list_leagues()
    ok = True
    for lg in targets:
        if lg is None or lg.missing('lineup_alert') or not lg.my_team \
                or not lg.platform_league_id:
            continue
        try:
            run(lg, args.apply, args.lead, log)
        except (Exception, SystemExit) as e:   # pull_yahoo raises SystemExit on a login error
            ok = False
            log(f'{lg.id}: failed: {e}')
    try:
        rush(targets, args.apply, log)
    except (Exception, SystemExit) as e:
        ok = False
        log(f'rush: failed: {e}')
    if args.log and ok:
        with open(args.log + '.ok', 'w'):
            pass


if __name__ == '__main__':
    main()
