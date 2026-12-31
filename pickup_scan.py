"""Free agent form scan: who on the wire is playing well now, why, and until when (read-only, all from the local database).

python pickup_scan.py [league]
python pickup_scan.py [league] --player "<name>" [--player "<name>"] [--without "<teammate>"]

Free agents ranked by the mean of their last-3 and last-5 FPTS a game (the league's point weights), my weakest roster
spots on the same numbers, then the top few game by game, with the 20+ minute teammates who missed those games and
ESPN's return dates. Points leagues only.

--player: the same numbers and game lines for the named players (any roster or free) instead of the scan. --without:
their games for the teammate's team split by whether he played; the spell comes from the game lines, its open end from his team now."""
import argparse
import sys
from collections import defaultdict
from statistics import mean
from types import SimpleNamespace

from claim_planner import keep_values
from daily_leaders import nba_today
from fantasy_database import GameLine, Player
from fantasy_team_helper import get_available_players, get_current_fantasy_week_dates, get_waiver_dates
from game_log import season_label
from injury_reports import latest
from leagues import fantasy_points, get_league
from lineup_optimizer import _active_roster, _injury_statuses
from player_card import _line, _teams
from player_stats import league_player_stats
from projections import norm_name

FREE, MINE, DETAIL = 15, 6, 5   # free agents listed, my weakest listed, free agents shown game by game
GAMES = 5                       # games shown for each of those
ROLE_MIN = 20                   # season minutes a game that make a missing teammate worth naming


def find_player(query):
    """The one player the typed name means: the full name, else whole words of it ('Ayton' is not 'Payton'), else any
    part; case and accents ignored. Exits listing the candidates when several fit, never picks one."""
    q = norm_name(query)
    named = [(norm_name(p.name), p) for p in Player.select(Player.id, Player.name, Player.team)]
    for fits in (lambda n: n == q, lambda n: set(q.split()) <= set(n.split()), lambda n: q in n):
        hits = [p for n, p in named if q and fits(n)]
        if len(hits) == 1:
            return hits[0]
        if hits:
            sys.exit(f"'{query}' is ambiguous: " + ', '.join(sorted(f"{p.name} ({p.team or 'no team'})" for p in hits)))
    sys.exit(f"No player matches '{query}'.")


def split_games(rows, other, now):
    """(his games the teammate played, his games the teammate sat), counting only games where both were on his team:
    on a day without a line, the teammate's nearest games before and after must not be for another team. With no later
    game, `now` is his team today: a trade ends his spell there, and a man out all season still counts as sitting."""
    played = {r.game_date: r.team for r in other}
    with_, without = [], []
    for r in rows:
        if r.game_date in played:
            if played[r.game_date] == r.team:
                with_.append(r)
            continue
        before = max((d for d in played if d < r.game_date), default=None)
        after = min((d for d in played if d > r.game_date), default=None)
        if {played[before] if before else r.team, played[after] if after else now} == {r.team}:
            without.append(r)
    return with_, without


def main(league=None, names=(), without=None):
    wanted = [find_player(n) for n in names]
    other = find_player(without) if without else None
    lg = get_league(league)
    if not lg.is_points:
        print(f'{lg.name}: category league, no point weights to score a game with.')
        return
    stats = league_player_stats(lg)
    log, teams = defaultdict(list), defaultdict(set)   # player id -> his games, newest first; team -> ids who played for it
    for r in GameLine.select().where(GameLine.season == season_label()).order_by(GameLine.game_date.desc()):
        log[r.player_id].append(r)
        teams[r.team].add(r.player_id)

    def games(name):
        return log.get(stats[name].get('NBA_ID'), []) if name in stats else []

    def mpg(rows):
        return mean(r.min or 0 for r in rows)

    def form(name):
        return (stats[name]['FPTS_3'] + stats[name]['FPTS_5']) / 2

    notes = []
    week = SimpleNamespace(week_start=get_current_fantasy_week_dates(lg)[0], stats=stats)   # what keep_values reads of a Week

    def table(title, names, claim):
        print(f"\n{title:<38}{'FPTS L3':>8}{'L5':>6}{'season':>8}{'MIN L3':>9}{'L5':>6}{'season':>8}{'keep':>7}{'last':>8}{claim:>8}")
        for p in names:
            s, g = stats[p], games(p)
            who = p[:20] + (f' ({tags[p]})' if p in tags else '')
            kept = f'{keep[p]:.0f}' if p in keep else '-'
            day = (f'{waivers[p]:%m-%d}' if p in waivers else 'now') if claim else ''
            print(f"{who:<26}{','.join(s['Positions']):<12}{s['FPTS_3']:8.1f}{s['FPTS_5']:6.1f}{s['FPTS']:8.1f}"
                  f"{mpg(g[:3]):9.1f}{mpg(g[:5]):6.1f}{mpg(g):8.1f}{kept:>7}{f'{g[0].game_date:%m-%d}':>8}{day:>8}")

    players = {p.id: p for p in Player.select(Player.id, Player.name, Player.team, Player.injury_status)}
    reports, abv_of = latest(), _teams()[1]

    def why_out(pid, team):
        """Where a missing teammate is now: another team, ESPN's report, else Yahoo's tag."""
        p, rep = players[pid], reports.get(pid)
        if abv_of.get(p.team) != team:
            return f"now {abv_of.get(p.team) or 'without a team'}"
        if rep:
            back = f", back {rep['return_date']:%m-%d}" if rep['return_date'] else ', no return date'
            return rep['status'] + back + (f" ({rep['injury_type']})" if rep['injury_type'] else '')
        return f'Yahoo {p.injury_status}, not on the ESPN report' if p.injury_status else 'not on the injury report'

    def detail(name, rows):
        print(f"\n{name}\n{'':<13}{'MIN':>5}{'FPTS':>7}{'PTS':>5}{'REB':>5}{'AST':>5}{'STL':>5}{'BLK':>5}{'3PM':>5}{'TOV':>5}{'FG':>7}{'FT':>7}")
        for r in rows:
            print(f"  {r.game_date:%m-%d} {r.team:<5}{r.min or 0:5}{fantasy_points(_line(r), lg.point_weights):7.1f}{r.pts:5}{r.reb:5}{r.ast:5}"
                  f"{r.stl:5}{r.blk:5}{r.fg3m:5}{r.tov:5}{f'{r.fgm}/{r.fga}':>7}{f'{r.ftm}/{r.fta}':>7}")
        for team in dict.fromkeys(r.team for r in rows):
            for pid in sorted(teams[team], key=lambda i: -mpg(log[i])):
                played = {r.game_date for r in log[pid]}
                joined = min(r.game_date for r in log[pid] if r.team == team)
                came = any(r.team != team and r.game_date < joined for r in log[pid])   # traded in: earlier games are not missed ones
                missed = [r.game_date for r in rows if r.team == team and r.game_date not in played and not (came and r.game_date < joined)]
                if missed and mpg(log[pid]) >= ROLE_MIN:
                    print(f"  without {players[pid].name} ({mpg(log[pid]):.0f} min): {' '.join(f'{d:%m-%d}' for d in missed)}; {why_out(pid, team)}")

    def side(label, rows):
        if not rows:
            print(f"  {label:<28}  0 games")
            return
        fgm, fga, ftm, fta = (sum(getattr(r, c) for r in rows) for c in ('fgm', 'fga', 'ftm', 'fta'))
        n = len(rows)
        print(f"  {label:<28}{n:3} game{'' if n == 1 else 's'}  MIN {mpg(rows):4.1f}"
              f"  FPTS {mean(fantasy_points(_line(r), lg.point_weights) for r in rows):4.1f}"
              f"  FG {fgm / n:.1f}/{fga / n:.1f} {f'{fgm / fga:.0%}' if fga else '-'}"
              f"  3PM {mean(r.fg3m for r in rows):.1f}  FT {ftm / n:.1f}/{fta / n:.1f} {f'{ftm / fta:.0%}' if fta else '-'}")

    if not wanted:
        free = sorted(filter(games, get_available_players(lg, stats)), key=form, reverse=True)[:FREE]
        mine = sorted(filter(games, _active_roster(lg)[0]), key=form)[:MINE]
        listed = free + mine
    else:
        listed = [p.name for p in wanted if stats.get(p.name, {}).get('NBA_ID') == p.id and p.id in log]
    keep = keep_values(lg, week, '_projected', listed, notes)
    waivers, tags = get_waiver_dates(lg), _injury_statuses(listed)

    print(f'{lg.name}, {nba_today()}')
    if not wanted:
        table('Free agents', free, 'claim')
        table('My weakest', mine, '')
    elif listed:
        table('Players', listed, '')
    for n in notes:
        print('!', n)

    if not wanted:
        for name in free[:DETAIL]:
            detail(name, games(name)[:GAMES])
    for p in wanted:
        rows = log.get(p.id, [])
        if not rows:
            print(f"\n{p.name}: no games this season")
            continue
        detail(p.name, rows[:GAMES])
        if other:
            with_, sat = split_games(rows, log.get(other.id, []), abv_of.get(other.team))
            if not with_ and not sat:
                print(f"  no games as {other.name}'s teammate this season")
                continue
            side(f'with {other.name}', with_)
            side(f'without {other.name}', sat)


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description='Free agent form scan, or a named player lookup (read-only).')
    ap.add_argument('league', nargs='?')
    ap.add_argument('--player', action='append', default=[], help='repeatable; full or partial name')
    ap.add_argument('--without', help='split their games by whether this teammate played')
    a = ap.parse_args()
    if a.without and not a.player:
        ap.error('--without needs --player')
    main(a.league, a.player, a.without)
