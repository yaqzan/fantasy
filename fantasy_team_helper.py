"""
Fantasy team helper functions, all scoped to one league (a leagues.LeagueConfig).
Handles the league's matchup schedule and its teams' rosters.
"""
import json
from datetime import datetime, date, timedelta
from fantasy_database import DB, FantasyTeam, FantasyTeamPlayer, Player, LeaguePlayerFlag


def string_to_date(value):
    return datetime.strptime(value, '%Y-%m-%d').date()


def _week_end(schedule, index):
    """Last day of schedule[index]: the day before the next week starts, else 7 days."""
    week_start = string_to_date(schedule[index][0])
    if index + 1 < len(schedule):
        return string_to_date(schedule[index + 1][0]) - timedelta(days=1)
    return week_start + timedelta(days=6)


def get_week_info_from_schedule(league, week_start_param):
    """
    Week information for a week start date in the league's schedule.

    :param league: leagues.LeagueConfig
    :param str week_start_param: Week start date in 'YYYY-MM-DD' format
    :return: tuple: (week_start, week_end, opponent) or (None, None, None) if not found
    """
    schedule = league.schedule
    for i, (start, opponent) in enumerate(schedule):
        if start == week_start_param:
            return string_to_date(start), _week_end(schedule, i), opponent or None
    return None, None, None


def get_current_fantasy_week_dates(league, target_date=None):
    """
    The fantasy week containing target_date (default today): (week_start, week_end, opponent).

    Before the season: the first week. Between weeks: the next one. After the season: the last.
    With no schedule yet: the Monday-Sunday week around target_date, with no opponent.
    """
    target = string_to_date(target_date) if target_date else date.today()
    schedule = league.schedule
    if not schedule:
        week_start = target - timedelta(days=target.weekday())
        return week_start, week_start + timedelta(days=6), None
    for i, (start, opponent) in enumerate(schedule):
        week_end = _week_end(schedule, i)
        if target <= week_end:
            return string_to_date(start), week_end, opponent or None
    start, opponent = schedule[-1]
    return string_to_date(start), _week_end(schedule, len(schedule) - 1), opponent or None


def get_next_week_dates(league, week_start):
    """(start, end) of the week after the one starting on week_start, or (None, None)."""
    schedule = league.schedule
    key = week_start.strftime('%Y-%m-%d') if hasattr(week_start, 'strftime') else week_start
    for i, (start, _) in enumerate(schedule):
        if start == key and i + 1 < len(schedule):
            return string_to_date(schedule[i + 1][0]), _week_end(schedule, i + 1)
    return None, None


def league_team_ids(league):
    return [t.id for t in FantasyTeam.select(FantasyTeam.id).where(FantasyTeam.league == league.id)]


def get_team_by_abv(league, abv):
    return FantasyTeam.get_or_none((FantasyTeam.league == league.id) & (FantasyTeam.abv == abv))


def eliminate_team(team, stage):
    """Guillotine: the team is out after `stage` and its players are free agents. The roster and each auction price are
    kept on the team for restore_team. Returns the players' names."""
    roster = [(ftp.player_name, ftp.price) for ftp in
              FantasyTeamPlayer.select().where(FantasyTeamPlayer.fantasy_team_id == team.id)]
    with FantasyTeam._meta.database.atomic():
        team.eliminated_stage = int(stage)
        team.released_roster = json.dumps(roster)
        team.save()
        FantasyTeamPlayer.delete().where(FantasyTeamPlayer.fantasy_team_id == team.id).execute()
    return [name for name, _ in roster]


def restore_team(league, team):
    """Undo eliminate_team: the team is back in with the players it held then, except those another team in the league
    has picked up since. The roster sync won't cut it for that stage again. Returns (restored, skipped) names."""
    taken = set(get_all_taken_players(league))
    restored, skipped = [], []
    with FantasyTeam._meta.database.atomic():
        for entry in json.loads(team.released_roster or '[]'):
            name, price = entry if isinstance(entry, list) else (entry, None)   # older eliminations kept names only
            player = Player.get_or_none(Player.name == name)
            if player is None or name in taken:
                skipped.append(name)
                continue
            FantasyTeamPlayer.create(player_id=player, fantasy_team_id=team, player_name=name,
                                     fantasy_team_name=team.name, price=price)
            restored.append(name)
        team.restored_stage = team.eliminated_stage or team.restored_stage
        team.eliminated_stage = None
        team.released_roster = None
        team.save()
    return restored, skipped


def _team_players(team, healthy_only):
    query = (Player
             .select()
             .join(FantasyTeamPlayer, on=(Player.id == FantasyTeamPlayer.player_id))
             .where(FantasyTeamPlayer.fantasy_team_id == team.id))
    if healthy_only:
        query = query.where(Player.injury_status.is_null() | Player.injury_status.not_in(OUT_STATUSES))
    return [player.name for player in query]


def get_all_my_team_players(league):
    """Every player on my team in this league, injured included."""
    team = get_team_by_abv(league, league.my_team)
    return _team_players(team, healthy_only=False) if team else []


def my_il_players(league):
    """My players sitting in the platform's injured-list slot (they hold no active spot and play no games)."""
    team = get_team_by_abv(league, league.my_team)
    if not team:
        return set()
    return {ftp.player_name for ftp in FantasyTeamPlayer.select().where(
        (FantasyTeamPlayer.fantasy_team_id == team.id) & (FantasyTeamPlayer.il == True))}  # noqa: E712


def claims_left(league, week_start, team_abv=None):
    """Pickups a team (default mine) has left in the week starting `week_start`: the league's claims_per_week, less what
    the platform says it has used when its count is for that week (pull_yahoo.py sync); Fantrax leagues ask Fantrax
    for the current week's remaining claims (fantrax_canon.claims_remaining); else the full allowance."""
    per_week = league.claims_per_week
    team = get_team_by_abv(league, team_abv or league.my_team)
    if team and league.platform == 'fantrax' and str(week_start) == str(get_current_fantasy_week_dates(league)[0]):
        # Fantrax says what is left itself (current period only); any other week, or no answer: the full allowance
        import fantrax_canon
        left = fantrax_canon.claims_remaining(league, team.platform_team_id)
        if left is not None:
            return min(left, per_week)
    if not team or team.adds_used is None or not team.adds_week:
        return per_week
    starts = sorted(s for s, _ in league.schedule)
    key = week_start.isoformat() if hasattr(week_start, 'isoformat') else str(week_start)
    if key in starts and starts.index(key) + 1 == team.adds_week:
        return max(per_week - team.adds_used, 0)
    return per_week


def get_all_taken_players(league):
    """Every player on any team in this league."""
    team_ids = league_team_ids(league)
    if not team_ids:
        return []
    return [ftp.player_name for ftp in FantasyTeamPlayer.select(FantasyTeamPlayer.player_name)
            .where(FantasyTeamPlayer.fantasy_team_id.in_(team_ids))]


def get_undroppable_players(league):
    return [flag.player.name for flag in LeaguePlayerFlag.select(LeaguePlayerFlag, Player)
            .join(Player).where((LeaguePlayerFlag.league == league.id) & (LeaguePlayerFlag.undroppable == True))]  # noqa: E712


def league_positions(league):
    """{player name: positions} the league's platform lists (pull_yahoo.py); players without an
    import fall back to NBA's positions (player_stats.nba_positions)."""
    rows = (LeaguePlayerFlag.select(LeaguePlayerFlag.positions, Player.name).join(Player)
            .where((LeaguePlayerFlag.league == league.id) & LeaguePlayerFlag.positions.is_null(False)))
    return {row.player.name: tuple(p for p in row.positions.split(',') if p) for row in rows}


def set_league_flags(league, player_id, **fields):
    """Upsert one player's per-league flags, touching only `fields` (undroppable, positions)."""
    updated = (LeaguePlayerFlag.update(**fields)
               .where((LeaguePlayerFlag.league == league.id) & (LeaguePlayerFlag.player == player_id)).execute())
    if not updated and not LeaguePlayerFlag.select().where((LeaguePlayerFlag.league == league.id)
                                                           & (LeaguePlayerFlag.player == player_id)).exists():
        LeaguePlayerFlag.create(league=league.id, player=player_id, **fields)


def get_waiver_ids(league):
    """{player id: the day he clears waivers} for this league's players still on waivers (get_waiver_dates, by id)."""
    rows = (LeaguePlayerFlag.select(LeaguePlayerFlag.player, LeaguePlayerFlag.waiver_until)
            .where((LeaguePlayerFlag.league == league.id) & LeaguePlayerFlag.waiver_until.is_null(False)
                   & (LeaguePlayerFlag.waiver_until >= date.today())))
    return {r.player_id: r.waiver_until for r in rows}


def get_waiver_dates(league):
    """{player name: the day he clears waivers} for this league's players still on waivers."""
    rows = (LeaguePlayerFlag.select(Player.name, LeaguePlayerFlag.waiver_until).join(Player)
            .where((LeaguePlayerFlag.league == league.id) & LeaguePlayerFlag.waiver_until.is_null(False)
                   & (LeaguePlayerFlag.waiver_until >= date.today())))
    return {r.player.name: r.waiver_until for r in rows}


# Yahoo statuses for a player who may play his next game -> assumed chance he does. Not calibrated: no status history is kept.
DAY_TO_DAY_CHANCE = {'P': 0.9, 'Q': 0.5, 'DTD': 0.5, 'GTD': 0.5, 'D': 0.2}


OUT_STATUSES = ('O', 'INJ', 'OFS')   # OFS = Yahoo's out for season (Simmons, Hukporti, Veesaar 2026-12-08)


def get_injured_players():
    """Players Yahoo lists Out (NBA-wide, not per league; pull_yahoo sync, hourly)."""
    return [player.name for player in Player.select(Player.name).where(Player.injury_status.in_(OUT_STATUSES))]


def espn_day_to_day(day=None):
    """{player id: 'DTD'} for players ESPN's injury report lists Day-To-Day or a game-time decision (its Out-with-a-date
    rows are not here: Yahoo's O/INJ owns "out"). The one rule behind the Tonight tab, the role model and the optimizer
    (owner 2026-11-09: trust ESPN's report; a player not on it is healthy)."""
    try:
        import injury_reports
        reports = injury_reports.latest(day)
    except Exception as e:
        print(f'espn_day_to_day: {e}')
        return {}
    return {pid: 'DTD' for pid, r in reports.items()
            if r.get('status') == 'Day-To-Day' or (r.get('status') == 'Out' and r.get('fantasy_status') == 'GTD')}


def get_day_to_day_players(day=None):
    """{name: chance he plays his next game} for the players Yahoo or ESPN lists day-to-day (Yahoo's tag wins)."""
    out = {player.name: DAY_TO_DAY_CHANCE[player.injury_status] for player in
           Player.select(Player.name, Player.injury_status).where(Player.injury_status.in_(list(DAY_TO_DAY_CHANCE)))}
    espn = espn_day_to_day(day)
    if espn:
        for p in Player.select(Player.id, Player.name, Player.injury_status).where(Player.id.in_(list(espn))):
            if not p.injury_status:
                out[p.name] = DAY_TO_DAY_CHANCE['DTD']
    return out


def get_available_players(league, player_stats):
    """Players not on any team in this league and not injured."""
    taken = set(get_all_taken_players(league))
    injured = set(get_injured_players())
    return {name for name in player_stats if name not in taken and name not in injured}
