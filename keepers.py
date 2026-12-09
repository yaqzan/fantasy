"""Who on my roster is too good to drop, calculated (owner 2026-12-08: "so we're not relying on a manual don't drop tag").

A player is kept when ANY of these holds:
- the platform says so or the owner tagged him (`league_player_flags.undroppable`: Yahoo's can't-cut, hand flags). Those always
  win and are never cleared here.
- his keep value is at least LINE_X x the best free agent: keep value = the higher of his projected FPTS/g and his last-10 FPTS/g
  (owner: "Spencer is actually good, look at his recent games"; last-10 only with at least RECENT_MIN_GP games in it); the best
  free agent = the best healthy one NOT on waivers, by projection (a waiver player goes to a FAAB bid, nobody streams him).
- he has played fewer than NEW_TEAM_GAMES for the team he plays for now (owner: "Green is an experiment because he just got
  traded"): his numbers describe his old role.
LINE_X was set on the owner's calls of 2026-12-08 (Green 33.5 projected is a streamer, Bailey/Spencer by recent form are not),
not fitted: Yahoo gives no league transaction log to fit it to. Points leagues only (a category league has no FPTS line);
elsewhere only the flags.
Used by the week plan (claim_planner), the Pickup Desk (lineup_optimizer) and the offer board (trade_board: its scrubs).
"""
from __future__ import annotations

LINE_X = 1.25
RECENT_MIN_GP = 5
NEW_TEAM_GAMES = 5


def keep_value(s):
    """max(projected, last-10) FPTS/g from a league_player_stats line."""
    proj = float(s.get('FPTS_projected') or 0.0)
    recent = float(s.get('FPTS_10') or 0.0) if (s.get('GP_10') or 0) >= RECENT_MIN_GP else 0.0
    return max(proj, recent)


def new_team_games(names, season=None):
    """{name: games for his current team} for players traded this season: his game log (`game_lines`) changes team, or the
    roster's team (`players.team`) is not the team of his last game (traded, not yet played for them: 0). Others left out."""
    from fantasy_database import GameLine, Player, Team
    from player_stats import TEAM_DICT
    from projections import season_label
    season = season or season_label()
    alias = {'PHO': 'PHX', 'BRK': 'BKN', 'CHO': 'CHA'}   # `teams` (Basketball-Reference codes) -> the game log's
    abv = {t.name: alias.get(t.abv, t.abv) for t in Team.select(Team.name, Team.abv)}
    rows = {p.id: p for p in Player.select(Player.id, Player.name, Player.team).where(Player.name.in_(list(names) or ['']))}
    by_player = {}
    for r in (GameLine.select(GameLine.player_id, GameLine.game_date, GameLine.team)
              .where((GameLine.player_id.in_(list(rows) or [0])) & (GameLine.season == season)).order_by(GameLine.game_date)):
        by_player.setdefault(r.player_id, []).append(r.team)
    out = {}
    for pid, teams in by_player.items():
        now = abv.get(TEAM_DICT.get(rows[pid].team, rows[pid].team))
        if now and now != teams[-1]:
            out[rows[pid].name] = 0
            continue
        n = 0
        for t in reversed(teams):
            if t != teams[-1]:
                break
            n += 1
        if n < len(teams):   # an earlier game was for someone else
            out[rows[pid].name] = n
    return out


def keep_rule(league, stats=None):
    """{'line', 'reference': [name, fpg], 'keep': {name: reason}} for my roster (IL included). `stats`: a
    league_player_stats dict to reuse."""
    from fantasy_database import FantasyTeam, FantasyTeamPlayer
    from fantasy_team_helper import get_all_my_team_players, get_injured_players, get_undroppable_players, get_waiver_dates
    from player_stats import league_player_stats
    flags = set(get_undroppable_players(league))
    mine = list(dict.fromkeys(get_all_my_team_players(league)))
    out = {'line': None, 'reference': None, 'keep': {p: 'flag' for p in mine if p in flags}}
    if not league.is_points:
        return out
    stats = stats if stats is not None else league_player_stats(league)
    owned = {p.player_name for t in FantasyTeam.select().where(FantasyTeam.league == league.id)
             for p in FantasyTeamPlayer.select().where(FantasyTeamPlayer.fantasy_team_id == t.id)}
    waivers, hurt = get_waiver_dates(league), set(get_injured_players())
    pool = sorted(((float(s.get('FPTS_projected') or 0.0), p) for p, s in stats.items()
                   if p not in owned and p not in waivers and p not in hurt and (s.get('GP') or 0) > 0), reverse=True)
    if not pool:
        return out
    best_fpg, best = pool[0]
    line = best_fpg * LINE_X
    out.update(line=round(line, 1), reference=[best, round(best_fpg, 1)])
    moved = new_team_games(mine)
    for p in mine:
        v = keep_value(stats.get(p, {}))
        if v >= line:
            out['keep'].setdefault(p, f'{v:.1f} FPTS/g')
        elif p in moved and moved[p] < NEW_TEAM_GAMES:
            out['keep'].setdefault(p, f'new team: {moved[p]} of {NEW_TEAM_GAMES} games')
    return out


def undroppable(league, stats=None):
    """The flags plus everyone keep_rule keeps: what no drop of mine may touch."""
    from fantasy_team_helper import get_undroppable_players
    return set(get_undroppable_players(league)) | set(keep_rule(league, stats)['keep'])
