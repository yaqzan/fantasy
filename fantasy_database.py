from datetime import datetime

from peewee import AutoField, CharField, DoubleField, FloatField, DateTimeField, IntegerField, DateField, ForeignKeyField, CompositeKey, BooleanField, TextField
from peewee import MySQLDatabase, Model
from fileHelper import date_to_string
from fantasy_config import DB_NAME, DB_CONFIGS

DB = MySQLDatabase(DB_NAME, **DB_CONFIGS)

class BaseModel(Model):
    class Meta:
        database = DB

class Team(BaseModel):
    name = CharField(primary_key=True)
    win_percentage = FloatField(null=True)
    wins = IntegerField(null=True)
    losses = IntegerField(null=True)
    abv = CharField(null=True)
    record_season = CharField(max_length=7, null=True)  # season wins/losses are from, e.g. '2026-27'
    
    class Meta:
        table_name = 'teams'

class Player(BaseModel):
    id = IntegerField(primary_key=True)
    name = CharField()
    team = CharField(null=True)
    # A reported trade NBA's rosters don't show yet (`pull_api_data.py --trade`): the roster pull keeps `team` on it until
    # NBA agrees, then clears it.
    team_pending = CharField(null=True)
    yahoo_id = IntegerField(null=True)   # Yahoo's player id, for the add links (pull_yahoo.py sync)
    fga = IntegerField(null=True)
    fgm = IntegerField(null=True)
    fta = IntegerField(null=True)
    ftm = IntegerField(null=True)
    fg3m = IntegerField(null=True)
    pts = IntegerField(null=True)
    ast = IntegerField(null=True)
    reb = IntegerField(null=True)
    stl = IntegerField(null=True)
    blk = IntegerField(null=True)
    blka = IntegerField(null=True)
    tov = IntegerField(null=True)
    plus_minus = FloatField(null=True)
    dd2 = IntegerField(null=True)
    td3 = IntegerField(null=True)
    fga_5 = IntegerField(null=True)
    fga_3 = IntegerField(null=True)
    fgm_5 = IntegerField(null=True)
    fgm_3 = IntegerField(null=True)
    fta_5 = IntegerField(null=True)
    fta_3 = IntegerField(null=True)
    ftm_5 = IntegerField(null=True)
    ftm_3 = IntegerField(null=True)
    fg3m_5 = IntegerField(null=True)
    fg3m_3 = IntegerField(null=True)
    pts_5 = IntegerField(null=True)
    pts_3 = IntegerField(null=True)
    ast_5 = IntegerField(null=True)
    ast_3 = IntegerField(null=True)
    reb_5 = IntegerField(null=True)
    reb_3 = IntegerField(null=True)
    stl_5 = IntegerField(null=True)
    stl_3 = IntegerField(null=True)
    blk_5 = IntegerField(null=True)
    blk_3 = IntegerField(null=True)
    blka_5 = IntegerField(null=True)
    blka_3 = IntegerField(null=True)
    tov_5 = IntegerField(null=True)
    tov_3 = IntegerField(null=True)
    plus_minus_5 = FloatField(null=True)
    plus_minus_3 = FloatField(null=True)
    dd2_5 = IntegerField(null=True)
    dd2_3 = IntegerField(null=True)
    td3_5 = IntegerField(null=True)
    td3_3 = IntegerField(null=True)
    fga_10 = IntegerField(null=True)
    fgm_10 = IntegerField(null=True)
    fta_10 = IntegerField(null=True)
    ftm_10 = IntegerField(null=True)
    fg3m_10 = IntegerField(null=True)
    pts_10 = IntegerField(null=True)
    ast_10 = IntegerField(null=True)
    reb_10 = IntegerField(null=True)
    stl_10 = IntegerField(null=True)
    blk_10 = IntegerField(null=True)
    blka_10 = IntegerField(null=True)
    tov_10 = IntegerField(null=True)
    plus_minus_10 = FloatField(null=True)
    dd2_10 = IntegerField(null=True)
    td3_10 = IntegerField(null=True)
    pos = CharField(null=True)        # primary position, G/F/C
    positions = CharField(max_length=16, null=True)  # NBA's full listing, e.g. "G-F" (every position he plays)
    gp = IntegerField(null=True)
    pf = IntegerField(null=True)
    pf_5 = IntegerField(null=True)
    pf_3 = IntegerField(null=True)
    pf_10 = IntegerField(null=True)
    tech = IntegerField(null=True)  # technical fouls, from play-by-play (technical_fouls table)
    tech_5 = IntegerField(null=True)
    tech_3 = IntegerField(null=True)
    tech_10 = IntegerField(null=True)
    w = IntegerField(null=True)  # team wins in games the player played
    w_5 = IntegerField(null=True)
    w_3 = IntegerField(null=True)
    w_10 = IntegerField(null=True)
    injured_games_to_miss = IntegerField(null=True)  # his team's games before injured_return (same writer)
    injury_status = CharField(max_length=4, null=True)  # Yahoo's status for him ('O', 'INJ', 'DTD'...), refreshed hourly by pull_yahoo sync; null = healthy
    injured_return = CharField(max_length=16, null=True)  # ESPN's return date, ISO day ('2026-12-26'), copied from injury_reports every snapshot (injury_reports.apply_to_players), or the later one entered with --return; null = no date
    undroppable = IntegerField(null=True)  # legacy, pre-leagues; now per league in league_player_flags
    api_updated_at = DateTimeField(null=True)
    stats_season = CharField(max_length=7, null=True)  # season the totals above are from (game_log.py)
    blka_nba = IntegerField(null=True)     # NBA's times blocked (season / last 5 / last 10) at the last NBA
    blka_nba_3 = IntegerField(null=True)
    blka_nba_5 = IntegerField(null=True)   # pull; ESPN-folded games add theirs on top (game_log.py)
    blka_nba_3 = IntegerField(null=True)
    blka_nba_10 = IntegerField(null=True)

    class Meta:
        table_name = 'players'

class Game(BaseModel):
    id = AutoField()
    team_home = CharField()
    team_away = CharField()
    date = DateField(null=True)

    @classmethod
    def build(cls, team_home, team_away, date):
        game, created = cls.get_or_create(
            team_home=team_home,
            team_away=team_away,
            date=date
        )
        if created:
            print(f"Created NBA Game: ({game.id}) {game.team_home} vs {game.team_away} - {date_to_string(game.date)}")
        return game

    class Meta:
        table_name = 'games'

class League(BaseModel):
    """A fantasy league: its rules live in `settings` (JSON, see leagues.py), its teams in fantasy_teams."""
    id = CharField(primary_key=True, max_length=64)
    name = CharField()
    settings = TextField()
    is_active = BooleanField(default=False)  # the league CLI scripts and header-less requests use
    created_at = DateTimeField(default=datetime.now)

    class Meta:
        table_name = 'leagues'

class FantasyTeam(BaseModel):
    id = AutoField()
    name = CharField()
    abv = CharField(max_length=10, null=True)
    platform_team_id = CharField(max_length=32, null=True)  # the platform's permanent team id; names change
    league = ForeignKeyField(League, backref='teams', column_name='league_id', null=True)
    # Guillotine leagues: the stage the team was knocked out after (None = still in), and the
    # players it held then (JSON names), kept so an elimination can be undone.
    eliminated_stage = IntegerField(null=True)
    released_roster = TextField(null=True)
    # The stage whose elimination was undone: the roster sync never cuts the team for that stage again.
    restored_stage = IntegerField(null=True)
    owner_name = CharField(max_length=64, null=True)  # the manager's name on the platform (Yahoo nickname), for chips
    # Pickups the platform counts this team has made in its week `adds_week` (the league's week number), pull_yahoo.py sync.
    adds_used = IntegerField(null=True)
    season_adds = IntegerField(null=True)   # pickups this season by the platform's count (Yahoo number_of_moves)
    adds_week = IntegerField(null=True)
    pickup_rate = DoubleField(null=True)   # pickups a week to expect, recent weeks weighed more (waiver_bids.pickup_rates)
    # FAAB left and waiver priority (1 = first), from the platform's hourly sync; None = not synced / not shown.
    faab_balance = IntegerField(null=True)
    waiver_priority = IntegerField(null=True)

    class Meta:
        table_name = 'fantasy_teams'
        indexes = ((('league', 'name'), True),)

class FantasyTeamPlayer(BaseModel):
    player_id = ForeignKeyField(Player, backref='fantasy_teams')
    fantasy_team_id = ForeignKeyField(FantasyTeam, backref='players')
    player_name = CharField(null=True)
    fantasy_team_name = CharField(null=True)
    price = IntegerField(null=True)  # auction $ paid, when recorded on the draft board
    il = BooleanField(default=False)  # in the platform's injured-list slot: takes no active spot, plays no games (pull_yahoo.py)

    class Meta:
        table_name = 'fantasy_team_players'
        primary_key = CompositeKey('player_id', 'fantasy_team_id')

class LeaguePlayerFlag(BaseModel):
    """Per-league player flags (injury is NBA-wide and stays on Player)."""
    league = ForeignKeyField(League, column_name='league_id')
    player = ForeignKeyField(Player, column_name='player_id')
    undroppable = BooleanField(default=False)
    # The league platform's position eligibility, e.g. "PG,SG" (pull_yahoo.py); None = NBA's positions.
    positions = CharField(max_length=32, null=True)
    # A free agent still on waivers: the day he clears (pull_yahoo.py). A claim can't land before it; None = free now.
    waiver_until = DateField(null=True)

    class Meta:
        table_name = 'league_player_flags'
        primary_key = CompositeKey('league', 'player')

class TechnicalFoul(BaseModel):
    """Technical fouls per player per game, scanned from play-by-play (pull_technical_fouls.py)."""
    game_id = CharField(max_length=16)
    player_id = IntegerField()
    game_date = DateField()
    count = IntegerField()

    class Meta:
        table_name = 'technical_fouls'
        primary_key = CompositeKey('game_id', 'player_id')

class ScannedGame(BaseModel):
    """Games whose play-by-play has been scanned for technicals, so they are never fetched twice."""
    game_id = CharField(primary_key=True, max_length=16)
    game_date = DateField()
    scanned_at = DateTimeField(default=datetime.now)

    class Meta:
        table_name = 'pbp_scanned_games'

class NbaLineup(BaseModel):
    """One rostered player in one regular-season game, from the NBA's daily lineups JSON (nba_rotation.py):
    Active / Inactive and starter as last seen. game_lines holds only games played, so this is where
    "was Active but did not play" and "started" live."""
    game_id = CharField(max_length=16)
    player_id = IntegerField()
    game_date = DateField(index=True)
    team = CharField(max_length=8)
    active = BooleanField()
    starter = BooleanField()
    lineup_status = CharField(max_length=12, null=True)  # 'Expected' / 'Confirmed'
    game_status = IntegerField()                         # 1 not started, 2 live, 3 final
    updated_at = DateTimeField(default=datetime.now)

    class Meta:
        table_name = 'nba_lineups'
        primary_key = CompositeKey('game_id', 'player_id')


class RotationPick(BaseModel):
    """What nba_rotation.py said about a player before tip-off, kept to score it against game_lines
    (rotation_score.py). Rewritten each refresh until the game starts, then frozen."""
    game_date = DateField()
    player_id = IntegerField()
    team = CharField(max_length=8)
    p_play = FloatField()
    base = FloatField(null=True)
    mif = FloatField(null=True)      # minutes if he plays
    opp = FloatField(null=True)      # the injury terms of mif
    opp_week = FloatField(null=True) # mif's delta vs the week clock (MIN_week)
    week_mif = FloatField(null=True) # MIN_week + opp_week: the minutes the Tonight tab shows (nba_rotation.week_mif)
    rate_pct = FloatField(null=True) # % lift in his FPTS/min from teammates out (nba_rotation.RATE_PER_10)
    exp = FloatField(null=True)      # team-normalised expected minutes
    starter = BooleanField()
    lineup_status = CharField(max_length=12, null=True)
    injury_status = CharField(max_length=8, null=True)
    logged_at = DateTimeField(default=datetime.now)

    class Meta:
        table_name = 'rotation_picks'
        primary_key = CompositeKey('game_date', 'player_id')


class InjuryReport(BaseModel):
    """One player in one daily snapshot of ESPN's injuries feed (injury_reports.py): status and the stated return date,
    kept day by day so estimate-vs-actual return can be scored (injury_score.py). player_id = our NBA id by name match
    (null when no match)."""
    snapshot_date = DateField()
    espn_id = IntegerField()
    player_id = IntegerField(null=True, index=True)
    name = CharField(max_length=64)
    team = CharField(max_length=8, null=True)
    status = CharField(max_length=16)                    # 'Out' / 'Day-To-Day'
    fantasy_status = CharField(max_length=8, null=True)  # 'OUT' / 'GTD' / 'OFS'
    return_date = DateField(null=True)
    injury_type = CharField(max_length=32, null=True)    # 'Hamstring'
    detail = CharField(max_length=64, null=True)
    side = CharField(max_length=16, null=True)
    comment = CharField(max_length=500, null=True)       # ESPN's shortComment
    reported = DateTimeField(null=True)                  # when ESPN's note was written
    source = CharField(max_length=8, default='espn')
    fetched_at = DateTimeField(default=datetime.now)

    class Meta:
        table_name = 'injury_reports'
        primary_key = CompositeKey('snapshot_date', 'espn_id')


class ReportedReturn(BaseModel):
    """A return date from reporters, entered by hand (`pull_api_data.py --return`) while ESPN's is stale: injury_reports reads
    it over ESPN's until ESPN's date reaches it, he plays, or it is cleared. `injury_reports` rows stay as ESPN wrote them."""
    player_id = IntegerField(primary_key=True)
    return_date = DateField()
    entered = DateField()                                # Eastern day it was entered: a game after it ends the entry

    class Meta:
        table_name = 'reported_returns'


class DepthChart(BaseModel):
    """One slot of ESPN's editorial depth chart in one daily snapshot (depth_charts.py): team, position, rank (0 =
    starter). role_minutes uses it as a prior for who succeeds an absent player."""
    snapshot_date = DateField(index=True)
    team = CharField(max_length=8)
    pos = CharField(max_length=4)
    rank = IntegerField()
    espn_id = IntegerField()
    player_id = IntegerField(null=True)
    name = CharField(max_length=64)
    fetched_at = DateTimeField(default=datetime.now)

    class Meta:
        table_name = 'depth_charts'
        primary_key = CompositeKey('snapshot_date', 'team', 'pos', 'rank')


class DailyPlayerStats(BaseModel):
    player_id = ForeignKeyField(Player, backref='daily_stats')
    player_name = CharField()
    team = CharField(null=True)
    game_date = DateField()
    game_id = CharField(null=True)
    matchup = CharField(null=True)
    minutes = IntegerField(null=True)
    fgm = IntegerField(null=True)
    fga = IntegerField(null=True)
    fg_pct = FloatField(null=True)
    fg3m = IntegerField(null=True)
    fg3a = IntegerField(null=True)
    fg3_pct = FloatField(null=True)
    ftm = IntegerField(null=True)
    fta = IntegerField(null=True)
    ft_pct = FloatField(null=True)
    oreb = IntegerField(null=True)
    dreb = IntegerField(null=True)
    reb = IntegerField(null=True)
    ast = IntegerField(null=True)
    stl = IntegerField(null=True)
    blk = IntegerField(null=True)
    tov = IntegerField(null=True)
    pf = IntegerField(null=True)
    pts = IntegerField(null=True)
    plus_minus = IntegerField(null=True)
    fantasy_points = FloatField(null=True)
    created_at = DateTimeField()

    class Meta:
        table_name = 'daily_player_stats'
        primary_key = CompositeKey('player_id', 'game_date', 'game_id')


class PlayerSeason(BaseModel):
    """A player's regular-season totals for one past season (nba_api leaguedashplayerstats), the
    history projections are built from (pull_history.py)."""
    season = CharField(max_length=7)          # '2025-26'
    player_id = IntegerField()
    name = CharField()
    team = CharField(max_length=8, null=True)  # abbreviation of his last team that season
    age = FloatField(null=True)
    gp = IntegerField()
    min = FloatField()
    pts = IntegerField()
    reb = IntegerField()
    ast = IntegerField()
    stl = IntegerField()
    blk = IntegerField()
    fg3m = IntegerField()
    tov = IntegerField()
    fgm = IntegerField()
    fga = IntegerField()
    ftm = IntegerField()
    fta = IntegerField()
    blka = IntegerField()
    pf = IntegerField()
    dd2 = IntegerField()
    td3 = IntegerField()
    w = IntegerField()
    tech = IntegerField(null=True)             # technical fouls (Fantrax, pull_fantrax.py techs)

    class Meta:
        table_name = 'player_seasons'
        primary_key = CompositeKey('season', 'player_id')


class PlayerProjection(BaseModel):
    """One source's projection of a player's season (per-game line and games). NBA-wide."""
    season = CharField(max_length=7)          # the projected season, '2026-27'
    source = CharField(max_length=32)         # 'espn', 'model', a research source...
    player_id = IntegerField()
    name = CharField()
    gp = FloatField(null=True)
    min = FloatField(null=True)               # per game, like every stat below
    pts = FloatField(null=True)
    reb = FloatField(null=True)
    ast = FloatField(null=True)
    stl = FloatField(null=True)
    blk = FloatField(null=True)
    fg3m = FloatField(null=True)
    tov = FloatField(null=True)
    fgm = FloatField(null=True)
    fga = FloatField(null=True)
    ftm = FloatField(null=True)
    fta = FloatField(null=True)
    blka = FloatField(null=True)
    pf = FloatField(null=True)
    tech = FloatField(null=True)
    dd2 = FloatField(null=True)
    td3 = FloatField(null=True)
    # Filled by the 'model' source, used to weigh sources by player type (projections.py):
    age = FloatField(null=True)               # age during the projected season
    exp = IntegerField(null=True)             # NBA seasons before it
    prev_team = CharField(max_length=8, null=True)  # abbreviation of last season's team
    updated_at = DateTimeField(default=datetime.now)

    class Meta:
        table_name = 'player_projections'
        primary_key = CompositeKey('season', 'source', 'player_id')


class ProjectionAdjustment(BaseModel):
    """The owner's own read on a player's projection: production and games scaled, applied after
    the sources are combined."""
    season = CharField(max_length=7)
    player_id = IntegerField()
    production = FloatField(default=1.0)      # scales every counting stat and minutes
    games = FloatField(null=True)             # replaces projected games when set
    note = CharField(null=True)
    updated_at = DateTimeField(default=datetime.now)

    class Meta:
        table_name = 'projection_adjustments'
        primary_key = CompositeKey('season', 'player_id')


class GameLine(BaseModel):
    """One player's line in one regular-season game: the history season / last-5 / last-10 totals
    are computed from (game_log.py). source 'nba' (the official game log, written by every NBA pull)
    or 'espn' (folded in when ESPN calls the game final, replaced once the NBA has it)."""
    player_id = IntegerField()
    game_date = DateField()
    season = CharField(max_length=7)
    source = CharField(max_length=4)
    game_id = CharField(max_length=16)        # the source's own game id
    team = CharField(max_length=8, null=True)
    w = IntegerField(null=True)
    min = IntegerField(null=True)
    fga = IntegerField(); fgm = IntegerField(); fta = IntegerField(); ftm = IntegerField()
    fg3m = IntegerField(); pts = IntegerField(); ast = IntegerField(); reb = IntegerField()
    stl = IntegerField(); blk = IntegerField(); tov = IntegerField(); pf = IntegerField()
    plus_minus = IntegerField(null=True)
    blka = IntegerField(null=True)            # ESPN rows only; NBA's comes as totals (Player.blka_nba)
    tech = IntegerField(null=True)            # ESPN rows only; NBA's is the technical_fouls scan

    class Meta:
        table_name = 'game_lines'
        primary_key = CompositeKey('player_id', 'game_date')
        indexes = ((('season', 'game_date'), False),)


class PreseasonLine(GameLine):
    """One player's line in one preseason game (the NBA's 'Pre Season' game log, game_log.store_preseason).
    Kept apart from game_lines so it never reaches season totals; the player card shows it, and
    projections.md "Preseason signal" says how much it predicts."""
    matchup = CharField(max_length=16, null=True)  # NBA's "DEN vs. LAL" / "DEN @ LAL"

    class Meta:
        table_name = 'preseason_lines'


class TeamProjection(BaseModel):
    """One source's projected regular-season wins for a team. source 'owner' holds the owner's
    adjustment in wins (added to the index), not a projection."""
    season = CharField(max_length=7)
    source = CharField(max_length=32)
    team = CharField()                        # full name, as in `teams`
    wins = FloatField()
    url = CharField(max_length=512, null=True)
    updated_at = DateTimeField(default=datetime.now)

    class Meta:
        table_name = 'team_projections'
        primary_key = CompositeKey('season', 'source', 'team')


class TradeOffer(BaseModel):
    """Offer board (trade_board.py): the owner's status for one offer, keyed by trade_board.offer_key(partner, give, get).
    open / offered (sent, waiting) / declined (the owner ticked it) / accepted (seen on the rosters). The offers themselves
    are rebuilt, not stored. sent_*: what the partner saw when it was marked offered (trade_board.partner_bars learns each
    manager's bar from them: offered then declined = they said no)."""
    league = CharField(max_length=64, column_name='league_id')
    key = CharField(max_length=40)
    status = CharField(max_length=12)
    partner = CharField(max_length=10, null=True)
    give_names = TextField(null=True, column_name='give')   # JSON names, for reading the table by hand
    get_names = TextField(null=True, column_name='get')     # (not `get`: that would hide Model.get)
    updated = DateTimeField(default=datetime.now)
    sent_at = DateTimeField(null=True)
    sent_share = FloatField(null=True)     # their gain in the room's view / what they give (market.they / market.get)
    sent_market = TextField(null=True)     # JSON market dict at send time (they, give, get)

    class Meta:
        table_name = 'trade_offers'
        primary_key = CompositeKey('league', 'key')


class WaiverBid(BaseModel):
    """A winning waiver bid this season (the platforms show no losing bids): who paid what for whom, and when.
    waiver_bids.py prices a bid from them."""
    league = CharField(max_length=64, column_name='league_id')
    team = ForeignKeyField(FantasyTeam, column_name='fantasy_team_id', object_id_name='team_id', null=True, on_delete='SET NULL')
    team_name = CharField()
    player = ForeignKeyField(Player, column_name='player_id', null=True)
    player_name = CharField()
    bid = IntegerField()
    day = DateField()

    class Meta:
        table_name = 'waiver_bids'
        indexes = ((('league', 'player_name', 'day'), True),)


class MatchupResult(BaseModel):
    """A finished head-to-head week as the platform records it (pull_yahoo.py sync, pull_fantrax.py rosters): one row per
    team per week. w/l/t is the matchup's result, the unit the platforms' standings count; score is the team's FPTS
    (points leagues) or category points (categories won, a tie half). Summed over a span it gives the real record."""
    league = CharField(max_length=64, column_name='league_id')
    week = IntegerField()
    team = ForeignKeyField(FantasyTeam, column_name='fantasy_team_id', object_id_name='team_id', on_delete='CASCADE')
    opponent = ForeignKeyField(FantasyTeam, column_name='opponent_id', object_id_name='opponent_id', null=True,
                               on_delete='SET NULL')
    w = IntegerField()
    l = IntegerField()  # noqa: E741
    t = IntegerField()
    score = FloatField(null=True)
    opp_score = FloatField(null=True)

    class Meta:
        table_name = 'matchup_results'
        indexes = ((('league', 'week', 'team'), True),)

    @classmethod
    def store(cls, league, rows, apply):
        """rows: [{week, team, opponent, w, l, t, score, opp_score}] for one league (teams are FantasyTeam). New weeks are
        added and a changed one (a stat correction) is updated: the platform is the record. Prints what changes."""
        have = {(r.week, r.team_id): r for r in cls.select().where(cls.league == league.id)}
        fields = ('opponent_id', 'w', 'l', 't', 'score', 'opp_score')
        new = changed = 0
        for row in rows:
            want = {'opponent_id': row['opponent'].id if row['opponent'] else None,
                    **{k: row[k] for k in fields[1:]}}
            old = have.get((row['week'], row['team'].id))
            if old is None:
                new += 1
                if apply:
                    cls.create(league=league.id, week=row['week'], team=row['team'].id, **want)
            elif any(getattr(old, k) != v for k, v in want.items()):
                changed += 1
                if apply:
                    cls.update(**want).where(cls.id == old.id).execute()
        weeks = sorted({r['week'] for r in rows})
        print(f'  results: {len(rows)} team-weeks' + (f' (weeks {weeks[0]}-{weeks[-1]})' if weeks else '')
              + f', {new} new, {changed} changed')


ALL_MODELS = [Team, Player, Game, League, FantasyTeam, FantasyTeamPlayer, LeaguePlayerFlag, TechnicalFoul,
              ScannedGame, DailyPlayerStats, PlayerSeason, PlayerProjection, ProjectionAdjustment, TeamProjection,
              GameLine, PreseasonLine, NbaLineup, RotationPick, InjuryReport, ReportedReturn, DepthChart, TradeOffer,
              WaiverBid, MatchupResult]
