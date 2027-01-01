"""
Player statistics calculation.
Builds player_stats dictionary from fantasy_database data.
"""
from bisect import bisect_left
from datetime import date, timedelta
from functools import lru_cache
from statistics import NormalDist, mean, pstdev
from peewee import fn
from fantasy_database import Player, Game
from fantasy_config import API_ATTRIBUTES
from leagues import CATEGORY_CATALOG, SLOT_TYPES, slot_reach
from role_minutes import SHOT_RATES


TIME_PERIODS = ['', '_3', '_5', '_10']
TIMEFRAMES = ['', '_3', '_5', '_10', '_projected', '_proj']  # '_proj': the blended line as is; '_projected': THE projection (see _add_projections)
PROJ_FRAMES = ('_proj', '_projected')
# The frontend's stats choices -> key suffix. 'projected' is THE projection (model + preseason + this season's games);
# an older client's 'proj' / 'pre' falls through to it (callers default to '_projected').
STAT_SUFFIXES = {'season': '', '3': '_3', '5': '_5', '10': '_10', 'projected': '_projected'}
Z_CAP = 3.0       # a category's z-score is capped at +/-Z_CAP before categories are summed
POOL_PASSES = 3   # re-rank passes that settle the pool the z-scores are measured against
# Players in that pool per roster spot. Teams reach past the top `spots` for categories and injuries
# bring in more (only ~74% of past picks were in our top 140), and summed z tracked categories won
# best at ~1.8x in 3 seasons (.claude/docs/draft-strategy.md, "10 spots"). Auction $ still price `spots`.
SCALING_POOL_FACTOR = 1.8
_NORMAL = NormalDist()
VALID_POSITIONS = ['C', 'F', 'G']
STAT_AVG_WEIGHTS = {'': 0.5, '_10': 0.5, '_5': 0.0, '_3': 0.0}
TEAM_DICT = {
    'LA Clippers': 'Los Angeles Clippers',
    'LA Lakers': 'Los Angeles Lakers',
}

PROJECTION_FADE_GAMES = 12  # a player's projection counts as this many games of his real numbers
PROJECTION_MIN_GAMES = 20   # projected games to be in the pool the projection timeframe is scaled on
# Players entering their third season (.claude/docs/projections.md, "Breakouts by NBA year"): the
# blend has under-projected them by this much per-game value on average, and 28% gained 2+ z. Shown
# as what-if prices next to the max bid; not applied to anyone's value (it failed out of sample).
SEASON_GAMES = 82
YEAR3_BIAS_Z = 0.53
BREAKOUT_Z = 2.0
# What a breakout looks like stat by stat: per-game after / before for the 286 players who gained 2+ z
# of per-game value entering year 2 or 3 (2012-13..2025-26, .claude/docs/projections.md). Minutes and
# usage rise; points, assists and threes most, rebounds and blocks least, FG% and FT% a little. A what-if
# line scales the projection by multiplier ** t, t solved so his value rises by the scenario's z.
BREAKOUT_SHAPE = {'MIN': 1.320, 'PTS': 1.524, 'REB': 1.351, 'AST': 1.516, 'STL': 1.394, 'BLK': 1.319,
                  'FG3M': 1.600, 'TOV': 1.353, 'FGM': 1.500, 'FGA': 1.430, 'FTM': 1.595, 'FTA': 1.527}
BREAKOUT_FOLLOW = {'BLKA': 'FGA', 'PF': 'MIN', 'TECH': 'MIN', 'DD2': 'PTS', 'TD3': 'PTS'}
# Points leagues score one uncapped FPTS z, so a z of category value is converted: in those year-2/3
# pairs a z of WSOP-8 per-game value came with 2.41 fantasy points a game (Yahoo weights).
FPTS_PER_Z = 2.41
PROJECTED_STATS = {'FGA': 'fga', 'FGM': 'fgm', 'FTA': 'fta', 'FTM': 'ftm', 'FG3M': 'fg3m', 'PTS': 'pts', 'AST': 'ast',
                   'REB': 'reb', 'STL': 'stl', 'BLK': 'blk', 'TOV': 'tov', 'BLKA': 'blka', 'DD2': 'dd2', 'TD3': 'td3',
                   'PF': 'pf', 'TECH': 'tech'}


def season_first_game(today=None):
    """Date of the first regular-season game of the season being played or next up, or None."""
    today = today or date.today()
    season_start = date(today.year if today.month >= 7 else today.year - 1, 7, 1)
    return Game.select(fn.MIN(Game.date)).where(Game.date >= season_start).scalar()


PRESEASON_DAYS, POSTSEASON_DAYS = 30, 70  # around the stored regular-season schedule


def season_window(today=None):
    """(first, last) dates a Daily Leaders calendar may pick: the stored regular season widened by
    the preseason before it and the play-in/playoffs after it. None when no schedule is stored."""
    today = today or date.today()
    first = season_first_game(today)
    if first is None:
        return None
    last = Game.select(fn.MAX(Game.date)).where(Game.date >= first).scalar() or first
    return first - timedelta(days=PRESEASON_DAYS), last + timedelta(days=POSTSEASON_DAYS)


DRAFT_LEAD_DAYS = 30


def draft_window(today=None):
    """Draft season (owner, 2026-12-08): drafts run from 30 days before opening day to the day before it, so draft mode
    and the Draft tab exist only then. Opening day is the stored NBA schedule's first game: until next season's schedule
    is pulled (pull_api_data.py --season), the window is unknown and closed."""
    today = today or date.today()
    first = season_first_game(today)
    if first is None:
        return {'open': False, 'opens': None, 'season_start': None}
    opens = first - timedelta(days=DRAFT_LEAD_DAYS)
    return {'open': opens <= today < first, 'opens': opens.isoformat(), 'season_start': first.isoformat()}


def is_preseason(today=None):
    """True from July 1 until the NBA season's first regular-season game (stored schedule): the
    players table still holds last season's stats."""
    today = today or date.today()
    first = season_first_game(today)
    return first is not None and today < first


def default_stat_type(league):
    """The stats choice a league opens on, and what an API call without one uses: the projection ('projected'),
    which is the model moved by preseason games and then by real ones, so it is right from before the season on.
    Last season's averages until this season has a projection."""
    from fantasy_database import GameLine, PlayerProjection
    from projections import season_label
    season = season_label()
    if GameLine.select().where(GameLine.season == season).exists():
        return 'projected'
    return 'projected' if PlayerProjection.select().where(PlayerProjection.season == season).exists() else 'season'


def nba_positions(player):
    """NBA's positions for a player: ('G', 'F') from "G-F", else his primary one."""
    return tuple(p for p in (player.positions or player.pos or '').split('-') if p)


def _ratios(stats, n):
    """Ratio and derived categories from a timeframe's per-game components."""
    fga, fta = stats[f'FGA{n}'], stats[f'FTA{n}']
    stats[f'AST-TOV{n}'] = stats[f'AST{n}'] - stats[f'TOV{n}']
    stats[f'PPS{n}'] = stats[f'PTS{n}'] / fga if fga else 0
    stats[f'NFT{n}'] = 2 * stats[f'FTM{n}'] - fta
    stats[f'FG%{n}'] = stats[f'FGM{n}'] / fga if fga else 0
    stats[f'FT%{n}'] = stats[f'FTM{n}'] / fta if fta else 0
    stats[f'TS%{n}'] = stats[f'PTS{n}'] / (2 * (fga + 0.44 * fta)) if (fga or fta) else 0
    stats[f'EFG%{n}'] = (stats[f'FGM{n}'] + 0.5 * stats[f'FG3M{n}']) / fga if fga else 0


LINE_STATS = ('MIN', 'PTS', 'REB', 'AST', 'STL', 'BLK', 'FG3M', 'TOV', 'FGA', 'FGM', 'FTA', 'FTM', 'PF')
TOTAL_ONLY = ('BLKA', 'TECH')   # NBA gives these as season totals only (game_lines hold ESPN's): inseason.project spreads them
# Rest-of-season availability (.claude/docs/projections.md "Rest of season"): share of his team's games left he plays =
# (AVAIL_K x projected games / 82 + games played) / (AVAIL_K + team games so far) x the factor for his current absence
# streak (team games missed in a row). Fit 2016-22, scored 2023-25 (.horizon/unified-projection/verify_avail.py).
# Once he is back from a long absence (AVAIL_GAP+ team games in a row: a G League stint or an injury, the logs can't tell
# and it doesn't matter), the games he missed before this run count AVAIL_OLD_MISS each (.horizon/gleague-avail-2026-12).
AVAIL_K = 15
AVAIL_STREAK = ((16, 0.94), (8, 0.77), (4, 0.82), (2, 0.85), (1, 0.89), (0, 0.97))   # (streak at least, factor)
AVAIL_GAP, AVAIL_OLD_MISS = 5, 0.3


_cached = {}   # name -> (key, value): _season_lines by the game lines' fingerprint, _team_dates for SCHEDULE_TTL s
SCHEDULE_TTL = 600


def _season_lines(season):
    """{NBA player id: ({stat: per-game array, oldest first}, [game dates], [teams])} of his played games (minutes > 0) this
    season, every player in one query, re-read only when the lines change (count, latest date, NBA rows: an ESPN-folded
    game replaced by the NBA's keeps the first two; minutes and points: an in-place correction keeps all three). DD2 /
    TD3 per game from the line."""
    import numpy as np
    from fantasy_database import GameLine as G
    from nba_rotation import NORM
    key = (season,) + tuple(G.select(fn.COUNT(G.player_id), fn.MAX(G.game_date), fn.SUM(G.source == 'nba'),
                                      fn.SUM(G.min), fn.SUM(G.pts))
                            .where(G.season == season).scalar(as_tuple=True))
    hit = _cached.get('lines')
    if hit and hit[0] == key:
        return hit[1]
    cols = [G.player_id, G.game_date, G.team] + [getattr(G, s.lower()) for s in LINE_STATS]
    rows = {}
    for r in G.select(*cols).where((G.season == season) & (G.min > 0)).order_by(G.game_date).tuples():
        rows.setdefault(r[0], []).append(r[1:])
    out = {}
    for pid, rs in rows.items():
        a = np.array([[v or 0 for v in r[2:]] for r in rs], float)
        games = dict(zip(LINE_STATS, a.T))
        tens = (a[:, 1:6] >= 10).sum(1)   # PTS REB AST STL BLK in double figures
        games['DD2'], games['TD3'] = (tens >= 2).astype(float), (tens >= 3).astype(float)
        # teams in one code set: a game ESPN folded in tonight carries ESPN's (GS, NY, SA, NO, UTAH, WSH) until the NBA's row
        # replaces it, which would read as a trade (inseason.project down-weights other teams' games)
        out[pid] = (games, [r[0] for r in rs], [NORM.get(r[1], r[1]) for r in rs])
    _cached['lines'] = (key, out)
    return out


def _team_dates(season_start):
    """{full team name: sorted game dates this season} from the stored schedule (one query, kept SCHEDULE_TTL s)."""
    import time
    hit = _cached.get('schedule')
    if hit and hit[0][0] == season_start and time.time() - hit[0][1] < SCHEDULE_TTL:
        return hit[1]
    out = {}
    for home, away, d in Game.select(Game.team_home, Game.team_away, Game.date).where(Game.date >= season_start).tuples():
        out.setdefault(home, set()).add(d)
        out.setdefault(away, set()).add(d)
    out = {t: sorted(v) for t, v in out.items()}
    _cached['schedule'] = ((season_start, time.time()), out)
    return out


def _availability(gp_prior, dates, team_dates, today, played_today=False):
    """(expected games over the rest of the season, share of the team's games left, team games left). A game today
    counts as played once its lines are in (`played_today`). The stored schedule can hold fewer than 82 games (NBA Cup
    knockout dates are set late): games left = 82 - played then."""
    from bisect import bisect_left, bisect_right
    cut = today + timedelta(days=1) if played_today else today
    so_far = bisect_left(team_dates, cut)
    left = max(len(team_dates), SEASON_GAMES) - so_far
    mine = [d for d in dates if d < cut]
    streak = so_far - bisect_right(team_dates, mine[-1]) if mine else so_far
    g0 = min(max((gp_prior or 0) / SEASON_GAMES, 0.05), 1.0)
    old_misses = 0   # missed before his current run
    if streak < AVAIL_GAP:
        before = -1   # team games index of his previous game
        for i, d in enumerate(mine):
            at = bisect_left(team_dates, d)
            if at - before - 1 >= AVAIL_GAP:
                old_misses = at - i
            before = at
    counted = so_far - (1 - AVAIL_OLD_MISS) * old_misses
    share = (AVAIL_K * g0 + len(mine)) / (AVAIL_K + counted) * next(f for s, f in AVAIL_STREAK if streak >= s)
    share = min(max(share, 0.0), 1.0)
    return share * left, share, left


def _last_season_mpg(season):
    """{NBA player id: minutes a game last season} for those with 20+ games, summed over his teams."""
    from fantasy_database import PlayerSeason
    prev = f'{int(season[:4]) - 1}-{season[2:4]}'
    tot = {}
    for r in PlayerSeason.select(PlayerSeason.player_id, PlayerSeason.gp, PlayerSeason.min).where(PlayerSeason.season == prev):
        gp, mins = tot.get(r.player_id, (0, 0.0))
        tot[r.player_id] = (gp + (r.gp or 0), mins + float(r.min or 0))
    return {pid: mins / gp for pid, (gp, mins) in tot.items() if gp >= 20}


def _add_projections(player_stats, preseason, team_win):
    """The projection frames, for every rostered player who has a blended line (projections.player_lines), rookies included.
    '_proj': the line as it is, the model's view before this season. '_projected': THE projection, the one stats
    choice the app uses: the line moved by his preseason games (preseason.adjust), then updated by his real games this
    season (inseason.project: minutes and per-minute rates on their own clocks, the prior fading slowly), so early
    samples don't swing him around and a real role change shows. MIN_week: minutes a game over his next few games
    (inseason.week_minutes, a faster clock: role_minutes.factors, the Tonight numbers, week_trend). Players with no line keep the old recent-form numbers
    (half the season, half the last 10) in '_projected'. Also GP_ros / ROS_SHARE / TEAM_LEFT: his expected games over
    the rest of the season (_availability)."""
    from projections import player_lines, season_label
    from preseason import adjust, preseason_totals
    from inseason import project, return_floor, week_minutes
    from daily_leaders import nba_today
    lines = player_lines(season_label())
    if not lines:
        return
    pre_totals = preseason_totals(season_label())
    first_game = season_first_game()
    in_season = first_game is not None and not preseason
    games = _season_lines(season_label()) if in_season else {}
    today = nba_today()
    team_dates = _team_dates(date(today.year if today.month >= 7 else today.year - 1, 7, 1))
    last_mpg = _last_season_mpg(season_label()) if in_season else {}
    rostered = list(Player.select().where(Player.id.in_(list(lines)), Player.team.is_null(False), Player.pos.is_null(False)))
    played_today = {TEAM_DICT.get(p.team, p.team) for p in rostered if games.get(p.id, (None, [None], None))[1][-1:] == [today]}
    keys = dict(PROJECTED_STATS, MIN='min')
    for player in rostered:
        line = lines[player.id]
        team_name = TEAM_DICT.get(player.team, player.team)
        stats = player_stats.setdefault(player.name, {'TEAM': team_name, 'Pos': player.pos,
                                                      'Positions': nba_positions(player), 'GP': 0})
        current = (in_season and player.api_updated_at is not None and player.api_updated_at.date() >= first_game)
        pre = pre_totals.get(player.id)
        mine, dates, teams = games.get(player.id, ({}, [], []))
        for n, source in (('_proj', line), ('_projected', adjust(line, pre))):
            prior = {key: source[attr] or 0.0 for key, attr in keys.items()}
            if n == '_projected' and mine:
                totals = {k: getattr(player, k.lower(), None) or 0 for k in TOTAL_ONLY} if current else None
                # a late debut: the injury year cut his preseason minutes, and he is back
                missed = bisect_left(team_dates.get(team_name, []), dates[0])
                stats['MIN_week'] = week_minutes(prior['MIN'], mine['MIN'])   # the optimizer's next games (role_minutes.factors)
                # after MIN_week: his next games stay on what he has shown, the season line gets his minutes back
                prior = return_floor(prior, mine['MIN'], missed, last_mpg.get(player.id))
                prior = project(prior, mine, totals, teams)
            for key, value in prior.items():
                stats[f'{key}{n}'] = value
            stats[f'WIN%{n}'] = stats[f'W{n}'] = team_win.get(team_name, 0.5)
            stats[f'PLUS_MINUS{n}'] = 0.0
            _ratios(stats, n)
        stats['PRE_G'], stats['PRE_MIN'] = (pre['g'], pre['min']) if pre else (0, 0)
        stats['NBA_ID'] = player.id
        stats['GP_proj'] = stats['GP_projected'] = line['gp'] or 0.0   # games are the projection's; real games move rates and minutes
        if team_name in team_dates:
            stats['GP_ros'], stats['ROS_SHARE'], stats['TEAM_LEFT'] = _availability(line['gp'], dates, team_dates[team_name], today,
                                                                                  team_name in played_today)
        if line.get('exp') is not None:
            stats['NBA_YEAR'] = line['exp'] + 1   # 3 = entering his third season


TREND_SHOW = 2.0   # |trend| (FPTS a game in points leagues, else minutes) that earns a 🔥/❄️ badge (PlayerTable TREND_SHOW too)


def week_trend(stats, points):
    """The hot/cold read, shared by Player Rankings and Daily Leaders: his minutes on the week clock (MIN_week:
    inseason.week_minutes, his last few games) against THE projection's, and in points leagues the FPTS a game that is
    worth at his projected per-minute rate. A gap like this carried in full into the next week in the 2023-26 backtest,
    and nothing past what the projection already holds into the rest of the season (projections.md "Quick reads"; the
    old last-5 / last-10 vs season badges carried 30% / 14%). None without games or under 4 projected minutes."""
    week, mins = stats.get('MIN_week'), stats.get('MIN_projected')
    if week is None or not mins or mins < 4:
        return None
    out = {'min': round(week - mins, 1), 'week': round(week, 1), 'proj': round(mins, 1)}
    if points and stats.get('FPTS_projected'):
        out['fpts'] = round(stats['FPTS_projected'] * (week / mins - 1), 1)
    return out


# populates a full dictionary of player stats from the db
def load_player_stats():
    """
    Build player statistics dictionary from fantasy_database.
    
    Returns:
        dict: Player statistics keyed by player name
    """
    from projections import team_strength
    player_stats = {}
    team_win = team_strength()
    preseason = is_preseason()

    for player in Player.select().where(Player.team.is_null(False)).where(Player.pos.is_null(False)).where(Player.gp > 0):
        team_name = TEAM_DICT.get(player.team, player.team)
        player_stats[player.name] = {
            'TEAM': team_name,
            'Pos': player.pos,
            'Positions': nba_positions(player),
            'GP': player.gp,
        }

        for n in TIME_PERIODS:
            gp = min(player.gp, int(n.replace('_', '')) if n else 100)
            player_stats[player.name][f'GP{n}'] = gp

            for key in API_ATTRIBUTES:
                player_stats[player.name][f'{key}{n}'] = getattr(player, f'{key.lower()}{n}', 0) / gp if getattr(player, f'{key.lower()}{n}', 0) is not None else 0

            player_stats[player.name][f'PLUS_MINUS{n}'] = getattr(player, f'plus_minus{n}', 0)
            player_stats[player.name][f'AST-TOV{n}'] = player_stats[player.name][f'AST{n}'] - player_stats[player.name][f'TOV{n}']
            player_stats[player.name][f'PPS{n}'] = player_stats[player.name][f'PTS{n}'] / player_stats[player.name][f'FGA{n}'] if player_stats[player.name][f'FGA{n}'] != 0 else 0
            player_stats[player.name][f'NFT{n}'] = 2 * player_stats[player.name][f'FTM{n}'] - player_stats[player.name][f'FTA{n}']
            player_stats[player.name][f'FG%{n}'] = player_stats[player.name][f'FGM{n}'] / player_stats[player.name][f'FGA{n}'] if player_stats[player.name][f'FGA{n}'] != 0 else 0
            player_stats[player.name][f'FT%{n}'] = player_stats[player.name][f'FTM{n}'] / player_stats[player.name][f'FTA{n}'] if player_stats[player.name][f'FTA{n}'] != 0 else 0
            player_stats[player.name][f'TS%{n}'] = player_stats[player.name][f'PTS{n}'] / (2 * (player_stats[player.name][f'FGA{n}'] + (0.44 * player_stats[player.name][f'FTA{n}']))) if player_stats[player.name][f'FGA{n}'] != 0 or player_stats[player.name][f'FTA{n}'] != 0 else 0
            player_stats[player.name][f'EFG%{n}'] = (player_stats[player.name][f'FGM{n}'] + 0.5 * player_stats[player.name][f'FG3M{n}']) / player_stats[player.name][f'FGA{n}'] if player_stats[player.name][f'FGA{n}'] != 0 else 0
            # Wins per game played. Before the season's first game (last season's stats, and after
            # the Oct 1 roster update maybe another team) and before player wins were ingested:
            # his current team's win %.
            player_stats[player.name][f'WIN%{n}'] = (
                team_win.get(team_name, 0.5) if preseason or player.w is None
                else player_stats[player.name][f'W{n}'])

        for stat in API_ATTRIBUTES + ['PLUS_MINUS']:
            player_stats[player.name][f'{stat}_projected'] = sum((player_stats[player.name].get(f'{stat}{n}', 0) or 0) * STAT_AVG_WEIGHTS[n] for n in STAT_AVG_WEIGHTS)

        player_stats[player.name]['FG%_projected'] = (
            (player_stats[player.name].get('FGM_projected', 0) or 0) / (player_stats[player.name].get('FGA_projected', 0) or 1)
            if (player_stats[player.name].get('FGA_projected', 0) or 0) != 0 else 0
        )
        
        player_stats[player.name]['FT%_projected'] = (
            (player_stats[player.name].get('FTM_projected', 0) or 0) / (player_stats[player.name].get('FTA_projected', 0) or 1)
            if (player_stats[player.name].get('FTA_projected', 0) or 0) != 0 else 0
        )

        player_stats[player.name]['TS%_projected'] = (
            (player_stats[player.name].get('PTS_projected', 0) or 0) / 
            (2 * ((player_stats[player.name].get('FGA_projected', 0) or 0) + 
                  (0.44 * (player_stats[player.name].get('FTA_projected', 0) or 0))))
            if ((player_stats[player.name].get('FGA_projected', 0) or 0) != 0 or 
                (player_stats[player.name].get('FTA_projected', 0) or 0) != 0) else 0
        )
        player_stats[player.name]['EFG%_projected'] = (
            ((player_stats[player.name].get('FGM_projected', 0) or 0) + 
             0.5 * (player_stats[player.name].get('FG3M_projected', 0) or 0)) / 
            (player_stats[player.name].get('FGA_projected', 0) or 1)
            if (player_stats[player.name].get('FGA_projected', 0) or 0) != 0 else 0
        )
        player_stats[player.name]['AST-TOV_projected'] = (
            (player_stats[player.name].get('AST_projected', 0) or 0) - 
            (player_stats[player.name].get('TOV_projected', 0) or 0)
        )
        player_stats[player.name]['PPS_projected'] = (
            (player_stats[player.name].get('PTS_projected', 0) or 0) / 
            (player_stats[player.name].get('FGA_projected', 0) or 1)
            if (player_stats[player.name].get('FGA_projected', 0) or 0) != 0 else 0
        )
        player_stats[player.name]['WIN%_projected'] = sum(player_stats[player.name][f'WIN%{n}'] * STAT_AVG_WEIGHTS[n] for n in STAT_AVG_WEIGHTS)
        player_stats[player.name]['NFT_projected'] = (
            2 * (player_stats[player.name].get('FTM_projected', 0) or 0) -
            (player_stats[player.name].get('FTA_projected', 0) or 0)
        )
        # Games behind the projected (blended) rate, same weights as the rate itself: ratio
        # shrinkage (_category_values) needs total attempts in every timeframe.
        player_stats[player.name]['GP_projected'] = sum(
            player_stats[player.name].get(f'GP{n}', 0) * STAT_AVG_WEIGHTS[n] for n in STAT_AVG_WEIGHTS
        )

    _add_projections(player_stats, preseason, team_win)
    return player_stats


def league_player_stats(league, punt_categories=()):
    """load_player_stats as one league sees it: its platform's position eligibility where imported
    (else NBA's), then its scoring (calculate_overall_scores). Every league-scoped view starts here."""
    from fantasy_team_helper import league_positions
    player_stats = load_player_stats()
    for name, positions in league_positions(league).items():
        if name in player_stats:
            player_stats[name]['Positions'] = positions
    for stats in player_stats.values():
        stats['Reach'] = frozenset(slot_reach(stats['Positions']))
    calculate_overall_scores(player_stats, league, punt_categories)
    return player_stats

def _log5(p_a, p_b):
    """Chance team A beats team B from their win percentages."""
    p_a, p_b = min(max(p_a, 0.05), 0.95), min(max(p_b, 0.05), 0.95)
    return p_a * (1 - p_b) / (p_a * (1 - p_b) + p_b * (1 - p_a))

def week_schedule(week_start, week_end):
    """{NBA team: {game date: chance of winning}} for every game in the week, from each team's
    strength (projections.team_strength: projection faded into the real record)."""
    from projections import team_strength
    win_pct = team_strength()
    schedule = {}
    for game in Game.select().where(Game.date >= week_start, Game.date <= week_end):
        p_home = _log5(win_pct.get(game.team_home, 0.5), win_pct.get(game.team_away, 0.5))
        schedule.setdefault(game.team_home, {})[game.date] = p_home
        schedule.setdefault(game.team_away, {})[game.date] = 1 - p_home
    return schedule

def team_games(schedule):
    """{NBA team: games this week} from week_schedule()."""
    return {team: len(days) for team, days in schedule.items()}

def fill_slots(players, slots, player_stats):
    """{player: slot}: the starting lineup from `players` (best first) for the league's `slots`.

    A player gets in when the players already in can be reshuffled to make room for him (an
    augmenting path). Sets of players that fit the slots form a transversal matroid, so taking
    each next-best player who still fits is the best lineup for any ranking. A slot nobody on the
    roster can fill stays empty. All-UTIL leagues: simply the first len(slots)."""
    if all(slot == 'UTIL' for slot in slots):
        return dict(zip(players, slots))
    reach = {p: player_stats[p].get('Reach') or slot_reach(player_stats[p].get('Positions') or ()) for p in players}
    holder = {}  # slot index -> player

    def place(p, seen):
        for i, slot in enumerate(slots):
            if i not in seen and slot in reach[p]:
                seen.add(i)
                if i not in holder or place(holder[i], seen):
                    holder[i] = p
                    return True
        return False

    for p in players:
        if len(holder) == len(slots):
            break
        place(p, set())
    return {holder[i]: slots[i] for i in sorted(holder)}


def _by_score(players, player_stats, last_n_games):
    return sorted((p for p in players if p in player_stats),
                  key=lambda p: player_stats[p].get(f'Z-SCORE{last_n_games}', 0), reverse=True)


def best_starters(league, roster, player_stats, last_n_games=''):
    """{player: slot}: the best lineup by the timeframe's Z-SCORE that fits the league's slots."""
    return fill_slots(_by_score(roster, player_stats, last_n_games), league.slots, player_stats)


# Weekly matchup model, calibrated on 2025-26 game logs (Dec-Apr, 4,800 random 10-player rosters): a rostered
# player not flagged injured played 85.5% of his team's games (rest, day-to-day, new injuries), and with that,
# single-game noise alone still made the model far too sure (it called 96% categories that won 83%), so a difference's
# SD is scaled up 1.5x. One factor on purpose: the week's win chance needs it (leagues.md "Every WSOP category").
AVAILABILITY = 0.86
ANY_SLOT = frozenset(SLOT_TYPES)
# Game day: by then absences are tagged. Untagged players with 20+ projected minutes played 4006 of 4039 games
# (2026-11-04..12-20, rotation_picks status at tip x game_lines); off ESPN's list the night before: 2781 of 2800.
TODAY_AVAILABILITY = 0.99
TODAY_MINUTES = 20    # below it his own play rate stands (Week.use_rates): 16-20 usual minutes played .897, 12-16 .754 (coach's decisions, not tags)
SD_SCALE = 1.5


def today_chance(stats, availability=AVAILABILITY):
    """An untagged player's chance to play a game today: TODAY_AVAILABILITY for a regular, `availability` below TODAY_MINUTES."""
    return TODAY_AVAILABILITY if (stats.get('MIN_projected') or 0) >= TODAY_MINUTES else availability


def _lineup_chance(rank, slots, availability):
    """Chance the player at `rank` (0 = best) among those whose team plays a day makes the lineup: he is
    available and fewer than `slots` of the better players are (independent availability)."""
    below = (1 - availability) ** rank
    cdf = below                      # P(Bin(rank, a) == 0)
    term = below
    for k in range(1, slots):
        if k > rank:
            break
        term *= (rank - k + 1) / k * availability / (1 - availability) if availability < 1 else 0
        cdf += term
    return availability * min(cdf, 1.0)


def lineup_chances(plays, slots):
    """_lineup_chance with each player's own chance to play: `plays` best first -> [his chance x P(fewer than `slots` of
    the better players play)]."""
    count = [1.0] + [0.0] * (slots - 1)    # P(k of the better players play), k < slots
    out = []
    for p in plays:
        out.append(p * min(sum(count), 1.0))
        count = [count[k] * (1 - p) + (count[k - 1] * p if k else 0.0) for k in range(slots)]
    return out


@lru_cache(maxsize=None)
def _slot_masks(n):
    """For each of n slots, the bitset (over all 2^n sets of filled slots) of the sets that leave it open."""
    return tuple(sum(1 << m for m in range(1 << n) if not m >> i & 1) for i in range(n))


@lru_cache(maxsize=200_000)
def _seat(filled, reach, slots):
    """`filled` (bitset of the slot sets the seated players can occupy) after seating one more player; 0 = no room."""
    out = 0
    for i, open_sets in enumerate(_slot_masks(len(slots))):
        if slots[i] in reach:
            out |= (filled & open_sets) << (1 << i)
    return out


def seat_chances(plays, reaches, slots, seated=()):
    """lineup_chances with positional slots: `plays` / `reaches` (frozenset of slots each can fill) best first -> [chance
    he plays and gets a slot] when each night's lineup is fill_slots over whoever plays. Exact. `seated`: reaches of
    players already holding a slot (games under way)."""
    slots, start = tuple(slots), 1
    for reach in seated:
        start = _seat(start, reach, slots) or start
    states, out = {start: 1.0}, []
    for p, reach in zip(plays, reaches):
        nxt, got = {}, 0.0
        for filled, prob in states.items():
            after = _seat(filled, reach, slots)
            if after:
                got += prob
                nxt[after] = nxt.get(after, 0.0) + prob * p
                nxt[filled] = nxt.get(filled, 0.0) + prob * (1 - p)
            else:
                nxt[filled] = nxt.get(filled, 0.0) + prob
        states = nxt
        out.append(p * got)
    return out


def player_week_games(roster, player_stats, schedule, league, last_n_games='', unavailable=(),
                      availability=1.0, variance=False, day_weights=None, tipped=(), locked=(), taken=None,
                      windows=None, doubtful=None, minutes_factor=None, effective=None, sit=(), play_chance=None,
                      avail_scale=None, today=None, seats=False, held=None, shots=None, shot_games=None):
    """Games and expected wins each rostered player contributes over the week.

    Daily lineups: each day only the players whose team plays and who make that day's lineup count
    (fill_slots by the timeframe's Z-SCORE: the best who fit the league's slots), so a deep bench
    adds little. Weekly lineups: every game of every player in `roster` counts (pass the starters).
    Players in `unavailable` (injured) contribute nothing.

    `availability` < 1: each healthy player plays a team game with that chance, so a game counts
    fractionally (daily lineups: his chance of being available and above the cut, a bench player
    covering for absent starters; by position only with `seats`). With `variance`, also returns
    {player: variance of his games} (sum of p(1-p) over days) for team_week_totals.

    `day_weights` {(NBA team, day): share of that game still to play}: a week already under way passes
    only its unplayed days in `schedule` (a game in progress with its remaining share here; the played
    part is counted from real box scores, see week_actuals.py). Absent = 1.0.
    A game in progress ((team, day) in `tipped`) is closed to new lineups: only the players in `locked`
    ({(player, day)}: already in that day's lineup) get its remaining share, with no availability discount
    (he is in the game), and its full win chance (a win is one result at the final buzzer, so it is not
    scaled by the share left). `taken` {day: slots already filled that day by played games} lowers the
    slots later games on that day compete for (daily lineups).

    `windows` {player: (first day, last day)}, either end None = open: a mid-week pickup plays only from
    the day he is added, a drop only until the day before. A game in `tipped` ignores them (a game
    that has started stays with the lineup it started in).

    `sit` {(player, day)}: a game he is kept out of by choice (daily lineups only; the Start tab's bench).

    `doubtful` {player: chance he plays}: day-to-day. It applies to his next game only (the one the status is about);
    his later games count as for anyone else.

    `minutes_factor` {player: {day: factor}} (role_minutes.factors): that day's expected minutes over the minutes his
    numbers already carry (a teammate out, or back). It scales what the game adds to his stats, not the game count
    or wins, and in daily leagues it also reorders that day's lineup (score + (factor - 1) x |score|). Each game's
    games x factor goes to `effective` ({} to fill), which team_week_totals takes as the stat games. Absent = 1.0.

    `shots` {player: {day: star shots / 10}} (role_minutes.factors): his star teammates out or back that day. Each game's stat
    games x it goes to `shot_games` ({} to fill), which calculate_team_totals turns into each stat's own move.

    `play_chance` {player: {day: chance he plays}}: an Out player coming back (Week.returning, ESPN return dates); daily
    lineups only (weekly leagues start healthy players). A listed player plays only the days listed with a chance above 0, each scaled by it, like a doubtful game; an
    unlisted day is 0. A game under way (locked) is a fact and is not scaled.

    `avail_scale` {player: {day: factor}}: his own chance of playing that game / `availability` (Week.avail_scale). Absent = 1.0.

    `today`: the day whose absences are already known (daily lineups, `availability` < 1): an untagged player plays at
    today_chance and a tagged one at that x his own chance, so a bench player behind healthy starters is worth
    next to nothing that day (the flat 0.86 started a 10th man 64% of the time: 2026-12-21).

    `seats`: with `availability` < 1, a league with positional slots seats each night's lineup by position (seat_chances);
    False = by rank alone (the season view). `held` {day: [slot of each `taken` spot, None = unknown]}: those slots are
    locked as they are (Yahoo); without it a locked player is reseated freely.
    """
    doubtful = doubtful or {}
    pc = play_chance or {}
    av = avail_scale or {}
    chance_of = lambda p, day: (pc[p].get(day, 0.0) if p in pc else 1.0) * av.get(p, {}).get(day, 1.0)  # noqa: E731
    weight = (lambda team, day: day_weights.get((team, day), 1.0)) if day_weights else (lambda team, day: 1.0)
    mf = minutes_factor or {}
    fac = (lambda p, day: mf.get(p, {}).get(day, 1.0)) if mf else (lambda p, day: 1.0)
    eff = effective if effective is not None else {}
    sh = shots or {}
    extra = shot_games if shot_games is not None else {}

    def add(p, day, n):
        """n more games on `day`: the minutes-scaled stat games, and the star shots they come with."""
        n *= fac(p, day)
        eff[p] += n
        extra[p] += n * sh.get(p, {}).get(day, 0.0)
    games = {p: 0 for p in roster}
    wins = {p: 0.0 for p in roster}
    game_var = {p: 0.0 for p in roster}
    for p in roster:
        eff[p] = extra[p] = 0.0
    players = [p for p in roster if p in player_stats and p not in unavailable]
    out = lambda: (games, wins, game_var) if variance else (games, wins)  # noqa: E731
    if not league.daily_lineups:
        for p in players:
            team = player_stats[p]['TEAM']
            first, last = windows.get(p, (None, None)) if windows else (None, None)
            days = {d: v for d, v in schedule.get(team, {}).items() if not ((first and d < first) or (last and d > last))}
            sc = av.get(p, {})
            share = sum(weight(team, d) * sc.get(d, 1.0) for d in days)
            games[p], wins[p] = share * availability, sum(v * weight(team, d) * sc.get(d, 1.0) for d, v in days.items()) * availability
            for d in days:
                add(p, d, weight(team, d) * sc.get(d, 1.0) * availability)
            if p in doubtful and days:
                nxt = min(days)
                games[p] -= (1 - doubtful[p]) * availability * weight(team, nxt)
                wins[p] -= (1 - doubtful[p]) * availability * days[nxt] * weight(team, nxt)
                add(p, nxt, -(1 - doubtful[p]) * availability * weight(team, nxt))
            game_var[p] = share * availability * (1 - availability)
        return out()
    by_day = {}
    windows = windows or {}
    next_game = {}    # day-to-day players: the day of the game their status is about
    for p in _by_score(players, player_stats, last_n_games):
        team = player_stats[p]['TEAM']
        first, last = windows.get(p, (None, None))
        if p in doubtful:
            next_game[p] = min((d for d in schedule.get(team, {}) if not (first and d < first)), default=None)
        for day, p_win in schedule.get(team, {}).items():
            if ((first and day < first) or (last and day > last)) and (team, day) not in tipped:
                continue
            if (p, day) in sit:
                continue
            live = (team, day) in tipped
            c = 1.0 if live else chance_of(p, day)
            if c <= 0:
                continue
            by_day.setdefault(day, []).append((p, p_win, weight(team, day) * c, live))
    slots = league.slots
    positional = seats and any(s != 'UTIL' for s in slots)
    reach_of = lambda p: frozenset(player_stats[p].get('Reach') or slot_reach(player_stats[p].get('Positions') or ()))  # noqa: E731
    taken = taken or {}
    score = {p: player_stats[p].get(f'Z-SCORE{last_n_games}', 0) or 0 for p in players} if mf else {}
    for day, entries in by_day.items():
        open_entries = []
        for p, p_win, w, live in entries:
            if not live:
                open_entries.append((p, p_win, w))
            elif (p, day) in locked:
                games[p] += w
                wins[p] += p_win
                add(p, day, w)
        entries = open_entries
        if mf and any(day in mf.get(p, {}) for p, _, _ in entries):   # a bigger night moves him up that day's lineup
            entries = sorted(entries, key=lambda e: -(score[e[0]] + (fac(e[0], day) - 1) * abs(score[e[0]])))
        n_slots = len(slots) - taken.get(day, 0)
        if n_slots <= 0:
            continue
        if availability >= 1:
            playing = {p: (p_win, w) for p, p_win, w in entries}
            for p in fill_slots(list(playing), slots, player_stats):
                f = doubtful[p] if next_game.get(p) == day else 1.0
                games[p] += playing[p][1] * f
                wins[p] += playing[p][0] * playing[p][1] * f
                add(p, day, playing[p][1] * f)
            continue
        doubt = [doubtful[p] if next_game.get(p) == day else 1.0 for p, _, _ in entries]
        if positional:
            own = [(today_chance(player_stats[p], availability) if day == today else availability) * w * f
                   for (p, _, w), f in zip(entries, doubt)]
            if held is not None:
                seated = [frozenset([s]) if s in slots else ANY_SLOT for s in held.get(day, ())]
            else:
                seated = [reach_of(p) for p, d in locked if d == day and p in player_stats]
            seated += [ANY_SLOT] * (taken.get(day, 0) - len(seated))   # a slot held by someone we can't name
            seated.sort(key=len)    # the fixed slots first
            chances = seat_chances(own, [reach_of(p) for p, _, _ in entries], slots, seated)
        elif day == today:
            chances = lineup_chances([today_chance(player_stats[p], availability) * w * f for (p, _, w), f in zip(entries, doubt)], n_slots)
        else:
            chances = [_lineup_chance(rank, n_slots, availability) * w * f
                       for rank, ((_, _, w), f) in enumerate(zip(entries, doubt))]
        for (p, p_win, _), chance in zip(entries, chances):
            games[p] += chance
            wins[p] += chance * p_win
            add(p, day, chance)
            game_var[p] += chance * (1 - chance)
    return out()

def calculate_team_totals(roster, player_stats, player_games, player_wins, categories, last_n_games='', carried=None, shot_games=None):
    """Category totals for a group of players. Counting stats are per-game rate x games; ratios are
    built from summed components; wins are summed expected wins. Pass games of 1 for per-game totals.
    `carried` {stat: total}: what the week's played games already added (real box scores, raw stat
    names plus 'WIN%' for wins); it joins the projected part before ratios are formed. `shot_games` {player: star shots / 10 x
    stat games} (player_week_games): each stat moves by its role_minutes.SHOT_RATES."""
    players = [p for p in roster if p in player_stats]
    carried = carried or {}
    shot_games = shot_games or {}

    def total(stat):
        if stat == 'AST-TOV':   # its two parts move on their own
            return carried.get(stat, 0) + total('AST') - total('TOV') - carried.get('AST', 0) + carried.get('TOV', 0)
        move = SHOT_RATES.get(stat, 0.0)
        return carried.get(stat, 0) + sum((player_stats[p].get(f'{stat}{last_n_games}', 0) or 0)
                                          * (player_games.get(p, 0) + move * shot_games.get(p, 0.0)) for p in players)

    totals = {'TOT': sum(player_games.get(p, 0) for p in players)}
    for category in categories:
        key = f'{category}{last_n_games}'
        if category == 'WIN%':
            totals[key] = carried.get('WIN%', 0) + sum(player_wins.get(p, 0) for p in players)
        elif category == 'TS%':
            denominator = 2 * (total('FGA') + 0.44 * total('FTA'))
            totals[key] = total('PTS') / denominator if denominator else 0
        elif category == 'EFG%':
            fga = total('FGA')
            totals[key] = (total('FGM') + 0.5 * total('FG3M')) / fga if fga else 0
        elif category == 'FG%':
            fga = total('FGA')
            totals[key] = total('FGM') / fga if fga else 0
        elif category == 'FT%':
            fta = total('FTA')
            totals[key] = total('FTM') / fta if fta else 0
        elif category == 'PPS':
            fga = total('FGA')
            totals[key] = total('PTS') / fga if fga else 0
        elif category == 'NFT':
            totals[key] = 2 * total('FTM') - total('FTA')
        else:
            totals[key] = total(category)
    return totals

def team_week_totals(players, player_stats, player_games, player_wins, categories, last_n_games='', game_var=None, carried=None,
                     games_played=None, shot_games=None):
    """{category: (total, variance)} for a team's week: calculate_team_totals' totals, and how far
    each can swing on game-to-game noise (CATEGORY_CATALOG `noise` / `attempt_sd`; wins as coin
    flips at each game's win chance). `game_var`: {player: variance of games played}
    (player_week_games(variance=True)); a count's variance gains per-game value^2 x that.
    `carried`: the played part of the week (calculate_team_totals); it adds to the totals but not to the
    variance, since a played game no longer swings. `games_played`: the real game counts when `player_games` are
    minutes-scaled stat games (player_week_games `effective`); wins and their variance use them."""
    n = last_n_games
    carried = carried or {}
    totals = calculate_team_totals(players, player_stats, player_games, player_wins, categories, n, carried, shot_games)
    played = [p for p in players if p in player_stats and player_games.get(p)]
    gp = games_played or player_games

    def per_game(p, terms):
        return sum(coef * (1.0 if stat is None else abs(player_stats[p].get(f'{stat}{n}') or 0)) for stat, coef in terms)

    result = {}
    for category in categories:
        spec = CATEGORY_CATALOG[category]
        if spec['kind'] == 'wins':
            variance = 0.0
            for p in played:
                g = gp.get(p) or player_games[p]
                q = min(max(player_wins.get(p, 0) / g, 0.0), 1.0)
                variance += g * q * (1 - q) + (game_var or {}).get(p, 0.0) * q * q
        elif spec['kind'] == 'ratio':
            attempts = sum(player_games[p] * per_game(p, spec['attempts']) for p in played)
            done = sum(coef * carried.get(stat, 0) for stat, coef in spec['attempts'])
            # only the unplayed attempts swing the final rate: SD^2 x left / (played + left)^2 (= SD^2 / left with nothing played)
            variance = spec['attempt_sd'] ** 2 * attempts / (attempts + done) ** 2 if attempts else 0.0
        else:
            variance = sum(player_games[p] * per_game(p, spec['noise']) for p in played)
            if game_var:
                variance += sum(game_var.get(p, 0.0) * (player_stats[p].get(f'{category}{n}') or 0) ** 2 for p in played)
        result[category] = (totals.get(category + n, 0), variance)
    return result


def average_week_totals(teams):
    """A league-average team from several team_week_totals results: mean totals, mean variances."""
    return {c: (mean(t[c][0] for t in teams), mean(t[c][1] for t in teams)) for c in teams[0]}


def category_margins(mine, theirs, league):
    """{category: my lead over `theirs` this week in standard deviations of the difference}. Each
    weekly total is taken as normal around its projection with its team_week_totals variance."""
    margins = {}
    for category in league.categories:
        (a, var_a), (b, var_b) = mine[category], theirs[category]
        lead = (b - a) if category in league.inverse_categories else (a - b)
        sd = SD_SCALE * (var_a + var_b) ** 0.5
        margins[category] = lead / sd if sd > 0 else (float('inf') if lead > 0 else float('-inf') if lead < 0 else 0.0)
    return margins


def category_win_chances(mine, theirs, league):
    """{category: chance `mine` beats `theirs` this week} from category_margins; an exact tie
    counts as half."""
    return {c: _NORMAL.cdf(z) if abs(z) != float('inf') else (1.0 if z > 0 else 0.0)
            for c, z in category_margins(mine, theirs, league).items()}


def week_win_chance(chances):
    """P(win more than half the categories); an exact half counts half."""
    dist = [1.0]
    for p in chances:
        nxt = [0.0] * (len(dist) + 1)
        for i, x in enumerate(dist):
            nxt[i] += x * (1 - p)
            nxt[i + 1] += x * p
        dist = nxt
    n = len(chances)
    return sum(dist[n // 2 + 1:]) + (dist[n // 2] / 2 if n % 2 == 0 else 0)


def games_floor(player_stats):
    """Games a player needs for his numbers to count as more than a small sample: 15% of the most
    anyone has played this season, at least 5 (12 at the end of a full season)."""
    return max(5, round(0.15 * max((stats.get('GP') or 0 for stats in player_stats.values()), default=0)))


def small_sample_floor(player_stats, today=None):
    """Games under which a player's numbers are a small sample: games_floor, held down by how far into the
    season it is (a team plays about every 2 days), so in week one nobody is flagged for having played 1.
    Players whose team hasn't played yet still carry last season's GP, so the season's age is read off
    the calendar, not off the players."""
    today = today or date.today()
    opened = season_first_game(today)
    expected = ((today - opened).days * 0.5 + 1) if opened and today >= opened else 0
    return min(games_floor(player_stats), expected / 2)


def _qualified_pool(player_stats):
    """Players whose stats may set a category's mean/SD (games_floor), so a 1-2 game call-up
    can't define the scale. Everyone qualifies while nobody has reached the floor yet."""
    floor = games_floor(player_stats)
    qualified = {name for name, stats in player_stats.items() if (stats.get('GP') or 0) >= floor}
    return qualified or set(player_stats)


def _category_values(player_stats, category, n, pool, rates=None):
    """{player: the number category `category` is scored on in timeframe `n`}.

    Counting stats and wins: the per-game value. Ratio categories: impact, attempts per game x
    (rate - the pool's combined rate). A ratio only moves a team's ratio in proportion to the
    attempts behind it: .770 TS% on 3 shots a game barely moves a team, .665 on 23 moves it a lot.
    The rate is first blended with `prior` attempts of pool-average shooting (CATEGORY_CATALOG),
    so a few hot games don't read as talent."""
    key = category + n
    raw = {p: s[key] for p, s in player_stats.items() if s.get(key) is not None}
    spec = CATEGORY_CATALOG[category]
    if spec.get('kind') != 'ratio' or not spec.get('attempts'):
        return raw
    attempts = {p: sum(coef * (player_stats[p].get(f'{stat}{n}') or 0) for stat, coef in spec['attempts'])
                for p in raw}
    in_pool = [p for p in pool if p in raw]
    pool_attempts = sum(attempts[p] for p in in_pool)
    pool_rate = sum(raw[p] * attempts[p] for p in in_pool) / pool_attempts if pool_attempts else 0.0
    if rates is not None:
        rates[category] = pool_rate
    prior = 0 if n in PROJ_FRAMES else spec.get('prior', 0)  # projections come already regressed
    values = {}
    for p, rate in raw.items():
        total = attempts[p] * (player_stats[p].get(f'GP{n}') or 0)
        shrunk = (total * rate + prior * pool_rate) / (total + prior) if total + prior else pool_rate
        values[p] = attempts[p] * (shrunk - pool_rate)
    return values


def _z_scores(player_stats, categories, inverse, n, eligible, pool_size, scales=None):
    """{player: {category: z}}, each z capped at +/-Z_CAP, measured against the scaling pool.

    The pool starts as every eligible player and becomes the top `pool_size` of them by summed z,
    re-ranked POOL_PASSES times: value is relative to the players who get rostered over a season
    (SCALING_POOL_FACTOR x the roster spots), not to hundreds of bench players (the average scorer
    among everyone is at 10 PPG, the average drafted one at 17). A single category (points leagues) isn't capped: there is nothing for one
    freak number to outweigh, and a star's whole lead is what he is worth.
    `scales`: a dict filled with the last pass's {category: (mu, sd, sign, cap, pool rate)}, so one
    changed line can be scored on the same scale (_line_value)."""
    cap = Z_CAP if len(categories) > 1 else float('inf')
    pool = sorted(eligible)
    z = {}
    for _ in range(POOL_PASSES):
        z = {p: {} for p in player_stats}
        for category in categories:
            rates = {}
            values = _category_values(player_stats, category, n, pool, rates)
            ref = [values[p] for p in pool if p in values]
            mu = mean(ref) if ref else 0.0
            sd = pstdev(ref) if len(ref) > 1 else 0.0
            sign = -1.0 if category in inverse else 1.0
            if scales is not None:
                scales[category] = (mu, sd, sign, cap, rates.get(category))
            for p in player_stats:
                if p not in values:
                    z[p][category] = -Z_CAP
                else:
                    z[p][category] = max(-cap, min(cap, sign * (values[p] - mu) / sd)) if sd else 0.0
        pool = sorted(eligible, key=lambda p: sum(z[p].values()), reverse=True)[:pool_size]
    return z


def _line_value(stats, scales, n='_proj'):
    """Summed z of one player's line on the scales _z_scores recorded (the pool unchanged)."""
    total = 0.0
    for category, (mu, sd, sign, cap, pool_rate) in scales.items():
        value = stats.get(category + n)
        if value is None:
            total -= Z_CAP
            continue
        spec = CATEGORY_CATALOG[category]
        if pool_rate is not None:  # ratio: impact (projections carry no extra prior)
            value = sum(coef * (stats.get(f'{stat}{n}') or 0) for stat, coef in spec['attempts']) * (value - pool_rate)
        total += max(-cap, min(cap, sign * (value - mu) / sd)) if sd else 0.0
    return total


def _breakout_line(stats, t, league):
    """His projection scaled along BREAKOUT_SHAPE by multiplier ** t, ratios and FPTS rebuilt."""
    line = dict(stats)
    for key in list(PROJECTED_STATS) + ['MIN']:
        if f'{key}_proj' in line:
            line[f'{key}_proj'] = (line[f'{key}_proj'] or 0.0) * BREAKOUT_SHAPE[BREAKOUT_FOLLOW.get(key, key)] ** t
    _ratios(line, '_proj')
    if league.is_points:
        line['FPTS_proj'] = sum((line.get(f'{stat}_proj') or 0) * w for stat, w in league.point_weights.items())
    return line


def _what_if(stats, delta, scales, league):
    """(line, value gained): his projection after a breakout worth `delta` z of per-game value (in
    a points league: delta x FPTS_PER_Z fantasy points a game), solved by bisection on t."""
    base = _line_value(stats, scales)
    if league.is_points:
        sd = scales['FPTS'][1]
        target = delta * FPTS_PER_Z / sd if sd else 0.0
    else:
        target = delta
    lo, hi = 0.0, 4.0
    if _line_value(_breakout_line(stats, hi, league), scales) - base < target:
        lo = hi
    else:
        for _ in range(30):
            mid = (lo + hi) / 2
            if _line_value(_breakout_line(stats, mid, league), scales) - base < target:
                lo = mid
            else:
                hi = mid
    line = _breakout_line(stats, hi if lo < hi else lo, league)
    return line, _line_value(line, scales) - base


def what_if_line(line, league):
    """The per-game numbers shown for a what-if (or the projection itself)."""
    out = {k.lower(): round(line.get(f'{k}_proj') or 0.0, 1) for k in ('MIN', 'PTS', 'REB', 'AST', 'STL', 'BLK', 'FG3M', 'TOV')}
    out['fg_pct'] = round(line.get('FG%_proj') or 0.0, 3)
    out['ft_pct'] = round(line.get('FT%_proj') or 0.0, 3)
    if league.is_points:
        out['fpts'] = round(line.get('FPTS_proj') or 0.0, 1)
    return out


def _category_display(z):
    """0-100 display scale for one category's z: 50 is the average player in the scaling pool,
    0 and 100 are -/+Z_CAP."""
    return max(0.0, min(100.0, 50.0 + 50.0 * z / Z_CAP))


def _overall_display(player_stats, value_key, eligible, pool_size):
    """{player: 0-100 overall score}: 50 + 10 per standard deviation of `value_key` among the
    draftable pool (its top `pool_size` eligible players), so 50 is the average drafted player
    and the best players land in the 80s-90s."""
    pool = sorted(eligible, key=lambda p: player_stats[p][value_key], reverse=True)[:pool_size]
    ref = [player_stats[p][value_key] for p in pool]
    mu = mean(ref) if ref else 0.0
    sd = pstdev(ref) if len(ref) > 1 else 0.0
    return {p: max(0.0, min(100.0, 50.0 + 10.0 * (s[value_key] - mu) / sd)) if sd else 50.0
            for p, s in player_stats.items()}


def calculate_overall_scores(player_stats, league, punt_categories=()):
    """Category z-scores and overall value for every player, per timeframe.

    For each category, a player's per-game value (ratios: impact, see _category_values) is turned
    into a z-score against the scaling pool (see _z_scores) and capped at +/-Z_CAP. The cap
    keeps one freak number from outweighing whole categories (Dillon Brooks' technical fouls sit
    6.8 SD out) while a real specialist still counts in full up to 3 SD. Categories are then
    summed, so each one is worth the same, as in the league's scoring. Scarce stats are weighted
    by their spread: one block is worth about sixteen points.

    Keys written, per timeframe n ('', '_3', '_5', '_10', '_projected'):
      SCORE-{cat}{n}     one category, 0-100: 50 + 50 * z / Z_CAP (50 = average of the scaling pool)
      VALUE{n}, RANK{n}  summed z over every category, and the rank by it
      Z-VALUE{n}, Z-RANK{n}  summed z over the categories not punted, and the rank by it
      SCORE{n}, Z-SCORE{n}   VALUE / Z-VALUE as 0-100 display scores (see _overall_display)
      ELIGIBLE{n}            in the pool the timeframe is scaled on (games floor, or projected games);
                             calculate_auction_values prices only these
    Punted categories keep their SCORE-{cat} and count in VALUE, but not in Z-VALUE.
    """
    if not player_stats:
        return
    if league.is_points:
        add_fantasy_points(player_stats, league)
    categories = league.categories
    inverse = set(league.inverse_categories)
    scored = [c for c in categories if c not in punt_categories]
    qualified = _qualified_pool(player_stats)
    projected = {p for p, s in player_stats.items() if s.get('GP_proj', 0) >= PROJECTION_MIN_GAMES}
    drafted = max(league.teams_alive * league.roster_size, 1)   # guillotine: the teams still playing
    pool_size = round(drafted * SCALING_POOL_FACTOR)

    for n in TIMEFRAMES:
        if n in PROJ_FRAMES and not projected:
            continue  # no projections for this season yet
        eligible = projected if n in PROJ_FRAMES else qualified
        scales = {}
        z_all = _z_scores(player_stats, categories, inverse, n, eligible, pool_size, scales)
        z_scored = (z_all if len(scored) == len(categories)
                    else _z_scores(player_stats, scored, inverse, n, eligible, pool_size))
        for p, stats in player_stats.items():
            for category in categories:
                stats[f'SCORE-{category}{n}'] = _category_display(z_all[p][category])
            stats[f'VALUE{n}'] = sum(z_all[p][c] for c in categories)
            stats[f'ELIGIBLE{n}'] = p in eligible
            stats[f'Z-VALUE{n}'] = sum(z_scored[p][c] for c in scored)
        if n == '_proj':
            # Second- and third-year players: their projection after a +BREAKOUT_Z breakout and, for
            # third-years, with the average YEAR3_BIAS_Z projection miss added back.
            for stats in player_stats.values():
                if stats.get('NBA_YEAR') in (2, 3) and stats.get('ELIGIBLE_proj'):
                    stats['WHAT_IF_proj'] = {name: _what_if(stats, delta, scales, league) for name, delta in
                                             (('breakout', BREAKOUT_Z), ('corrected', YEAR3_BIAS_Z))
                                             if name == 'breakout' or stats['NBA_YEAR'] == 3}

        for rank_key, value_key, score_key in ((f'RANK{n}', f'VALUE{n}', f'SCORE{n}'),
                                               (f'Z-RANK{n}', f'Z-VALUE{n}', f'Z-SCORE{n}')):
            display = _overall_display(player_stats, value_key, eligible, drafted)
            ranked = sorted(player_stats, key=lambda p: player_stats[p][value_key], reverse=True)
            for i, p in enumerate(ranked, start=1):
                player_stats[p][rank_key] = i
                player_stats[p][score_key] = display[p]
        if n == '_projected':
            _rest_of_season(player_stats, league, eligible, drafted)


def _rest_of_season(player_stats, league, eligible, drafted):
    """The rest-of-season value and rank ('ROS_VALUE', 'ROS_RANK'; .claude/docs/projections.md "Rest of season"):
    his expected games left (GP_ros) x THE projection's per-game line; ROS_MIN = GP_ros x MIN_projected. Points leagues:
    total FPTS. Category leagues: max(summed z - the scaling pool's last player's, 0) x GP_ros, ties (everyone below that
    edge) by per-game value, so fewer games never ranks a player higher."""
    ranked = sorted((p for p in eligible if 'VALUE_projected' in player_stats[p]),
                    key=lambda p: player_stats[p]['VALUE_projected'], reverse=True)
    edge = min(round(drafted * SCALING_POOL_FACTOR), len(ranked)) - 1
    repl = player_stats[ranked[edge]]['VALUE_projected'] if ranked else 0.0
    have = []
    for name, stats in player_stats.items():
        if stats.get('GP_ros') is None or 'MIN_projected' not in stats:
            continue
        games = stats['GP_ros']
        if league.is_points:
            value = (stats.get('FPTS_projected') or 0.0) * games
            stats['ROS_FPTS'] = value
        else:
            value = max(stats['VALUE_projected'] - repl, 0.0) * games
        stats['ROS_VALUE'], stats['ROS_MIN'] = value, games * (stats['MIN_projected'] or 0.0)
        have.append(name)
    order = sorted(have, key=lambda p: (player_stats[p]['ROS_VALUE'], player_stats[p].get('VALUE_projected', 0.0)), reverse=True)
    for i, name in enumerate(order, start=1):
        player_stats[name]['ROS_RANK'] = i


def _games_share(stats, value_key):
    """The share of his games a projection $ counts (auction $ are games-weighted): '_proj' projected games / 82,
    '_projected' his share of the team's games left (ROS_SHARE, _availability) once that exists; per-game frames 1."""
    if value_key.endswith('_projected') and stats.get('ROS_SHARE') is not None:
        return stats['ROS_SHARE']
    if value_key.endswith(PROJ_FRAMES):
        return min((stats.get('GP_proj') or 0) / SEASON_GAMES, 1.0)
    return 1.0


def auction_value_at(player_stats, league, name, delta, value_key='VALUE_proj'):
    """The $ `name` would carry with `delta` more value, everyone else unchanged: his surplus over
    replacement (x his projected games share, as in calculate_auction_values) priced at the going
    rate per unit of surplus. For what-if prices (the Y3 tag)."""
    eligible_key = 'ELIGIBLE' + value_key.split('VALUE', 1)[1]
    ranked = sorted((p for p, s in player_stats.items() if s.get(eligible_key) and value_key in s),
                    key=lambda p: player_stats[p][value_key], reverse=True)
    teams = league.teams_alive
    n = teams * league.roster_size
    if len(ranked) <= n or name not in player_stats:
        return 1
    replacement = player_stats[ranked[n]][value_key]
    games = lambda p: _games_share(player_stats[p], value_key)
    surplus = lambda p, extra=0.0: (max(player_stats[p][value_key] + extra - replacement, 0.0) * games(p)) ** league.price_exponent
    total = sum(surplus(p) for p in ranked[:n])
    if not total:
        return 1
    return 1 + round(surplus(name, delta) / total * (teams * league.budget - n))


def shot_rate(stats, league, n='_projected'):
    """Points leagues: how much his FPTS a game move per 10 star shots (role_minutes.SHOT_RATES on his own mix of stats)."""
    fpts = stats.get(f'FPTS{n}') or 0.0
    return sum(w * SHOT_RATES.get(c, 0.0) * (stats.get(f'{c}{n}') or 0.0) for c, w in league.point_weights.items()) / fpts if fpts > 0 else 0.0


def add_fantasy_points(player_stats, league):
    """Points leagues: FPTS{n} per game = the league's point weights x the per-game stats, for every
    timeframe. A player with no projection gets no FPTS_proj (so he stays out of that timeframe)."""
    weights = league.point_weights
    for stats in player_stats.values():
        for n in TIMEFRAMES:
            if n in PROJ_FRAMES and 'GP_proj' not in stats:
                continue
            stats[f'FPTS{n}'] = sum((stats.get(f'{stat}{n}') or 0) * w for stat, w in weights.items())


def calculate_auction_values(player_stats, league, price_exponent=None, value_key='VALUE', out_key='AUCTION_VALUE'):
    """Whole-dollar auction values by value over replacement, written to `out_key`.

    The teams_alive x roster-size players who get drafted each cost at least $1. The rest of the
    league's money is split by how far each sits above replacement (the best player left
    undrafted), raised to `price_exponent`: 1 is linear, above 1 pays stars more. The default is
    the league's draft.price_exponent. Undrafted players are $1. Rounded so the drafted players
    add up to exactly the league's budget.

    Only players eligible for the timeframe (ELIGIBLE{n} from calculate_overall_scores) are priced:
    a per-game line from a handful of games, or a projection under PROJECTION_MIN_GAMES games,
    is not something to bid on, whatever its rank. They show $1. So does everyone when the timeframe has no
    values at all (no projections pulled yet).

    On the projection timeframes the surplus is multiplied by his share of the games (_games_share: projected
    games / 82 on '_proj', his share of the team's games left on '_projected'): a player out half the season returns
    half his value over replacement (the spot holds a replacement meanwhile). Backtested on 4 seasons: $ error
    9.4 -> 9.1, and players projected under 55 games went from $17 overpriced to $10; the rest-of-season share ranks
    season totals better than projected games / 82 (.claude/docs/projections.md). Ranks stay per game."""
    if price_exponent is None:
        price_exponent = league.price_exponent
    eligible_key = 'ELIGIBLE' + value_key.split('VALUE', 1)[1]
    for stats in player_stats.values():
        stats[out_key] = 1
    ranked = sorted((p for p, stats in player_stats.items() if stats.get(eligible_key, True) and value_key in stats),
                    key=lambda p: player_stats[p][value_key], reverse=True)
    teams = league.teams_alive   # num_teams, less a guillotine league's eliminated teams
    drafted = ranked[:teams * league.roster_size]
    if not drafted:
        return
    undrafted = ranked[len(drafted):]
    replacement = (player_stats[undrafted[0]][value_key] if undrafted
                   else min(player_stats[p][value_key] for p in drafted))
    surplus = {p: (max(player_stats[p][value_key] - replacement, 0.0) * _games_share(player_stats[p], value_key)) ** price_exponent
               for p in drafted}
    total_surplus = sum(surplus.values())
    spend = max(teams * league.budget - len(drafted), 0)
    exact = {p: 1 + (surplus[p] / total_surplus * spend if total_surplus else spend / len(drafted))
             for p in drafted}
    # Largest remainder: floor everything, then hand the leftover dollars to the biggest fractions.
    dollars = {p: int(v) for p, v in exact.items()}
    leftover = teams * league.budget - sum(dollars.values())
    for p in sorted(drafted, key=lambda p: exact[p] - dollars[p], reverse=True)[:max(leftover, 0)]:
        dollars[p] += 1
    for p, v in dollars.items():
        player_stats[p][out_key] = v

