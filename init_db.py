"""Create the MySQL database and every table, and upgrade an older one. Safe to re-run.

    python init_db.py

Upgrades are additive (new tables, new columns, the per-league team index, missing NBA teams); nothing
is dropped or overwritten. An install from before leagues existed (teams with no league, a league.json with
`my_team` + `schedule`) is imported once as its own league, keeping the old hard-coded rules.
"""
import json
import os

from peewee import MySQLDatabase, IntegerField, CharField, TextField, BooleanField, DateField, DateTimeField, DoubleField, FloatField

from fantasy_config import DB_NAME, DB_CONFIGS

ROOT = os.path.dirname(os.path.abspath(__file__))

# The rules fantasy_config.py hard-coded before leagues existed (2025-26 season).
LEGACY_SETTINGS = {
    'season': '2025-26',
    'num_teams': 14,
    'categories': ['PTS', 'FG3M', 'AST', 'TOV', 'REB', 'STL', 'BLK', 'PF', 'TS%', 'NFT', 'PLUS_MINUS'],
    'roster': {'size': 14, 'active': 11, 'daily_lineups': False,
               'slots': ['G', 'G', 'F', 'F', 'C'] + ['UTIL'] * 6},
    'draft': {'type': 'auction', 'budget': 200, 'date': ''},
    'waivers': {'claims_per_week': 1},
}


def upgrade_schema(DB):
    from playhouse.migrate import MySQLMigrator, migrate
    migrator = MySQLMigrator(DB)
    ops = []
    player_cols = {c.name for c in DB.get_columns('players')}
    for col in ('tech', 'tech_5', 'tech_10', 'w', 'w_5', 'w_10', 'blka_nba', 'blka_nba_5', 'blka_nba_10'):
        if col not in player_cols:
            ops.append(migrator.add_column('players', col, IntegerField(null=True)))
    from fantasy_config import API_ATTRIBUTES  # the last-3 window (added after 5 / 10): one column per counting stat
    for col in [f'{a.lower()}_3' for a in API_ATTRIBUTES] + ['blka_nba_3', 'plus_minus_3']:
        if col not in player_cols:
            ops.append(migrator.add_column('players', col, FloatField(null=True) if col == 'plus_minus_3' else IntegerField(null=True)))
    if 'stats_season' not in player_cols:
        ops.append(migrator.add_column('players', 'stats_season', CharField(max_length=7, null=True)))
    if 'player_seasons' in DB.get_tables() and 'tech' not in {c.name for c in DB.get_columns('player_seasons')}:
        ops.append(migrator.add_column('player_seasons', 'tech', IntegerField(null=True)))
    if 'record_season' not in {c.name for c in DB.get_columns('teams')}:
        ops.append(migrator.add_column('teams', 'record_season', CharField(max_length=7, null=True)))
    team_cols = {c.name for c in DB.get_columns('fantasy_teams')}
    if 'league_id' not in team_cols:
        ops.append(migrator.add_column('fantasy_teams', 'league_id', CharField(max_length=64, null=True)))
    if 'eliminated_stage' not in team_cols:
        ops.append(migrator.add_column('fantasy_teams', 'eliminated_stage', IntegerField(null=True)))
    if 'owner_name' not in team_cols:
        ops.append(migrator.add_column('fantasy_teams', 'owner_name', CharField(max_length=64, null=True)))
    if 'adds_used' not in team_cols:
        ops.append(migrator.add_column('fantasy_teams', 'adds_used', IntegerField(null=True)))
        ops.append(migrator.add_column('fantasy_teams', 'adds_week', IntegerField(null=True)))
    if 'season_adds' not in team_cols:
        ops.append(migrator.add_column('fantasy_teams', 'season_adds', IntegerField(null=True)))
    if 'pickup_rate' not in team_cols:
        ops.append(migrator.add_column('fantasy_teams', 'pickup_rate', DoubleField(null=True)))
    if 'rotation_picks' in DB.get_tables() and 'rate_pct' not in {c.name for c in DB.get_columns('rotation_picks')}:
        ops.append(migrator.add_column('rotation_picks', 'rate_pct', FloatField(null=True)))
    for col in ('opp_week', 'week_mif'):
        if 'rotation_picks' in DB.get_tables() and col not in {c.name for c in DB.get_columns('rotation_picks')}:
            ops.append(migrator.add_column('rotation_picks', col, FloatField(null=True)))
    if 'il' not in {c.name for c in DB.get_columns('fantasy_team_players')}:
        ops.append(migrator.add_column('fantasy_team_players', 'il', BooleanField(default=False)))
    for col in ('faab_balance', 'waiver_priority'):
        if col not in team_cols:
            ops.append(migrator.add_column('fantasy_teams', col, IntegerField(null=True)))
    if 'yahoo_id' not in player_cols:
        ops.append(migrator.add_column('players', 'yahoo_id', IntegerField(null=True)))
    if 'team_pending' not in player_cols:
        ops.append(migrator.add_column('players', 'team_pending', CharField(max_length=255, null=True)))
    if 'released_roster' not in team_cols:
        ops.append(migrator.add_column('fantasy_teams', 'released_roster', TextField(null=True)))
    if 'restored_stage' not in team_cols:
        ops.append(migrator.add_column('fantasy_teams', 'restored_stage', IntegerField(null=True)))
    if 'fantrax_team_id' in team_cols and 'platform_team_id' not in team_cols:  # named for Fantrax until Yahoo
        ops.append(migrator.rename_column('fantasy_teams', 'fantrax_team_id', 'platform_team_id'))
    elif 'platform_team_id' not in team_cols:
        ops.append(migrator.add_column('fantasy_teams', 'platform_team_id', CharField(max_length=32, null=True)))
    if 'positions' not in player_cols:
        ops.append(migrator.add_column('players', 'positions', CharField(max_length=16, null=True)))
    if 'injured_return' not in {c.name for c in DB.get_columns('players')}:
        ops.append(migrator.add_column('players', 'injured_return', CharField(max_length=16, null=True)))
    if 'injury_status' not in player_cols:
        ops.append(migrator.add_column('players', 'injury_status', CharField(max_length=4, null=True)))
    if 'positions' not in {c.name for c in DB.get_columns('league_player_flags')}:
        ops.append(migrator.add_column('league_player_flags', 'positions', CharField(max_length=32, null=True)))
    if 'waiver_until' not in {c.name for c in DB.get_columns('league_player_flags')}:
        ops.append(migrator.add_column('league_player_flags', 'waiver_until', DateField(null=True)))
    if 'price' not in {c.name for c in DB.get_columns('fantasy_team_players')}:
        ops.append(migrator.add_column('fantasy_team_players', 'price', IntegerField(null=True)))
    if 'trade_offers' in DB.get_tables():
        offer_cols = {c.name for c in DB.get_columns('trade_offers')}
        for col, field in (('sent_at', DateTimeField(null=True)), ('sent_share', FloatField(null=True)),
                           ('sent_market', TextField(null=True))):
            if col not in offer_cols:
                ops.append(migrator.add_column('trade_offers', col, field))
    if ops:
        migrate(*ops)
        print(f'applied {len(ops)} column change(s)')
    indexes = DB.get_indexes('fantasy_teams')
    for index in indexes:  # team names were unique across the whole app; now per league
        if index.unique and index.columns == ['name']:
            migrate(migrator.drop_index('fantasy_teams', index.name))
            print(f'dropped global unique index {index.name}')
    if not any(i.unique and i.columns == ['league_id', 'name'] for i in indexes):
        migrate(migrator.add_index('fantasy_teams', ('league_id', 'name'), True))
        print('added unique index on (league_id, name)')


def add_nba_teams():
    """The 30 NBA teams, added where the name is missing: the data pulls only update teams that exist. Checked by name
    because older `teams` tables have no unique key on it, so INSERT IGNORE would add every team twice."""
    from fantasy_config import TEAMNAMES
    from fantasy_database import Team
    have = {t.name for t in Team.select(Team.name)}
    new = [{'name': name, 'abv': abv} for abv, name in TEAMNAMES.items() if name not in have]
    if new:
        Team.insert_many(new).execute()
        print(f'added {len(new)} NBA teams')


def import_legacy_league():
    """One league for teams that predate leagues. Returns the new league id, or None."""
    from fantasy_database import FantasyTeam, League, LeaguePlayerFlag, Player
    from leagues import create_league
    orphans = FantasyTeam.select().where(FantasyTeam.league.is_null())
    if not orphans.exists():
        return None
    settings = dict(LEGACY_SETTINGS)
    path = os.path.join(ROOT, 'league.json')
    if os.path.exists(path):
        with open(path, encoding='utf-8') as f:
            old = json.load(f)
        settings['my_team'] = old.get('my_team', '')
        settings['schedule'] = old.get('schedule', [])
    league = create_league(f"League {settings['season']}", settings)
    moved = FantasyTeam.update(league=league.id).where(FantasyTeam.league.is_null()).execute()
    flags = 0
    for player in Player.select().where(Player.undroppable == 1):
        LeaguePlayerFlag.create(league=league.id, player=player.id, undroppable=True)
        flags += 1
    print(f"imported the pre-league setup as league '{league.id}': {moved} teams, {flags} undroppable flags"
          + (', schedule from league.json (no longer read; safe to delete)' if os.path.exists(path) else ''))
    if not League.select().where(League.is_active == True).exists():  # noqa: E712
        League.update(is_active=True).where(League.id == league.id).execute()
    return league.id


def main():
    server = MySQLDatabase('information_schema', **DB_CONFIGS)  # any existing schema, just to reach the server
    server.connect()
    server.execute_sql(f"CREATE DATABASE IF NOT EXISTS `{DB_NAME}` CHARACTER SET utf8mb4")
    server.close()

    from fantasy_database import DB, ALL_MODELS
    DB.connect(reuse_if_open=True)
    DB.create_tables(ALL_MODELS, safe=True)
    upgrade_schema(DB)
    add_nba_teams()
    import_legacy_league()
    print(f"database `{DB_NAME}` ready: {', '.join(sorted(DB.get_tables()))}")


if __name__ == "__main__":
    main()
