"""Role alert: a Pharos push when an absence raises (or is about to raise) a free agent's minutes and he now projects as a starter, or a
free agent who scores like one is coming back from a long absence.

The return push (owner 2026-12-25: Donte DiVincenzo came back free and nothing said so): a free agent who missed
MISSED_MIN+ team games, scores BAR x the starter line when healthy, and is questionable / probable on ESPN for a game
by tomorrow (or has just played). It goes before the role push and has its own cooldown, no one-a-day cap.

Year-round (owner 2026-12-23: "if an injury is reported and someone's minutes uptick and is projected to score a
decent amount we can alert", the amount set by how often it fires). Points leagues with daily lineups. A player is
flagged when all of these hold after a game night:

- he is free in the league and not himself out;
- his minutes in the last WINDOW games are JUMP+ above his earlier games for that team;
- a teammate who played CAUSE_MIN+ minutes missed all of those games, is newly gone (played within MAX_MISSED games
  before them) and has left the team, or is listed Out (ESPN / Yahoo) and likely to sit the next game too;
- at the minutes such jumps keep (KEEP) his projected FPTS/g reaches BAR x the league's
  last-starter line (the projection of the player ranked teams x starting slots).

The early push (owner 2027-01-01): the same news before the first game without the teammate. A regular who played his
team's last game is listed Out past the next one, and role_minutes' minutes without him put a free agent at the same bar.

One role or early push at most per day, TOP names, never the same player twice within COOLDOWN days (.cache/role_alert.json).
BAR and the frequency it gives were replayed on past seasons: .claude/docs/role-alert.md. Dry run unless --apply.
Run hourly by the "Fantasy Role Alert" task (ops/windows/install-role-alert-task.ps1).

    python role_alert.py [--league <id>] [--apply] [--log ops/windows/logs/role_alert.log]
"""
import argparse
import json
import os
import sys
from datetime import date, datetime, timedelta

import pandas as pd

import injury_reports

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, '.cache', 'role_alert.json')
KEEP = 0.45         # share of a one-game jump he keeps over his next games (measured, role-alert.md)
WINDOW = 1          # games of raised minutes needed (rivals claim within days: waiting for more is late)
JUMP = 8.0          # minutes above his earlier games
CAUSE_MIN = 22.0    # the absent teammate's recent minutes
MAX_MISSED = 3      # the absence is new: he played one of the team's last this-many games before the window
BAR = 0.95          # x the last-starter line: just under 2 pushes a week (role-alert.md)
GAIN = 2.0          # early push: minutes the model gives him because that teammate sits (role-alert.md)
MISSED_MIN = 5      # team games missed in a row that make a return news (about one return push a fortnight)
FULL_GAMES = 10     # games this season before the absence that stand for "healthy"; else last season's 20+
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


def returns(lines, today, teams, reports, free, full, line, bar=BAR, missed_min=MISSED_MIN, recent=1):
    """Free agents coming back from a long absence. Pure.

    lines as openings', up to `today`. teams: {player_id: team now}. reports: {player_id: ESPN row}. full:
    {player_id: FPTS/g healthy}. 'due' = ESPN has him game-time for a game by tomorrow (before he plays), 'back' = he
    has played again in the last `recent` days. [{player_id, kind, full, missed, min | listed + date}], best first."""
    team_dates = {t: sorted(g.date.unique()) for t, g in lines.groupby('team')}
    games = {pid: dict(zip(g.date, g['min'])) for pid, g in lines[lines.player_id.isin(free)].groupby('player_id')}
    out = []
    for pid in free:
        if full.get(pid, 0) < bar * line:
            continue
        mine = sorted(games.get(pid, {}))
        dates = team_dates.get(teams.get(pid), [])
        # the team games he sat out right before `day`
        sat = lambda day: sum(max((d for d in mine if d < day), default=date.min) < d < day for d in dates)  # noqa: E731
        new = [d for d in mine if (today - d).days <= recent]
        missed = next((n for n in (sat(d) for d in new) if n >= missed_min), 0) if new else sat(today + timedelta(days=1))
        if missed < missed_min:
            continue
        found = {'player_id': int(pid), 'full': round(float(full[pid]), 1), 'missed': int(missed)}
        if new:
            out.append({**found, 'kind': 'back', 'min': float(games[pid][new[-1]])})
            continue
        r = reports.get(pid) or {}
        back, word = r.get('return_date'), injury_reports.gtd_word(r)
        if r.get('fantasy_status') != 'GTD' or not back or not 0 <= (back - today).days <= 1 or word == 'doubtful':
            continue
        # no word in the note = mostly still sits (13 of 48 played, 2026-27 to Dec 25): quote ESPN's date, claim nothing more
        out.append({**found, 'kind': 'due', 'date': back, 'listed': word or 'ESPN date'})
    return sorted(out, key=lambda x: -x['full'])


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
        mins = f"{f['recent']:.0f}" if 'recent' in f else f"~{f['exp_min']:.0f}"
        return f"~{f['exp_fpts']:.0f} pts, {mins} min without {who}{gone}"
    if len(sent) == 1:
        return f'{name} stepping up', one(sent[0])
    return (f'{name} + {len(sent) - 1} stepping up',
            ' · '.join(f"{names.get(f['player_id'], f['player_id'])} {one(f)}" for f in sent))


def early_message(sent, names):
    """(title, body) for early(), the role push's shape; the minutes are the model's, so they read as expected."""
    title, body = message(sent, names)
    return title.replace('stepping up', 'could step up'), body


def return_message(sent, names):
    """(title, body) for returns(), the role push's shape: the name heads it, the numbers follow."""
    name = names.get(sent[0]['player_id'], sent[0]['player_id'])

    def one(f):
        news = (f"{f['listed']} {f['date']:%b} {f['date'].day}" if f['kind'] == 'due'
                else f"played {f['min']:.0f} min")
        return f"~{f['full']:.0f} pts healthy, {news} after {f['missed']} games out"
    verb = 'coming back' if sent[0]['kind'] == 'due' else 'is back'
    if len(sent) == 1:
        return f'{name} {verb}', one(sent[0])
    return (f'{name} + {len(sent) - 1} coming back',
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


def _league(lg, rostered=None):
    """(stats, {id: Player}, {name: id}, rostered names, last-starter line), None when the league can't be judged."""
    from fantasy_database import FantasyTeamPlayer, Player
    from fantasy_team_helper import league_team_ids
    from player_stats import league_player_stats

    stats = league_player_stats(lg)
    players = {p.id: p for p in Player.select()}
    by_name = {p.name: p.id for p in players.values()}
    teams = league_team_ids(lg)
    if rostered is None:
        rostered = {r.player_name for r in FantasyTeamPlayer.select().where(FantasyTeamPlayer.fantasy_team_id.in_(teams))}
    if not rostered:   # an unsynced or undrafted league would read everyone as free
        return None
    projected = [s['FPTS_projected'] for s in stats.values() if s.get('FPTS_projected')]
    n = len(teams) * len(lg.slots)
    if len(projected) < n:
        return None
    return stats, players, by_name, rostered, sorted(projected, reverse=True)[n - 1]


def _rates(stats, by_name):
    """{player_id: projected FPTS per minute}."""
    return {by_name[name]: s['FPTS_projected'] / s['MIN_projected'] for name, s in stats.items()
            if name in by_name and s.get('FPTS_projected') and (s.get('MIN_projected') or 0) >= 4}


def coming_back(lg, today, rostered=None, recent=1):
    """(returns() for this league today, {player_id: name}). Runs on days without games too."""
    from fantasy_database import GameLine, PlayerSeason
    from leagues import fantasy_points
    from player_card import _line
    from projections import season_label
    import role_minutes

    known = _league(lg, rostered)
    if known is None:
        return [], {}
    stats, players, by_name, rostered, line = known
    model = role_minutes.season(today)
    if model is None:
        raise RuntimeError('role_minutes model unavailable: cannot tell which team he is on')
    season = season_label(today)
    prev = f'{int(season[:4]) - 1}-{season[2:4]}'
    free = {pid for name, pid in by_name.items() if name not in rostered}

    before = {}
    for r in GameLine.select().where(GameLine.season == season, GameLine.min > 0, GameLine.game_date < today - timedelta(days=1)):
        before.setdefault(r.player_id, []).append(fantasy_points(_line(r), lg.point_weights))
    last = {}   # last season, summed over his teams
    for r in PlayerSeason.select().where(PlayerSeason.season == prev):
        gp, tot = last.get(r.player_id, (0, 0.0))
        line_tot = {k: getattr(r, k.lower(), None) for k in lg.point_weights}
        last[r.player_id] = (gp + (r.gp or 0), tot + fantasy_points(line_tot, lg.point_weights))

    def healthy(pid):
        if len(before.get(pid, ())) >= FULL_GAMES:
            return sum(before[pid]) / len(before[pid])
        gp, tot = last.get(pid, (0, 0.0))
        return tot / gp if gp >= 20 else (stats.get(players[pid].name) or {}).get('FPTS_proj') or 0.0
    full = {pid: healthy(pid) for pid in free}
    found = returns(_lines(season, today), today, model.roster, role_minutes.context(today)['reports'], free, full, line,
                    recent=recent)
    return found, {pid: p.name for pid, p in players.items()}


def live(lg, today, rostered=None):
    """(openings for this league from the latest game nights, {player_id: name}). rostered: names, for a replay."""
    from fantasy_database import GameLine
    from fantasy_team_helper import OUT_STATUSES
    from projections import season_label
    import role_minutes

    season = season_label(today)
    recent = [r.game_date for r in (GameLine.select(GameLine.game_date).where(GameLine.season == season, GameLine.game_date <= today)
                                    .distinct().order_by(GameLine.game_date.desc()).limit(2))]
    days = [d for d in recent if (today - d).days <= 1]   # last night, plus tonight's finals: older is stale
    known = days and _league(lg, rostered)
    if not known:
        return [], {}
    stats, players, by_name, rostered, line = known
    rate = _rates(stats, by_name)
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


def early(lg, today, rostered=None, bar=BAR, gain=GAIN):
    """(free agents the minutes model lifts to the bar because a regular is newly Out, {player_id: name}), before his
    team's first game without him. Same shape as live()'s, without the minutes played ('recent')."""
    from fantasy_team_helper import OUT_STATUSES
    import role_minutes

    known = _league(lg, rostered)
    if known is None:
        return [], {}
    stats, players, by_name, rostered, line = known
    model = role_minutes.season(today)
    if model is None:
        raise RuntimeError('role_minutes model unavailable: cannot tell who gains the minutes')
    ctx = role_minutes.context(today)
    rate = _rates(stats, by_name)
    free = {pid for name, pid in by_name.items() if name not in rostered and players[pid].injury_status not in OUT_STATUSES}
    done = {model.roster.get(p) for p in model.played_today}   # teams whose game today is final
    found = {}
    for q, rep in ctx['reports'].items():
        team, back = model.roster.get(q), rep.get('return_date')
        if rep.get('status') != 'Out' or not team or (model.H(q) or 0) < CAUSE_MIN:
            continue
        # he played the team's last game: once he has missed one, live() judges on real minutes
        if (q not in model.played_today if team in done else model.last_team.get(q) != team or model.streak[(team, q)]):
            continue
        ahead = [(k, d) for k, d in enumerate(model.schedule(team), 1) if d > today or team not in done]
        if not ahead or not back or back <= ahead[0][1]:   # back for that game; Out without a date: a man about to play (role-alert.md)
            continue
        k, day = ahead[0]
        sits, plays = (model.scenario(team, day, k, ctx, (role_minutes.WEEK,), {q: p}) for p in (1.0, 0.0))
        for pid, r in sits.items():
            if pid not in free or pid not in rate or pid not in plays or r['p_out'] >= 0.5:
                continue
            up = r['delta'][role_minutes.WEEK] - plays[pid]['delta'][role_minutes.WEEK]
            mins = r['exp'] * (1 - r['ramp'])
            if up < gain or rate[pid] * mins < bar * line or up <= found.get(pid, {}).get('gain', 0):
                continue
            found[pid] = {'player_id': pid, 'team': team, 'gain': up, 'exp_min': round(mins, 1), 'exp_fpts': round(rate[pid] * mins, 1),
                          'causes': [q], 'day': day, 'absence': absence(False, back, [d for _, d in ahead])}
    return sorted(found.values(), key=lambda f: -f['exp_fpts']), {pid: p.name for pid, p in players.items()}


def _send(key, found, names, words, today, apply, log, now, daily, label=''):
    """Push what is due of `found` under state[key]. daily: at most one push a day."""
    state = _load_state()
    seen = state.get(key, {})
    send, why = due(found, seen if daily else {'players': seen.get('players', {})}, today)
    if not send:
        log(f'{key}{label}: {why} ({len(found)} qualifying)')
        return
    title, body = words(send, names)
    if not apply:
        log(f'{key}{label}: would push [{title}] {body}')
        return
    if not ACTIVE_HOURS[0] <= now.hour < ACTIVE_HOURS[1]:
        log(f'{key}{label}: held for daytime: {body}')
        return
    import pharos
    status, _ = pharos.send(title, body, source='fantasy', channel='digest')
    if status in ('sent', 'muted', 'dry_run'):   # recorded before anything else can fail, or it goes out again next hour
        state[key] = record(seen, send, today)
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        with open(STATE, 'w', encoding='utf-8') as f:
            json.dump(state, f)
    log(f'{key}{label}: pushed [{title}] {body} -> {status}')


def run(lg, apply, log, now=None):
    from daily_leaders import nba_today
    now = now or datetime.now()
    today = nba_today()
    _send(f'{lg.id}:return', *coming_back(lg, today), return_message, today, apply, log, now, daily=False)
    _send(lg.id, *live(lg, today), message, today, apply, log, now, daily=True)
    _send(lg.id, *early(lg, today), early_message, today, apply, log, now, daily=True, label=' early')   # same key: one cap, one cooldown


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
