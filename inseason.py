"""The in-season update of the projection (spec U): preseason-adjusted prior + this season's games, minutes and
per-minute rates on different clocks.

  MPG    = (Km(n) x prior MPG + sum w(a) x min_a) / (Km(n) + sum w(a)),   w(a) = 1 + 16 x 2^(-a/5),  Km(n) = 64 / (1 + n/80)
  rate_s = (Ks(n) x prior MPG x prior rate + sum v(a) x s_a) / (Ks(n) x prior MPG + sum v(a) x min_a),
           v(a) = 2^(-a/20),  Ks(n) = Ks / (1 + n/80);   per game = MPG x rate_s
a = games ago (0 = his latest), n = games played (minutes > 0). Constants fit on 2016-2025 game logs, walk-forward
scored 2023-25 (.horizon/unified-projection: spec.py, verify_U.py; results in .claude/docs/projections.md "In-season
update"). Stats the fit doesn't cover borrow a neighbour's K (FOLLOW). `minutes_weights` is THE definition of what
the projected minutes carry: role_minutes measures its minutes delta against the same weights.

Traded mid-season: games for a team other than his latest game's weigh OLD_TEAM_MIN on the minutes clock and
OLD_TEAM_RATE on the rates clock (fit 2016-22, scored 2023-25: traded players' error -10%; projections.md).
The week clock (`week_minutes`, `week_minutes_weights`): the same minutes formula with constants fit for the next 7 days
(follows his last 2-3 games, trusts the prior 4x less); the optimizer's next games use it through
role_minutes.factors (role_minutes.FADE). It is worse for the rest of the season, so THE projection keeps the clock above
(.horizon/running-projection-v2, projections.md "Week minutes")."""
import numpy as np

MIN_K, MIN_R, MIN_HALF = 64.0, 16.0, 5.0     # minutes: prior worth Km games, the latest game 1 + R, half-life 5 games
RATE_HALF = 20.0                             # rates: weight halves every 20 games back
TAU = 80.0                                   # K(n) = K / (1 + n / TAU): the prior fades, slowly
RATE_K = {'PTS': 10, 'REB': 16, 'AST': 10, 'STL': 48, 'BLK': 24, 'FG3M': 16, 'TOV': 20, 'FGA': 6, 'FGM': 12,
          'FTA': 16, 'FTM': 16}              # prior minutes x K the prior rate is worth
FOLLOW = {'BLKA': 'FGA', 'PF': 'REB', 'DD2': 'PTS', 'TD3': 'PTS', 'TECH': 'STL'}   # unfitted stats take this stat's K
OLD_TEAM_MIN, OLD_TEAM_RATE = 0.25, 0.5          # weight of games for a team he has since left
# A late season debut (`return_floor`): 2016-25 logs, .horizon/return-ramp, projections.md "Late debut".
RETURN_MISSED, RETURN_MIN_MPG = 10, 18.0         # team games before his first; last season's minutes to count as a regular
RETURN_SHARE = 0.9                               # x last season's minutes: what a cut preseason line is raised to
WEEK_K, WEEK_R, WEEK_HALF, WEEK_TAU = 16.0, 16.0, 2.0, 40.0   # week clock: prior Km = 16 / (1 + n/40), latest 1 + 16 x 2^(-a/2)


def rate_k(stat):
    return RATE_K.get(stat) or RATE_K[FOLLOW.get(stat, 'PTS')]


def minutes_weights(n):
    """(prior weight, per-game weights OLDEST first) of the projected minutes after n played games."""
    a = np.arange(n - 1, -1, -1, dtype=float)
    return MIN_K / (1 + n / TAU), 1 + MIN_R * 2.0 ** (-a / MIN_HALF)


def week_minutes_weights(n):
    """(prior weight, per-game weights OLDEST first) of the week clock after n played games."""
    a = np.arange(n - 1, -1, -1, dtype=float)
    return WEEK_K / (1 + n / WEEK_TAU), 1 + WEEK_R * 2.0 ** (-a / WEEK_HALF)


def week_minutes(prior_min, mins):
    """Minutes a game over the next few games: the week clock on his played games (minutes, OLDEST first)."""
    mins = np.asarray(mins, float)
    if not len(mins):
        return prior_min or 0.0
    k, w = week_minutes_weights(len(mins))
    return float((k * (prior_min or 0.0) + w @ mins) / (k + w.sum()))


def rate_weights(n):
    """Per-game weights OLDEST first of the per-minute rates after n played games."""
    return 2.0 ** (-np.arange(n - 1, -1, -1, dtype=float) / RATE_HALF)


def return_floor(prior, mins, missed, last_mpg):
    """`prior` with the minutes of an injury year given back. For a late debut (his team had played `missed` games before
    his first) who played more in that first game than the preseason line gave him (`mins`, his games, oldest first; the
    first one decides, so a quiet night later can't switch it off), where that line was cut below RETURN_SHARE of last
    season's: minutes go to that share, per-minute rates unchanged. Anyone else: `prior`."""
    cut = prior.get('MIN') or 0.0
    if (missed < RETURN_MISSED or not last_mpg or last_mpg < RETURN_MIN_MPG or not 0 < cut < RETURN_SHARE * last_mpg
            or not len(mins) or mins[0] < cut):
        return prior
    up = RETURN_SHARE * last_mpg / cut
    return {stat: (v or 0.0) * up for stat, v in prior.items()}


def project(prior, games, totals=None, teams=None):
    """{stat: per game} after his games this season.

    prior  {stat: per game} from the preseason-adjusted line, 'MIN' included.
    games  {stat: array of per-game values, OLDEST first}, 'MIN' required (played games only, minutes > 0); stats in
           `prior` without an array here use `totals`.
    totals {stat: season total}: stats with no game-by-game record (times blocked, technicals: NBA gives totals),
           spread over his games at his season per-minute rate.
    teams  his team in each of those games (same order, one code set): games for a team other than the latest one's
           are down-weighted (OLD_TEAM_MIN / OLD_TEAM_RATE). None = all one team; a None entry = the latest team."""
    mins = np.asarray(games.get('MIN', ()), float)
    n = len(mins)
    m0 = prior.get('MIN') or 0.0
    if not n:
        return dict(prior)
    km, w = minutes_weights(n)
    v = rate_weights(n)
    latest = next((t for t in reversed(teams) if t), None) if teams is not None and len(teams) == n else None
    if latest:   # a game with no team recorded counts as the latest team's
        old = np.array([bool(t) and t != latest for t in teams])
        w = np.where(old, w * OLD_TEAM_MIN, w)
        v = np.where(old, v * OLD_TEAM_RATE, v)
    mpg = (km * m0 + w @ mins) / (km + w.sum())
    vm = v @ mins
    out = {'MIN': mpg}
    for stat, p in prior.items():
        if stat == 'MIN':
            continue
        p = p or 0.0
        if stat in games:
            vx = v @ np.asarray(games[stat], float)
        elif totals is not None and stat in totals:
            vx = (totals[stat] or 0.0) / mins.sum() * vm if mins.sum() else 0.0
        else:
            out[stat] = p
            continue
        k = rate_k(stat) / (1 + n / TAU)
        den = k * m0 + vm
        out[stat] = mpg * (k * p + vx) / den if den > 0 else p
    return out
