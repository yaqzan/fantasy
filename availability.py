"""Each player's own chance of playing a team game, on the scale of the flat player_stats.AVAILABILITY (0.86).

Week view (lineup_optimizer.Week, untagged players): a finished absence of GAP+ team games (an injury he is back from) counts
CLOSED_MISS of its games. Season view (season_odds: title odds and the trade board): every miss counts in full. The two differ on
purpose, each measured on its own horizon: .claude/docs/lineup-optimizer.md "Own play rate" (week); the rest of this note (season).

Season view, validated on 2025-26 (rates from Oct 21 - Dec 31
predicting Jan 1 - Apr 12 per team game, Brier, each method scaled to the same mean): flat 0.2192, own rate shrunk with
K = SHRINK_GAMES team games 0.2081 (K 10: 0.2085, 40: 0.2093). Dropping long absences (injuries) from the rate made it worse
(0.2091-0.2127): injury-prone players keep missing. A league-wide back-to-back discount is worthless (second nights 0.774 vs
other 0.779), but players who sat most second nights keep sitting them: B2B_MIN+ second nights, played at most a third, other
nights 70%+ -> later second nights 0.52 vs 0.66 other nights (7 players); everyone else 0.67 vs 0.68. LeBron 2026-27: 1 of 5.
.horizon/courtside-standings-2026-12-08/availability_fit.py re-runs the test.
"""
from collections import defaultdict
from datetime import timedelta

SHRINK_GAMES = 20     # prior weight in team games: (GP + K x mean) / (team games + K)
B2B_MIN = 4           # second nights seen before a player can be called a back-to-back rester
B2B_FACTOR = 0.79     # a rester's second-night chance vs his other nights (0.52 / 0.66, measured)
CAP = 0.99
GAP = 5               # straight missed team games that make an absence long
CLOSED_MISS = 0.15    # week view: what each game of a finished long absence counts


def team_days(season_start):
    """{NBA team name: set of game dates} from the games table (the whole season, future games too)."""
    from fantasy_database import Game
    out = defaultdict(set)
    for g in Game.select(Game.team_home, Game.team_away, Game.date).where(Game.date >= season_start):
        out[g.team_home].add(g.date)
        out[g.team_away].add(g.date)
    return out


def second_nights(days):
    """{(team, date)}: the second night of a back-to-back."""
    return {(t, d) for t, ds in days.items() for d in ds if d - timedelta(days=1) in ds}


def _counts(seen, closed_miss):
    """The weight of each game in `seen` [(day, second night, played)]: `closed_miss` inside an absence of GAP+ games he is back from."""
    out, run = [], 0
    for *_, played in seen:
        if played and run >= GAP:
            out[-run:] = [closed_miss] * run
        run = 0 if played else run + 1
        out.append(1.0)
    return out


def rates(today, base, league, closed_miss=1.0):
    """{player: (chance he plays a team game, factor on a back-to-back second night)} for everyone with a game this season.
    `closed_miss`: 1 = the season view, CLOSED_MISS = the week view.
    `base`: the weekly model's flat availability; a player's chance is base x his shrunk rate / the rostered players' rate,
    so the level stays the calibrated one and only the spread between players is added."""
    from fantasy_database import GameLine, Player, Team
    from player_stats import TEAM_DICT
    from projections import season_label
    season = season_label()
    lines = list(GameLine.select(GameLine.player_id, GameLine.game_date, GameLine.team)
                 .where((GameLine.season == season) & (GameLine.game_date < today)).order_by(GameLine.game_date).tuples())
    if not lines:
        return {}
    alias = {'PHO': 'PHX', 'BRK': 'BKN', 'CHO': 'CHA'}   # `teams` (Basketball-Reference codes) -> the game log's
    name_of = {alias.get(t.abv, t.abv): TEAM_DICT.get(t.name, t.name) for t in Team.select(Team.name, Team.abv)}
    days = team_days(lines[0][1])
    b2b = second_nights(days)
    played = defaultdict(list)
    for pid, day, team in lines:
        played[pid].append((day, name_of.get(team, team)))
    raw = {}
    for pid, g in played.items():
        got = {d for d, _ in g}
        team, j, seen = None, 0, []
        for d in sorted(x for t in {t for _, t in g} for x in days.get(t, ()) if g[0][0] <= x < today):
            while j < len(g) and g[j][0] <= d:
                team = g[j][1]
                j += 1
            if d in days.get(team, ()) and (not seen or seen[-1][0] != d):
                seen.append((d, (team, d) in b2b, d in got))
        if seen:
            raw[pid] = seen
    names = {p.id: p.name for p in Player.select(Player.id, Player.name).where(Player.id.in_(list(raw)))}
    # the flat base was calibrated on fantasy-rostered players, so the league rate it stands for is theirs (the NBA-wide
    # rate is dragged down by end-of-bench players and would push every regular to the cap)
    from fantasy_database import FantasyTeam, FantasyTeamPlayer
    rostered = {r.player_name for r in FantasyTeamPlayer.select(FantasyTeamPlayer.player_name).join(
        FantasyTeam, on=(FantasyTeamPlayer.fantasy_team_id == FantasyTeam.id)).where(FantasyTeam.league == league.id)}
    counts = {pid: _counts(s, closed_miss) for pid, s in raw.items()}
    pool = [pid for pid in raw if names.get(pid) in rostered] or list(raw)
    mean = sum(pl for pid in pool for _, _, pl in raw[pid]) / sum(sum(counts[pid]) for pid in pool)
    out = {}
    for pid, s in raw.items():
        nb = [pl for (_, b, pl), c in zip(s, counts[pid]) if b and c == 1]   # nights inside a cut absence were an injury, not rest
        nn = [pl for (_, b, pl), c in zip(s, counts[pid]) if not b and c == 1]
        rester = len(nb) >= B2B_MIN and sum(nb) <= len(nb) / 3 and nn and sum(nn) / len(nn) >= 0.7
        nights = [(pl, c) for (_, b, pl), c in zip(s, counts[pid]) if not (rester and b)]   # a rester's second nights are the factor's, not his rate's
        own = (sum(pl for pl, _ in nights) + SHRINK_GAMES * mean) / (sum(c for _, c in nights) + SHRINK_GAMES)
        if pid in names:
            out[names[pid]] = (min(CAP, base * own / mean), B2B_FACTOR if rester else 1.0)
    return out


def day_scale(players, team_of, schedule, avail, b2b, base):
    """{player: {day: factor}} on the flat `base` for player_week_games' `avail_scale`: his own chance on that day / base."""
    out = {}
    for p in players:
        if p not in avail:
            continue
        a, f = avail[p]
        team = team_of(p)
        out[p] = {d: a * (f if (team, d) in b2b else 1.0) / base for d in schedule.get(team, {})}
    return out
