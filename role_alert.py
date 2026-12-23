"""Role alert: a Pharos push when an absence raises a free agent's minutes and he now projects as a starter.

Year-round (owner 2026-12-23: "if an injury is reported and someone's minutes uptick and is projected to score a
decent amount we can alert", the amount set by how often it fires). Points leagues with daily lineups. A player is
flagged when all of these hold after a game night:

- he is free in the league and not himself out;
- his minutes in the last WINDOW games are JUMP+ above his earlier games for that team;
- a teammate who played CAUSE_MIN+ minutes missed all of those games, is newly gone (played within MAX_MISSED games
  before them) and has left the team, or is listed Out (ESPN / Yahoo) and likely to sit the next game too;
- at the minutes such jumps keep (KEEP) his projected FPTS/g reaches BAR x the league's
  last-starter line (the projection of the player ranked teams x starting slots).

One push at most per day, TOP names, never the same player twice within COOLDOWN days (.cache/role_alert.json).
BAR and the frequency it gives were replayed on past seasons: .claude/docs/role-alert.md. Dry run unless --apply.
Run hourly by the "Fantasy Role Alert" task (ops/windows/install-role-alert-task.ps1).

    python role_alert.py [--league <id>] [--apply] [--log ops/windows/logs/role_alert.log]
"""
import argparse
import json
import os
import sys
from datetime import date, datetime

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, '.cache', 'role_alert.json')
KEEP = 0.45         # share of a one-game jump he keeps over his next games (measured, role-alert.md)
WINDOW = 1          # games of raised minutes needed (rivals claim within days: waiting for more is late)
JUMP = 8.0          # minutes above his earlier games
CAUSE_MIN = 22.0    # the absent teammate's recent minutes
MAX_MISSED = 3      # the absence is new: he played one of the team's last this-many games before the window
BAR = 0.95          # x the last-starter line: just under 2 pushes a week (role-alert.md)
TOP = 3             # names in one push
COOLDOWN = 14       # days before the same player can be pushed again
ACTIVE_HOURS = (8, 23)   # local hours a push may go out


def openings(lines, day, free, rate, line, window=WINDOW, jump=JUMP, cause_min=CAUSE_MIN, max_missed=MAX_MISSED,
             bar=BAR, keep=KEEP):
    """Free agents whose role opened in a game on `day`. Pure.

    lines: DataFrame [player_id, team, date, min] of this season's played games, none after `day`.
    free: player ids that may be flagged. rate: {player_id: projected FPTS per minute}. line: last-starter FPTS/g.
    keep: share of the jump expected to last. The 3-game keep rates in role_minutes.HOLD run far too high for one game.
    [{player_id, team, recent, before, exp_min, exp_fpts, causes: [player_id, most minutes first]}], best first."""
    total = lines.groupby(['team', 'date'])['min'].transform('sum')
    lines = lines.assign(min=lines['min'].where(total <= 240, lines['min'] * 240 / total))   # overtime is not a bigger role
    out = []
    today_teams = set(lines[lines.date == day].team)
    for team, g in lines[lines.team.isin(today_teams)].groupby('team'):
        dates = sorted(g.date.unique())
        if len(dates) < window + 3:
            continue
        win, early = dates[-window:], dates[:-window]
        by = {pid: dict(zip(p.date, p['min'])) for pid, p in g.groupby('player_id')}
        causes = {}
        for pid, games in by.items():
            if any(d in games for d in win):
                continue
            recent = [games[d] for d in early[-10:] if d in games]
            if recent and any(d in games for d in early[-max_missed:]) and sum(recent) / len(recent) >= cause_min:
                causes[pid] = sum(recent) / len(recent)
        if not causes:
            continue
        for pid, games in by.items():
            if pid not in free or pid not in rate or any(d not in games for d in win):
                continue
            before = [games[d] for d in early if d in games]
            if len(before) < 3:
                continue
            was = sum(before) / len(before)
            now = sum(games[d] for d in win) / window
            if now - was < jump:
                continue
            exp_min = was + keep * (now - was)
            exp = rate[pid] * exp_min
            if exp >= bar * line:
                out.append({'player_id': int(pid), 'team': team, 'recent': round(float(now), 1), 'before': round(float(was), 1),
                            'exp_min': round(float(exp_min), 1), 'exp_fpts': round(float(exp), 1),
                            'causes': [int(q) for q in sorted(causes, key=causes.get, reverse=True)]})
    return sorted(out, key=lambda x: -x['exp_fpts'])


def still_out(left_team, listed_out, p_next):
    """Is the absent teammate really gone? Traded or waived: yes. Otherwise only if ESPN lists him Out or Yahoo tags him
    out AND he more likely than not sits the next game (p_next None = no next game). A missed game with no listing is
    rest: 62 of 67 such 22+ MPG players played the next one (2026-27, to Dec 23)."""
    return left_team or (listed_out and (p_next is None or p_next > 0.5))


def due(found, state, today):
    """(players to push now, the reason none when empty). state: {'last': ISO day of the last push,
    'players': {id: ISO day}}. One push a day, TOP players, none pushed within COOLDOWN days."""
    if state.get('last') == today.isoformat():
        return [], 'already pushed today'
    seen = state.get('players', {})
    new = [f for f in found
           if str(f['player_id']) not in seen or (today - date.fromisoformat(seen[str(f['player_id'])])).days >= COOLDOWN]
    return new[:TOP], '' if new else 'nothing new'


def record(state, sent, today):
    players = {k: v for k, v in state.get('players', {}).items() if (today - date.fromisoformat(v)).days < COOLDOWN}
    players.update({str(f['player_id']): today.isoformat() for f in sent})
    return {'last': today.isoformat(), 'players': players}


def absence(left_team, back, upcoming):
    """How long the teammate is gone, for the push. back: ESPN's return date (or the reported one over it), None if it
    gives none. upcoming: his team's game dates after the alert's game, oldest first."""
    if left_team:
        return 'left team'
    if not back:
        return ''
    if not upcoming or back > upcoming[-1]:
        return 'out for season'
    games = sum(d < back for d in upcoming)
    if not games:
        return f'may be back {upcoming[0]:%b} {upcoming[0].day}'
    return f"out until {back:%b} {back.day}, {games} game{'s' if games > 1 else ''}"


def message(sent, names):
    """(title, body), the owner's wording (2026-12-23): the name heads the push, the numbers and the absence follow."""
    name = names.get(sent[0]['player_id'], sent[0]['player_id'])
    def one(f):
        who = names.get(f['causes'][0], 'a teammate')
        gone = f" ({f['absence']})" if f.get('absence') else ''
        return f"~{f['exp_fpts']:.0f} pts, {f['recent']:.0f} min without {who}{gone}"
    if len(sent) == 1:
        return f'{name} stepping up', one(sent[0])
    return (f'{name} + {len(sent) - 1} stepping up',
            ' · '.join(f"{names.get(f['player_id'], f['player_id'])} {one(f)}" for f in sent))


def _load_state():
    try:
        with open(STATE, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _lines(season, day):
    from fantasy_database import GameLine
    q = (GameLine.select(GameLine.player_id, GameLine.team, GameLine.game_date.alias('date'), GameLine.min)
         .where(GameLine.season == season, GameLine.game_date <= day, GameLine.min > 0))
    return pd.DataFrame(list(q.dicts()), columns=['player_id', 'team', 'date', 'min'])


def live(lg, today, rostered=None):
    """(openings for this league from the latest game nights, {player_id: name}). rostered: names, for a replay."""
    from fantasy_database import FantasyTeamPlayer, GameLine, Player
    from fantasy_team_helper import OUT_STATUSES, league_team_ids
    from peewee import fn
    from player_stats import league_player_stats
    from projections import season_label
    import role_minutes

    season = season_label(today)
    recent = [r.game_date for r in (GameLine.select(GameLine.game_date).where(GameLine.season == season, GameLine.game_date <= today)
                                    .distinct().order_by(GameLine.game_date.desc()).limit(2))]
    days = [d for d in recent if (today - d).days <= 1]   # last night, plus tonight's finals: older is stale
    if not days:
        return [], {}
    stats = league_player_stats(lg)
    players = {p.id: p for p in Player.select()}
    by_name = {p.name: p.id for p in players.values()}
    teams = league_team_ids(lg)
    if rostered is None:
        rostered = {r.player_name for r in FantasyTeamPlayer.select().where(FantasyTeamPlayer.fantasy_team_id.in_(teams))}
    if not rostered:   # an unsynced or undrafted league would read everyone as free
        return [], {}
    rate, projected = {}, []
    for name, s in stats.items():
        fp, mins, pid = s.get('FPTS_projected'), s.get('MIN_projected'), by_name.get(name)
        if fp:
            projected.append(fp)
        if pid and fp and mins and mins >= 4:
            rate[pid] = fp / mins
    n = len(teams) * len(lg.slots)
    if len(projected) < n:
        return [], {}
    line = sorted(projected, reverse=True)[n - 1]
    free = {pid for name, pid in by_name.items() if name not in rostered and players[pid].injury_status not in OUT_STATUSES}
    found = {}
    for day in days:   # both, newest first: a late final must not push last night's games out of view
        for f in openings(_lines(season, day), day, free, rate, line):
            found.setdefault(f['player_id'], {**f, 'day': day})
    # a cause must be a real absence that goes on (still_out)
    model = role_minutes.season(today)
    if model is None:
        raise RuntimeError('role_minutes model unavailable: cannot tell who is still out')
    ctx = role_minutes.context(today)

    def stays_out(pid, f):
        left = model.roster.get(pid) != f['team']
        listed = (ctx['reports'].get(pid) or {}).get('status') == 'Out' or model.injury.get(pid) in OUT_STATUSES
        nxt = next((d for d in model.schedule(f['team']) if d > f['day']), None)
        return still_out(left, listed, None if left or nxt is None else model.p_out(pid, f['team'], nxt, 1, ctx))
    for f in found.values():
        f['causes'] = [q for q in f['causes'] if stays_out(q, f)]
        if f['causes']:
            q = f['causes'][0]
            f['absence'] = absence(model.roster.get(q) != f['team'], (ctx['reports'].get(q) or {}).get('return_date'),
                                   sorted(d for d in model.schedule(f['team']) if d > f['day']))
    found =sorted((f for f in found.values() if f['causes']), key=lambda f: -f['exp_fpts'])
    return found, {pid: p.name for pid, p in players.items()}


def run(lg, apply, log, now=None):
    from daily_leaders import nba_today
    now = now or datetime.now()
    today = nba_today()
    state = _load_state()
    found, names = live(lg, today)
    send, why = due(found, state.get(lg.id, {}), today)
    if not send:
        log(f'{lg.id}: {why} ({len(found)} qualifying)')
        return
    title, body = message(send, names)
    if not apply:
        log(f'{lg.id}: would push [{title}] {body}')
        return
    if not ACTIVE_HOURS[0] <= now.hour < ACTIVE_HOURS[1]:
        log(f'{lg.id}: held for daytime: {body}')
        return
    import pharos
    status, _ = pharos.send(title, body, source='fantasy', channel='digest')
    if status in ('sent', 'muted', 'dry_run'):   # recorded before anything else can fail, or it goes out again next hour
        state[lg.id] = record(state.get(lg.id, {}), send, today)
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        with open(STATE, 'w', encoding='utf-8') as f:
            json.dump(state, f)
    log(f'{lg.id}: pushed [{title}] {body} -> {status}')


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--league', help='league id (default: every points league with daily lineups and my team set)')
    ap.add_argument('--apply', action='store_true', help='send the push (default: print it)')
    ap.add_argument('--log', help='append output to this file and touch <log>.ok after a clean run')
    args = ap.parse_args()
    sys.path.insert(0, HERE)
    import leagues

    def log(msg):
        msg = f'{datetime.now():%Y-%m-%d %H:%M} {msg}'
        print(msg)
        if args.log:
            with open(args.log, 'a', encoding='utf-8') as f:
                f.write(msg + '\n')
    targets = [leagues.get_league(args.league)] if args.league else leagues.list_leagues()
    ok = True
    for lg in targets:
        if lg is None or lg.missing('lineup_alert') or not lg.is_points or not lg.my_team:
            continue
        try:
            run(lg, args.apply, log)
        except (Exception, SystemExit) as e:
            ok = False
            log(f'{lg.id}: failed: {e}')
    if args.log and ok:
        with open(args.log + '.ok', 'w'):
            pass


if __name__ == '__main__':
    main()
