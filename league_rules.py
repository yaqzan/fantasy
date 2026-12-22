"""The league rulebook: every rule a league can differ on, declared once.

One `Rule` row gives a rule its default, its check, its field in League settings (the form is drawn from `schema()`) and
says which platforms' sync keeps it current. To add a rule: add a row, read it through LeagueConfig, and (when the
platform publishes it) return it from that platform's `parse_league_rules`. No rule lives in a constant, a doc or the notes.

`FEATURES` says what each feature needs from a league, so code asks `league.missing('week_plan')` instead of testing a
platform or a league id.

    python league_rules.py [league id]     every rule in force, where it came from, what each feature is missing
"""
from dataclasses import dataclass
from datetime import date

YAHOO, FANTRAX = 'yahoo', 'fantrax'
BOTH = (YAHOO, FANTRAX)
WIDGET = 'widget'   # kept by its own editor and check (leagues.validate_settings): slots, point weights, schedule...


@dataclass(frozen=True)
class Rule:
    path: str               # 'group.key' in the settings document (or a top-level key)
    kind: str               # int | float | bool | choice | text | date | datetime | int_list | widget
    default: object
    label: str = ''
    section: str = ''       # the form's section; '' = no field
    help: str = ''
    min: float = None
    max: float = None
    choices: tuple = ()     # ((value, label), ...) for choice and bool
    needs: tuple = ()       # ((path, value), ...): the field shows only when all hold (value None = anything truthy)
    synced: tuple = ()      # platforms whose sync writes it, unless the owner pinned his own value


POINTS, CATS = (('scoring.type', 'points'),), (('scoring.type', 'categories'),)
AUCTION, PLAYOFFS, STAGES = (('draft.type', 'auction'),), (('playoffs.teams', None),), (('elimination.stage_weeks', None),)

RULES = [
    Rule('season', 'text', '', 'Season', 'League'),
    Rule('num_teams', 'int', 12, 'Teams', 'League', min=2, synced=BOTH),
    Rule('my_team', 'text', '', "Your team's abbreviation", 'League'),
    Rule('platform', 'choice', FANTRAX, 'Platform', 'League', choices=((FANTRAX, 'Fantrax'), (YAHOO, 'Yahoo'))),
    Rule('platform_league_id', 'text', '', 'League id on the platform', 'League', 'From the league URL'),

    Rule('scoring.type', 'choice', 'categories', 'Scoring', 'Scoring', choices=(('categories', 'Categories'), ('points', 'Points'))),
    Rule('scoring.matchup', 'choice', 'each_category', 'A week counts as', 'Scoring', needs=CATS, synced=BOTH,
         choices=(('each_category', 'One result per category'), ('most_categories', 'One win: most categories'))),
    Rule('scoring.points', WIDGET, {}, synced=(YAHOO,)),
    Rule('categories', WIDGET, ['PTS', 'REB', 'AST', 'STL', 'BLK', 'FG3M', 'TOV', 'TS%', 'FT%']),

    Rule('roster.size', 'int', 13, 'Roster spots', 'Roster', 'Injured-list spots not counted', min=1, synced=BOTH),
    Rule('roster.active', 'int', 10, 'Active spots', 'Roster', min=1, synced=BOTH),
    Rule('roster.il_slots', 'int', 0, 'Injured-list spots', 'Roster', min=0, synced=BOTH),
    Rule('roster.daily_lineups', 'bool', True, 'Lineups', 'Roster', choices=((True, 'Set daily'), (False, 'Set once a week'))),
    Rule('roster.slots', WIDGET, [], synced=(YAHOO,)),            # the `active` starting slots (leagues.SLOT_TYPES); [] = all UTIL

    Rule('draft.type', 'choice', 'auction', 'Draft type', 'Draft', choices=(('auction', 'Auction'), ('snake', 'Snake'))),
    Rule('draft.date', 'datetime', '', 'Draft date', 'Draft'),
    Rule('draft.budget', 'int', 200, 'Auction budget ($)', 'Draft', min=0, needs=AUCTION),
    # auction $ follow value over replacement ** this; fit to the league's past drafts (1 = linear)
    Rule('draft.price_exponent', 'float', 1.0, 'Auction star premium', 'Draft', '1 = $ in proportion to value; higher pays stars more',
         min=0.2, max=5, needs=AUCTION),
    Rule('draft.order', WIDGET, []),                              # snake: team abbreviations in round-1 order (pull_yahoo.py draft)

    # Free agents and waiver claims share the weekly count on both platforms; none carry over.
    Rule('waivers.claims_per_week', 'int', 1, 'Pickups per week', 'Waivers', min=0, synced=BOTH),
    Rule('waivers.faab_budget', 'int', 0, 'FAAB budget ($, season)', 'Waivers', '0 = no FAAB', min=0, synced=(FANTRAX,)),
    Rule('waivers.min_bid', 'int', 0, 'Smallest bid ($)', 'Waivers', min=0, needs=(('waivers.faab_budget', None),), synced=BOTH),
    Rule('waivers.tiebreak', 'choice', 'priority', 'Equal bids go to', 'Waivers', needs=(('waivers.faab_budget', None),), synced=BOTH,
         choices=(('priority', 'Better waiver priority'), ('standings', 'Lower in the standings'))),
    Rule('waivers.period_days', 'int', 2, 'Days on waivers', 'Waivers', 'A dropped player clears the day after', min=0, synced=BOTH),

    Rule('trades.deadline', 'date', '', 'Trade deadline', 'Trades', 'Blank = none', synced=BOTH),
    Rule('trades.window', 'choice', 'always', 'Trades open', 'Trades', needs=STAGES,
         choices=(('always', 'All season'), ('stage_start', 'First week of each stage'))),

    Rule('playoffs.teams', 'int', 0, 'Playoff teams', 'Playoffs', '0 = no playoffs', min=0, synced=(YAHOO,)),
    Rule('playoffs.first_week', 'int', 0, 'First playoff week', 'Playoffs', 'Schedule week number', min=0, needs=PLAYOFFS, synced=(YAHOO,)),
    Rule('playoffs.byes', 'int', 0, 'First-round byes', 'Playoffs', 'Top seeds that skip round 1', min=0, needs=PLAYOFFS),
    Rule('playoffs.reseed', 'bool', True, 'Bracket', 'Playoffs', needs=PLAYOFFS, synced=(YAHOO,),
         choices=((True, 'Reseeded each round'), (False, 'Fixed'))),

    # Stages of consecutive schedule weeks; after each but the last the `per_stage` worst records go out. [] = ordinary league.
    Rule('elimination.stage_weeks', 'int_list', [], 'Weeks per stage', 'Guillotine', 'e.g. 3, 3, 3, 2; blank = no eliminations', min=1),
    Rule('elimination.per_stage', 'int', 2, 'Teams out per stage', 'Guillotine', min=0, needs=STAGES),
    Rule('waivers.faab_per_stage', 'int', 0, 'FAAB wins per stage', 'Guillotine', '0 = no limit', min=0, needs=STAGES),

    Rule('schedule', WIDGET, []),                                 # [[week start, opponent abbreviation], ...]
    Rule('notes', WIDGET, ''),                                    # prizes and the like; never a rule the code should know
    Rule('pinned', WIDGET, []),                                   # synced rules the owner set by hand: a sync reports, never overwrites
]
BY_PATH = {r.path: r for r in RULES}


def get(settings, path):
    for key in path.split('.'):
        settings = settings[key]
    return settings


def put(settings, path, value):
    *groups, key = path.split('.')
    for group in groups:
        settings = settings.setdefault(group, {})
    settings[key] = value


def defaults():
    import copy
    out = {}
    for r in RULES:
        put(out, r.path, copy.deepcopy(r.default))
    return out


def clean(rule, value):
    """The value as stored; ValueError in the owner's words when it can't be."""
    blank = value is None or (isinstance(value, str) and not value.strip())
    if rule.kind in ('int', 'float'):
        try:
            number = float(0 if blank else value)
        except (TypeError, ValueError):
            raise ValueError(f'{rule.label}: {value!r} is not a number')
        if rule.kind == 'int' and number != int(number):
            raise ValueError(f'{rule.label} must be a whole number')
        if rule.min is not None and number < rule.min or rule.max is not None and number > rule.max:
            limits = f'at least {rule.min}' if rule.max is None else f'between {rule.min} and {rule.max}'
            raise ValueError(f'{rule.label} must be {limits}')
        return int(number) if rule.kind == 'int' else number
    if rule.kind == 'bool':
        return value.strip().lower() == 'true' if isinstance(value, str) else bool(value)
    if rule.kind == 'choice':
        if value not in [v for v, _ in rule.choices]:
            raise ValueError(f"{rule.label} must be one of: {', '.join(v for v, _ in rule.choices)}")
        return value
    if rule.kind == 'int_list':   # a list, or "3, 3, 2" from a text field
        parts = value.replace(',', ' ').split() if isinstance(value, str) else (value or [])
        try:
            numbers = [int(p) for p in parts]
        except (TypeError, ValueError):
            raise ValueError(f'{rule.label} must be whole numbers')
        if any(n < rule.min for n in numbers):
            raise ValueError(f'{rule.label}: each must be at least {rule.min}')
        return numbers
    if rule.kind == 'date':
        try:
            return '' if blank else date.fromisoformat(str(value).strip()).isoformat()
        except ValueError:
            raise ValueError(f'{rule.label}: {value!r} is not YYYY-MM-DD')
    return '' if blank else str(value).strip()


def clean_all(settings):
    for r in RULES:
        if r.kind != WIDGET:
            put(settings, r.path, clean(r, get(settings, r.path)))
    return settings


def schema():
    """The settings form, for the frontend: fields in order, grouped by `section`."""
    return [{'path': r.path, 'kind': r.kind, 'label': r.label, 'section': r.section, 'help': r.help, 'min': r.min, 'max': r.max,
             'choices': [list(c) for c in r.choices], 'needs': [list(n) for n in r.needs], 'synced': list(r.synced)}
            for r in RULES if r.section or r.synced]


# ---------------------------------------------------------------- what a feature needs from a league

PROVIDES = {YAHOO: {'stored lineups', 'scoreboards'}, FANTRAX: set()}   # platform data our importers can read


def _from_platform(what):
    return lambda lg: what in PROVIDES.get(lg.platform, ())


NEEDS = {
    'stored lineups': (_from_platform('stored lineups'), "the platform's stored daily lineups"),
    'scoreboards': (_from_platform('scoreboards'), "every matchup's score from the platform"),
    'daily lineups': (lambda lg: lg.daily_lineups, 'daily lineups'),
    'points': (lambda lg: lg.is_points, 'points scoring'),
    'categories': (lambda lg: not lg.is_points, 'category scoring'),
    'playoffs': (lambda lg: lg.playoffs['teams'] and lg.playoffs['first_week'], 'playoff teams and a first playoff week'),
    'trades open': (lambda lg: not lg.trades_closed(), 'an open trade deadline'),
    'trades all season': (lambda lg: lg.settings['trades']['window'] == 'always', 'trades open all season'),
}
FEATURES = {
    'week_plan': ('stored lineups', 'daily lineups', 'points'),
    'lineup_alert': ('stored lineups', 'daily lineups'),
    'season_odds': ('scoreboards', 'points', 'playoffs'),
    'trade_finder': ('stored lineups', 'daily lineups', 'points', 'trades open'),
    'trade_finder_cats': ('daily lineups', 'categories', 'trades open', 'trades all season'),
}


def missing(league, feature):
    """None when the league can run the feature, else what it lacks, as a sentence."""
    lacks = [text for ok, text in (NEEDS[n] for n in FEATURES[feature]) if not ok(league)]
    return f"This league lacks {' and '.join(lacks)}." if lacks else None


def main(league=None):
    import leagues
    for lg in [leagues.get_league(league)] if league else leagues.list_leagues():
        print(f'\n{lg.name} ({lg.id})')
        for r in RULES:
            value = get(lg.settings, r.path)
            if r.path in ('schedule', 'notes', 'pinned') or r.needs and not all(
                    get(lg.settings, p) if v is None else get(lg.settings, p) == v for p, v in r.needs):
                continue
            source = 'pinned by hand' if r.path in lg.settings['pinned'] else f'synced from {lg.platform}' if lg.platform in r.synced \
                else 'default' if value == r.default else 'set by hand'
            print(f'  {r.path:26} {str(value)[:90]:92} {source}')
        for feature in FEATURES:
            print(f"  {feature:26} {missing(lg, feature) or 'yes'}")


if __name__ == '__main__':
    import sys
    main(*sys.argv[1:2])
