from flask import Flask, Blueprint, g, jsonify, request, send_from_directory
from werkzeug.security import safe_join
from flask_cors import CORS
from werkzeug.exceptions import HTTPException
import sys
import gzip
import hashlib
import os
import traceback
import json

# Add parent directory to path to import our existing modules
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fantasy_database import (DB, Player, Team, FantasyTeam, FantasyTeamPlayer,
                              PlayerProjection, ProjectionAdjustment, MatchupResult)
from projections import season_label
import canon
from player_stats import (draft_window, league_player_stats, calculate_auction_values, calculate_team_totals, week_schedule,
                          team_games, player_week_games, best_starters, small_sample_floor, auction_value_at, shot_rate,
                          TEAM_DICT, STAT_SUFFIXES, what_if_line, default_stat_type, week_trend)
from fantasy_config import TEAMNAMES, FPOINTS_SCORING
from fantasy_team_helper import (get_current_fantasy_week_dates, get_week_info_from_schedule, get_next_week_dates,
                                 league_team_ids, get_undroppable_players, set_league_flags, get_injured_players, OUT_STATUSES,
                                 get_waiver_ids, get_all_my_team_players, eliminate_team, restore_team)
from leagues import (POINT_STATS, get_league, list_leagues, create_league, update_league, activate_league, delete_league,
                     generate_weeks, category_meta, CATEGORY_CATALOG, DEFAULT_SETTINGS, NotFound)
from datetime import date, datetime, timedelta
import nba_rotation as rotation
import role_minutes
import league_rules
from daily_leaders import NBA_TZ, board_window, tonight_before_tip

app = Flask(__name__, static_folder=None)  # /static/* belongs to the React build (serve_frontend)
app.config['MAX_CONTENT_LENGTH'] = 64 * 1024   # the largest real write, League settings, is under 10 KB
PORT = os.getenv('FANTASY_PORT', '5001')
# Extra browser origins allowed to call the API (comma-separated, from .env); none by default.
CORS_ORIGINS = [o.strip() for o in os.getenv("FANTASY_CORS_ORIGINS", "").split(",") if o.strip()]
CORS(app, resources={
    r"/*": {
        "origins": CORS_ORIGINS,
        "methods": ["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        "allow_headers": ["Content-Type", "X-League"]
    }
})


PUBLIC_WRITES = {'/api/roster-sync', '/api/roster-sync/league', '/api/calculate-zscores', '/api/calculate-auction-values'}   # no stored change a visitor could abuse
OWNER_HOSTS = (f'127.0.0.1:{PORT}', f'localhost:{PORT}')
TAILNET_HOST = os.getenv('FANTASY_TAILNET_HOST', '').strip().lower()   # <machine>.<tailnet>.ts.net:<port> of `tailscale serve`; unset = off
SUBMIT_PATH = '/api/submit-pickup'


def _via_tunnel():
    """Cloudflare stamps every request through the tunnel with Cf-* headers (X-Forwarded-For too)."""
    return bool(request.headers.get('Cf-Ray') or request.headers.get('Cf-Connecting-Ip')
                or request.headers.get('X-Forwarded-For')) or request.remote_addr not in ('127.0.0.1', '::1')


def _tailnet_submit():
    """Submitting a pickup: only over the owner's Tailscale (his words, 2026-12-28), from the page `tailscale serve` shows, not
    even from this machine's own address; it is the one write the tailnet has over the public site. Serve adds X-Forwarded-For as the tunnel does;
    what tells them apart is that Cloudflare always stamps Cf-* headers. Tailscale-* headers prove nothing: a visitor can
    send them through Cloudflare."""
    return bool(TAILNET_HOST and request.path == SUBMIT_PATH and request.remote_addr in ('127.0.0.1', '::1')
                and not any(name.lower().startswith('cf-') for name in request.headers.keys())
                and request.host == TAILNET_HOST and request.headers.get('Origin') == f'https://{TAILNET_HOST}')


@app.before_request
def _public_site_is_read_only():
    """The site is public with no login: a write that arrives through the tunnel is refused, except PUBLIC_WRITES from
    the site's own pages (and _tailnet_submit). Edits are made on this machine at http://127.0.0.1:5001; Host and Origin are checked so that
    another website open in a browser here cannot write as the owner (cross-site request, DNS rebinding). A script
    sends no Origin. Every write is logged with the visitor's IP and body, refused or not."""
    if request.method in ('GET', 'HEAD', 'OPTIONS'):
        return None
    origin = request.headers.get('Origin')
    if request.path == SUBMIT_PATH:
        allowed = _tailnet_submit()
    elif _via_tunnel():
        allowed = request.path in PUBLIC_WRITES and origin in (None, f'https://{request.host}', f'http://{request.host}')
    else:
        allowed = request.host in OWNER_HOSTS and (
            origin is None or origin in [f'http://{h}' for h in OWNER_HOSTS] + CORS_ORIGINS)
    if request.path not in PUBLIC_WRITES or not allowed:
        who = request.headers.get('Cf-Connecting-Ip') or request.remote_addr
        body = '<unread>'
        try:   # a refused body is only logged: read no more of it than the line holds
            body = request.get_data(as_text=True)[:2000] if allowed else request.stream.read(2000).decode('utf-8', 'replace')
        finally:   # a body over MAX_CONTENT_LENGTH raises (413) and is still logged
            print(f"write {'ok' if allowed else 'REFUSED'}: {request.method} {request.path} from {who} body={body!r}", flush=True)
    if not allowed:
        return jsonify({'error': 'This site is read-only for visitors.'}), 403
    return None


@app.after_request
def _security_headers(response):
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
    response.headers['Content-Security-Policy'] = "frame-ancestors 'none'; object-src 'none'; base-uri 'self'"
    if _via_tunnel() and request.host != TAILNET_HOST:   # there it would force https on every other port of this machine's name
        response.headers['Strict-Transport-Security'] = 'max-age=31536000'
    return response


@app.route('/health', methods=['GET'])
def health():
    """Liveness probe for the server watcher (server.ps1)."""
    return jsonify({'status': 'ok'}), 200


@app.errorhandler(Exception)
def handle_error(e):
    if isinstance(e, HTTPException):
        return e
    if isinstance(e, NotFound):  # unknown league / team / week, or no league yet
        return jsonify({'error': str(e), 'no_league': 'no league yet' in str(e)}), 404
    print(f"ERROR in {request.path}: {e}")
    print(f"Traceback: {traceback.format_exc()}")
    return jsonify({'error': str(e)}), 500


fantasy_api = Blueprint('fantasy_api', __name__)

# Initialize database connection
try:
    DB.connect()
    print("Database connected successfully")
except Exception as e:
    print(f"Database connection failed: {e}")

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DRAFT_DAY_FILE = os.path.join(ROOT_DIR, 'draft_day.json')


def draft_day_file(league_id):
    """The league's draft plan: draft_day_<league>.json, else draft_day.json when it names this league."""
    own = os.path.join(ROOT_DIR, f'draft_day_{league_id}.json')
    return own if os.path.isfile(own) else DRAFT_DAY_FILE


def current_league():
    """The league this request is about: X-League header (the frontend's switcher), ?league=, else
    the active league."""
    return get_league(request.headers.get('X-League') or request.args.get('league'))


def league_team(league, team_id):
    team = FantasyTeam.get_or_none((FantasyTeam.id == team_id) & (FantasyTeam.league == league.id))
    if team is None:
        raise NotFound(f'no team {team_id} in league {league.id}')
    return team


def team_json(team):
    return {'id': team.id, 'name': team.name, 'abbreviation': team.abv, 'owner_name': team.owner_name, 'eliminated_stage': team.eliminated_stage}


def _week_json(start, end):
    return {'start': start.isoformat(), 'end': end.isoformat()} if start else None


def _draft_plan(league_id):
    """The league's draft plan (owner research data, gitignored), or None."""
    path = draft_day_file(league_id)
    if not os.path.isfile(path):
        return None
    with open(path, encoding='utf-8') as f:
        plan = json.load(f)
    return plan if plan.get('league') == league_id else None


def league_config(league):
    """League rules the frontend renders from (categories, roster, draft). Before the league's
    first week the stats are last season's, and the full season is the basis to draft on; after,
    'projected' (the projection, updated by his games); see player_stats.default_stat_type."""
    schedule = league.schedule
    team_ids = league_team_ids(league)
    preseason = bool(schedule) and date.today().isoformat() < schedule[0][0]
    current_week = get_current_fantasy_week_dates(league)
    next_week = get_next_week_dates(league, current_week[0])
    has_projections = PlayerProjection.select().where(PlayerProjection.season == season_label()).exists()
    return {
        'MY_TEAM_ABV': league.my_team,
        'league': league.to_dict(),
        'categories': category_meta(league.categories),
        'current_week': _week_json(*current_week[:2]), 'next_week': _week_json(*next_week),
        'capabilities': {**league.capabilities(), 'draft_plan': _draft_plan(league.id) is not None},
        # Nobody rostered yet: the draft hasn't happened (draft mode's default for leagues without a date).
        'rostered': FantasyTeamPlayer.select().where(FantasyTeamPlayer.fantasy_team_id.in_(team_ids)).count()
        if team_ids else 0,
        # Before the season: this season's projection when there is one, else last season.
        'default_stat_type': default_stat_type(league),
        'projection_season': season_label() if has_projections else None,
    }


# ---------------------------------------------------------------- leagues


@fantasy_api.route('/draft-day', methods=['GET'])
def get_draft_day():
    """The Draft Day tab's numbers (targets, max bids, past-auction evidence). Owner data: a gitignored
    draft_day.json written by the owner's research scripts; 404 when this install has none."""
    plan = _draft_plan(current_league().id)
    if plan is None:
        return jsonify({'error': "no draft plan for this league on this server: the Draft Day tab needs the owner's research data"}), 404
    return jsonify(plan)


@fantasy_api.route('/leagues', methods=['GET'])
def get_leagues():
    leagues = list_leagues()
    active = next((l.id for l in leagues if l.is_active), leagues[0].id if leagues else None)
    return jsonify({'leagues': [l.to_dict() for l in leagues], 'active': active,
                    'category_catalog': category_meta(), 'defaults': DEFAULT_SETTINGS, 'rules': league_rules.schema(),
                    'point_stats': POINT_STATS, 'default_points': FPOINTS_SCORING})


@fantasy_api.route('/leagues', methods=['POST'])
def post_league():
    data = request.get_json() or {}
    try:
        league = create_league(data.get('name'), data.get('settings') or {}, data.get('copy_teams_from'))
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    return jsonify(league.to_dict()), 201


@fantasy_api.route('/leagues/<league_id>', methods=['PUT'])
def put_league(league_id):
    data = request.get_json() or {}
    try:
        league = update_league(league_id, data.get('name'), data.get('settings'), by_hand=True, opened=data.get('opened'))
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    return jsonify(league.to_dict())


@fantasy_api.route('/leagues/<league_id>/activate', methods=['POST'])
def post_activate_league(league_id):
    activate_league(league_id)
    return jsonify({'active': league_id})


@fantasy_api.route('/leagues/<league_id>', methods=['DELETE'])
def remove_league(league_id):
    try:
        delete_league(league_id)
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    return jsonify({'deleted': league_id})


@fantasy_api.route('/leagues/generate-weeks', methods=['GET'])
def get_generated_weeks():
    """Blank matchup weeks from the stored NBA schedule: opening day, then every Monday."""
    from fantasy_database import Game
    from peewee import fn
    since = date(date.today().year if date.today().month >= 7 else date.today().year - 1, 7, 1)
    first = Game.select(fn.MIN(Game.date)).where(Game.date >= since).scalar()
    last = Game.select(fn.MAX(Game.date)).where(Game.date >= since).scalar()
    if not first:
        return jsonify({'error': 'no NBA schedule stored for this season yet: run pull_api_data.py'}), 404
    return jsonify({'weeks': generate_weeks(first.isoformat(), last.isoformat())})


# ---------------------------------------------------------------- players

def _team_abbreviations():
    """NBA team name (any spelling we store) -> abbreviation."""
    names = {full: abv for abv, full in TEAMNAMES.items()}
    for team in Team.select():
        if team.abv:
            names[team.name] = team.abv
    for short, full in TEAM_DICT.items():
        if full in names:
            names[short] = names[full]
    return names


def _fpts_range(league):
    """{player id: (lowest, highest FPTS in one game this season)} from the game lines; points leagues only."""
    if not league.is_points:
        return {}
    from fantasy_database import GameLine
    from player_card import _line
    from leagues import fantasy_points
    out = {}
    for r in GameLine.select().where((GameLine.season == season_label()) & (GameLine.min > 0)):
        v = fantasy_points(_line(r), league.point_weights)
        lo, hi = out.get(r.player_id, (v, v))
        out[r.player_id] = (min(lo, v), max(hi, v))
    return out


@fantasy_api.route('/fantasy', methods=['GET'])
def get_fantasy_players():
    """Get all players with fantasy stats, scored for the current league. The app waits for this to open, so the list comes
    from page_cache.players, gzipped here (1.7 MB raw up the tunnel otherwise), and an unchanged answer is a 304."""
    import page_cache
    league = current_league()
    players, total, digest = page_cache.players(league, lambda: _players_json(league))
    rot, now = rotation.get_state(), datetime.now(NBA_TZ).date()
    rot_players = rotation.current(now) or rotation.current(now, key='estimates')
    config = app.json.dumps({**league_config(league), 'rotation_as_of': rot['as_of'] if rot_players else None, 'rotation_day': rot['day'] if rot_players else None,
                             'draft_window': draft_window(), 'board_window': board_window(), 'tonight': tonight_before_tip()}).encode('utf-8')
    response = app.response_class(mimetype='application/json')
    response.headers['Cache-Control'] = 'private, no-cache'   # kept by the browser, checked every time
    response.vary.update(['X-League', 'Accept-Encoding'])
    response.set_etag(hashlib.sha1(f'{league.id} {digest} {g.get("roster_version")} '.encode() + config).hexdigest(), weak=True)
    if request.if_none_match.contains_weak(response.get_etag()[0]):
        response.status_code = 304
        return response
    body = b'{"players":' + players + b',"total":' + str(total).encode() + b',"config":' + config + b'}'
    if request.accept_encodings['gzip']:   # its q value: 0 = refused
        body = gzip.compress(body, 6)
        response.headers['Content-Encoding'] = 'gzip'
    response.set_data(body)
    return response


def _players_json(league):
    """(every player with his stats, scored for `league`, as a JSON list in bytes; how many). Reads only what
    page_cache.players_key covers: a new input goes into that key."""
    player_stats = league_player_stats(league)
    # A $ value per timeframe, so the price always matches the rank it is shown next to.
    for suffix in STAT_SUFFIXES.values():
        calculate_auction_values(player_stats, league, value_key=f'VALUE{suffix}', out_key=f'AUCTION_VALUE{suffix}')

    team_ids = league_team_ids(league)
    fantasy_teams = {t.id: team_json(t) for t in FantasyTeam.select().where(FantasyTeam.league == league.id)}
    drafted, paid = {}, {}
    if team_ids:
        for ftp in FantasyTeamPlayer.select().where(FantasyTeamPlayer.fantasy_team_id.in_(team_ids)):
            drafted[ftp.player_name] = ftp.fantasy_team_id_id
            paid[ftp.player_name] = ftp.price
    undroppable = set(get_undroppable_players(league))
    waivers = get_waiver_ids(league)   # {player id: the day he clears}; the Tonight tab shows these as "bid now", not "add"
    abbreviations = _team_abbreviations()

    # Games per NBA team this fantasy week and next
    current_week_start, current_week_end, _ = get_current_fantasy_week_dates(league)
    next_week_start, next_week_end = get_next_week_dates(league, current_week_start)
    current_week_games = team_games(week_schedule(current_week_start, current_week_end))
    next_week_games = team_games(week_schedule(next_week_start, next_week_end)) if next_week_start else {}

    # Who plays on the NBA's (Eastern) today and tomorrow, for the Player Rankings filters
    today = datetime.now(NBA_TZ).date()
    day_games = week_schedule(today, today + timedelta(days=1))

    # The 400 best on last season or the projection (rookies lack the first).
    top = sorted(player_stats.items(), key=lambda x: min(x[1].get('Z-RANK', 999), x[1].get('Z-RANK_projected', 999)))[:400]
    players_by_name = {p.name: p for p in Player.select().where(Player.name.in_([name for name, _ in top]))}
    # A small sample is relative to how far into the season it is: one game is the norm in week one (players
    # whose team hasn't played yet still carry last season's GP, so the games played so far can't be read off the players).
    small_floor = small_sample_floor(player_stats)

    players_data = []
    stats_all = player_stats
    fpts_range = _fpts_range(league)
    rot_players = {**rotation.current(today, key='estimates'), **rotation.current(today)}   # built by a background thread, never here
    points_league = league.categories == ['FPTS']
    try:   # recent minutes jumps with their cause (display only; role_minutes.surges, rotation.md "Minutes surge")
        surge = role_minutes.surges(today)
    except Exception as e:
        print(f'surges: {e}')
        surge = {}
    for player_name, stats in top:
        player = players_by_name.get(player_name)
        team_name = player.team if player and player.team else "Unknown"

        category_stats = {}
        for category in league.categories:
            values, scores = {}, {}
            for period, suffix in (('season', ''), ('3', '_3'), ('5', '_5'), ('10', '_10'), ('projected', '_projected'), ('proj', '_proj')):
                value = stats.get(category + suffix, 0) or 0
                values[period] = round(value * 100, 1) if CATEGORY_CATALOG[category].get('percent') else round(value, 2 if category in ('TECH', 'WIN%') else 1)
                scores[period] = int(stats.get(f'SCORE-{category}{suffix}', 0))
            category_stats[category] = {
                'value': values['projected'], 'value_season': values['season'], 'value_3': values['3'], 'value_5': values['5'],
                'value_10': values['10'], 'value_projected': values['projected'], 'value_proj': values['proj'],
                'score': scores['projected'], 'score_season': scores['season'], 'score_3': scores['3'], 'score_5': scores['5'],
                'score_10': scores['10'], 'score_projected': scores['projected'], 'score_proj': scores['proj'],
                'is_inverse': category in league.inverse_categories,
            }

        full_team_name = TEAM_DICT.get(team_name, team_name)
        team_id = drafted.get(player_name)
        out = bool(player and player.injury_status in OUT_STATUSES)
        players_data.append({
            'id': player.id if player else None,
            'name': player_name,
            'team': team_name,
            'team_abv': abbreviations.get(team_name) or abbreviations.get(full_team_name) or team_name[:3].upper(),
            'position': player.pos if player and player.pos else "Unknown",
            'positions': list(stats.get('Positions') or ()),
            'games_played': player.gp if player and player.gp else 0,
            'small_sample': 0 < (stats.get('GP') or 0) < small_floor,
            'projected_only': not stats.get('GP') and 'GP_proj' in stats,
            'projected_games': round(stats.get('GP_proj', 0)),
            'current_week_games': current_week_games.get(full_team_name, 0),
            'next_week_games': next_week_games.get(full_team_name, 0),
            'plays_today': today in day_games.get(full_team_name, {}),
            'plays_tomorrow': today + timedelta(days=1) in day_games.get(full_team_name, {}),
            'stats': category_stats,
            'fpts_range': list(fpts_range[player.id]) if player and player.id in fpts_range else None,
            'overall_rank': stats.get('Z-RANK_projected', 0),  # Default to projected
            'overall_rank_season': stats.get('Z-RANK', 0),
            'overall_rank_3': stats.get('Z-RANK_3', 0),
            'overall_rank_5': stats.get('Z-RANK_5', 0),
            'overall_rank_10': stats.get('Z-RANK_10', 0),
            'overall_rank_projected': stats.get('Z-RANK_projected', 0),
            'overall_rank_proj': stats.get('Z-RANK_proj', 0),
            'z_score': round(stats.get('Z-SCORE_projected', 0), 1),  # Default to projected
            'z_score_season': round(stats.get('Z-SCORE', 0), 1),
            'z_score_3': round(stats.get('Z-SCORE_3', 0), 1),
            'z_score_5': round(stats.get('Z-SCORE_5', 0), 1),
            'z_score_10': round(stats.get('Z-SCORE_10', 0), 1),
            'z_score_projected': round(stats.get('Z-SCORE_projected', 0), 1),
            'z_score_proj': round(stats.get('Z-SCORE_proj', 0), 1),
            'auction_value': stats.get('AUCTION_VALUE_projected', 0),  # Default to projected
            'auction_value_season': stats.get('AUCTION_VALUE', 0),
            'auction_value_3': stats.get('AUCTION_VALUE_3', 0),
            'auction_value_5': stats.get('AUCTION_VALUE_5', 0),
            'auction_value_10': stats.get('AUCTION_VALUE_10', 0),
            'auction_value_projected': stats.get('AUCTION_VALUE_projected', 0),
            'auction_value_proj': stats.get('AUCTION_VALUE_proj', 0),
            'trend': week_trend(stats, points_league),
            'is_injured': out,
            'injury_status': player.injury_status if player else None,  # Yahoo's: O/INJ out, Q/D/P/DTD day-to-day
            'injured_return': (player.injured_return if out else None),
            'injured_games': ((player.injured_games_to_miss or None) if out else None),
            'nba_year': stats.get('NBA_YEAR'),
            'rotation': _rotation_json(rot_players.get(player.id) if player else None, stats, league),
            'surge': surge.get(player.id) if player else None,
            **_ros_json(stats, league),
            'what_if': _what_if_json(stats_all, league, player_name),
            'is_undroppable': player_name in undroppable,
            'drafted': team_id is not None,
            'fantasy_team': fantasy_teams.get(team_id),
            'yahoo_id': player.yahoo_id if player and team_id is None else None,   # the add link (platformLink.js)
            'waiver_until': waivers[player.id].isoformat() if player and team_id is None and player.id in waivers else None,
            'drafted_at': None,
            'draft_price': paid.get(player_name),
        })

    players_data.sort(key=lambda x: x['overall_rank'] if x['overall_rank'] else 999)
    return app.json.dumps(players_data).encode('utf-8'), len(players_data)


def _rotation_json(r, stats, league):
    """The poller's tonight entry for a player (never mutated: it is shared state), moved onto the week minutes clock so
    Tonight matches the optimizer (role_minutes.factors): `mif` = MIN_week + the role delta against that clock
    (`opp_week`), `opp` = that minus his projected minutes (capped +-10 for display). The week clock plus its delta
    beat the role model's own minutes on the 2024-26 replay (MAE 4.61 vs 4.78 with the sheet; projections.md "Week
    minutes"), less his return ramp (role_minutes.night_minutes). No games yet: from his projected minutes. No role-model entry: the poller's own numbers stay. `estimate`: no lineup
    posted yet, the optimizer's forecast for that night (nba_rotation.estimate_day). No surge lift (removed
    2026-12-08, owner: neutral, and it broke the match; rotation.md). In points leagues `fpts` (expected FPTS tonight if he plays: projected FPTS x mif / projected minutes, clipped .5-2 like
    the optimizer, x the star shots' move) and `gain` (that minus his projected FPTS). The "Tonight" sort is p x fpts."""
    fp, mins = stats.get('FPTS_projected'), stats.get('MIN_projected')
    mif = rotation.week_mif(r, stats)   # shared with nba_rotation.log_picks (week_mif column)
    on_week = mif is not None
    if on_week:
        r = {**r, 'mif': round(mif, 1), 'opp': round(max(-rotation.ROLE_OPP_CAP, min(rotation.ROLE_OPP_CAP, mif - mins)), 1)}
    elif r and r.get('estimate'):
        return None   # no lineup posted and no week clock: nothing to show
    if not r or r.get('inactive') or not league.is_points:
        return r
    if not fp or not mins or mins < 4 or r.get('opp') is None:
        return r
    f = min(max((r['mif'] if on_week else mins + r['opp']) / mins, 0.5), 2.0)   # mif: uncapped, as the optimizer
    f *= 1 + shot_rate(stats, league) * r.get('shots', 0.0)   # star teammates out or back (Week.points_factor)
    return {**r, 'fpts': round(fp * f, 1), 'gain': round(fp * (f - 1), 1)}


def _ros_json(stats, league):
    """The rest-of-season value (player_stats._rest_of_season): `ros_value` (total FPTS in points leagues, summed z over
    the scaling pool's edge x games otherwise, 0 below it), `ros_rank`, `ros_fpts` (points leagues), expected
    `ros_games` / `ros_min` left."""
    if stats.get('ROS_RANK') is None:
        return {}
    return {'ros_value': round(stats['ROS_VALUE'], 1), 'ros_rank': stats['ROS_RANK'],
            'ros_fpts': round(stats['ROS_FPTS']) if league.is_points else None,
            'ros_games': round(stats['GP_ros'], 1), 'ros_min': round(stats['ROS_MIN'])}


def _what_if_json(player_stats, league, name):
    """Second- and third-year players: the projection $ and per-game line after a breakout; third-years
    also with their average projection miss added back (second-years are projected about right).
    {'breakout': $, 'corrected': $ or None, 'lines': {'proj', 'breakout', 'corrected'}} or None."""
    stats = player_stats[name]
    scenarios = stats.get('WHAT_IF_proj')
    if not scenarios:
        return None
    out = {'breakout': None, 'corrected': None, 'lines': {'proj': what_if_line(stats, league)}}
    for scenario, (line, gained) in scenarios.items():
        out[scenario] = auction_value_at(player_stats, league, name, gained)
        out['lines'][scenario] = what_if_line(line, league)
    return out


def _custom_ranks(player_stats, suffix):
    ranked = sorted(player_stats, key=lambda p: player_stats[p].get(f'Z-SCORE{suffix}', 0), reverse=True)
    return {name: i for i, name in enumerate(ranked, start=1)}


@fantasy_api.route('/calculate-zscores', methods=['POST'])
def calculate_custom_zscores():
    """Overall scores with some categories punted, for the chosen stat timeframe"""
    data = request.get_json() or {}
    league = current_league()
    suffix = STAT_SUFFIXES.get(data.get('stat_type') or default_stat_type(league), '_projected')
    player_stats = league_player_stats(league, data.get('punt_categories', []))
    ranks = _custom_ranks(player_stats, suffix)
    return jsonify({'custom_scores': {name: {'custom_z_score': round(stats.get(f'Z-SCORE{suffix}', 0), 1),
                                             'custom_z_rank': ranks[name]}
                                      for name, stats in player_stats.items()}})


@fantasy_api.route('/calculate-auction-values', methods=['POST'])
def calculate_custom_auction_values():
    """Auction values with a custom price exponent and punted categories"""
    data = request.get_json() or {}
    league = current_league()
    punt = data.get('punt_categories', [])
    try:
        price_exponent = float(data.get('price_exponent') or league.price_exponent)
    except (TypeError, ValueError):
        return jsonify({'error': 'price_exponent must be a number'}), 400
    if not 0.2 <= price_exponent <= 5:
        return jsonify({'error': 'price_exponent must be between 0.2 and 5'}), 400
    suffix = STAT_SUFFIXES.get(data.get('stat_type') or default_stat_type(league), '_projected')
    player_stats = league_player_stats(league, punt)
    # Punting: auction values follow the value over the categories still played.
    calculate_auction_values(player_stats, league, price_exponent,
                             value_key=f'Z-VALUE{suffix}' if punt else f'VALUE{suffix}')
    return jsonify({'auction_values': {name: {'auction_value': stats.get('AUCTION_VALUE', 0)}
                                       for name, stats in player_stats.items()}})


# ---------------------------------------------------------------- teams and rosters

@fantasy_api.route('/fantasy-teams', methods=['GET'])
def get_fantasy_teams():
    league = current_league()
    return jsonify({'teams': [team_json(t) for t in FantasyTeam.select().where(FantasyTeam.league == league.id)
                              .order_by(FantasyTeam.id)]})


@fantasy_api.route('/fantasy-teams', methods=['POST'])
def create_fantasy_team():
    data = request.get_json() or {}
    league = current_league()
    if FantasyTeam.select().where((FantasyTeam.league == league.id) & (FantasyTeam.name == data['name'])).exists():
        return jsonify({'error': f"{data['name']} is already in this league"}), 400
    team = FantasyTeam.create(name=data['name'], abv=data.get('abbreviation'), league=league.id)
    return jsonify(team_json(team)), 201


@fantasy_api.route('/fantasy-teams/<int:team_id>', methods=['PUT'])
def update_fantasy_team(team_id):
    data = request.get_json() or {}
    team = league_team(current_league(), team_id)
    team.name = data.get('name', team.name)
    team.abv = data.get('abbreviation', team.abv)
    team.save()
    return jsonify(team_json(team)), 200


@fantasy_api.route('/fantasy-teams/<int:team_id>', methods=['DELETE'])
def delete_fantasy_team(team_id):
    """Remove a team and its roster from the current league"""
    team = league_team(current_league(), team_id)
    with DB.atomic():
        FantasyTeamPlayer.delete().where(FantasyTeamPlayer.fantasy_team_id == team.id).execute()
        team.delete_instance()
    return jsonify({'deleted': team_id})


@fantasy_api.route('/fantasy-teams/<int:team_id>/eliminate', methods=['POST'])
def eliminate_fantasy_team(team_id):
    """Guillotine: knock a team out after a stage (default: the last stage that ended) and release
    its players to free agency. The roster is kept on the team so /restore can undo it."""
    league = current_league()
    team = league_team(league, team_id)
    if not league.is_guillotine:
        return jsonify({'error': 'this league has no elimination stages (League settings > Guillotine)'}), 400
    if team.eliminated_stage:
        return jsonify({'error': f'{team.name} was already eliminated after stage {team.eliminated_stage}'}), 400
    stage = (request.get_json() or {}).get('stage')
    if not stage:
        info = league.stage_info() or {}
        stage = len(league.stage_weeks) - 1 if info.get('finished') else max((info.get('stage') or 1) - 1, 1)
    roster = eliminate_team(team, stage)
    return jsonify({'team': team_json(team), 'released': roster})


@fantasy_api.route('/fantasy-teams/<int:team_id>/restore', methods=['POST'])
def restore_fantasy_team(team_id):
    """Undo an elimination (fantasy_team_helper.restore_team)."""
    league = current_league()
    team = league_team(league, team_id)
    restored, skipped = restore_team(league, team)
    return jsonify({'team': team_json(team), 'restored': restored, 'skipped': skipped})


@fantasy_api.route('/draft-player', methods=['POST'])
def draft_player():
    """Put a player on a team in the current league (moving him if another team there has him).
    `price` is the auction $ paid; left out, a price already recorded for him is kept."""
    data = request.get_json() or {}
    league = current_league()
    player_name = data['player_name']
    player = Player.get(Player.name == player_name)
    fantasy_team = league_team(league, data['fantasy_team_id'])
    mine = ((FantasyTeamPlayer.player_name == player_name)
            & FantasyTeamPlayer.fantasy_team_id.in_(league_team_ids(league)))
    if data.get('price') in (None, ''):
        held = FantasyTeamPlayer.get_or_none(mine)
        price = held.price if held else None
    else:
        price = max(0, int(data['price']))
    with DB.atomic():
        FantasyTeamPlayer.delete().where(mine).execute()
        FantasyTeamPlayer.create(player_id=player, fantasy_team_id=fantasy_team, player_name=player_name,
                                 fantasy_team_name=fantasy_team.name, price=price)
    return jsonify({'success': True}), 201


@fantasy_api.route('/undraft-player', methods=['POST'])
def undraft_player():
    """Remove a player from his team in the current league"""
    data = request.get_json() or {}
    league = current_league()
    team_ids = league_team_ids(league)
    deleted_count = FantasyTeamPlayer.delete().where((FantasyTeamPlayer.player_name == data['player_name'])
                                                     & FantasyTeamPlayer.fantasy_team_id.in_(team_ids)).execute() if team_ids else 0
    return jsonify({'success': True, 'deleted_count': deleted_count}), 200


@fantasy_api.route('/undroppable', methods=['PUT'])
def set_undroppable():
    """Do-not-drop protocol: mark (or unmark) a player the Pickup Desk may never suggest dropping, in the
    current league. Yahoo's can't-cut flags are the same column; a flag set here is never cleared by the sync."""
    data = request.get_json() or {}
    player = Player.get_or_none(Player.name == data.get('player_name'))
    if not player:
        return jsonify({'error': f"No player named {data.get('player_name')}"}), 404
    league = current_league()
    set_league_flags(league, player.id, undroppable=bool(data.get('undroppable', True)))
    return jsonify({'undroppable': get_undroppable_players(league)})


def _open_slots(slots, filled):
    open_slots = list(slots)
    for slot in filled:
        open_slots.remove(slot)
    return open_slots


@fantasy_api.route('/team-rosters', methods=['GET'])
def get_team_rosters():
    """Every team's roster in the current league, best first, with the slot each healthy starter
    fills (best_starters: the league's slots), the starters' average OVR, and the starting slots no
    healthy player on the roster can fill (`open_slots`). Category leagues: season OVR. Points
    leagues (owner, 2026-12-26): each player's `fpts` a game and `rank` (the Players tab's #) in the
    page's `stat_type`, best FPTS first."""
    league = current_league()
    player_stats = league_player_stats(league)
    suffix = STAT_SUFFIXES.get(request.args.get('stat_type') or default_stat_type(league), '_projected') if league.is_points else ''
    injured = set(get_injured_players())
    rosters = {}
    team_ids = league_team_ids(league)
    for ftp in (FantasyTeamPlayer.select().where(FantasyTeamPlayer.fantasy_team_id.in_(team_ids)) if team_ids else []):
        rosters.setdefault(ftp.fantasy_team_id_id, []).append(ftp.player_name)
    out = {}
    for team_id, names in rosters.items():
        starters = best_starters(league, [p for p in names if p not in injured], player_stats, suffix)
        score = lambda p: player_stats.get(p, {}).get(f'Z-SCORE{suffix}', 0)
        fpts = lambda p: player_stats.get(p, {}).get(f'FPTS{suffix}')   # None: a category league, or no line for him
        order = (lambda p: -1e9 if fpts(p) is None else fpts(p)) if league.is_points else score
        out[team_id] = {
            'players': [{'player_name': p, 'z_score': round(score(p)), 'is_injured': p in injured,
                         'fpts': None if fpts(p) is None else round(fpts(p), 1),
                         'rank': None if fpts(p) is None else player_stats[p].get(f'Z-RANK{suffix}'),
                         'positions': list(player_stats.get(p, {}).get('Positions') or ()), 'slot': starters.get(p)}
                        for p in sorted(names, key=order, reverse=True)],
            'score': round(sum(score(p) for p in starters) / len(starters)) if starters else 0,
            'open_slots': _open_slots(league.slots, starters.values()),
        }
    return jsonify({'teams': out, 'roster_size': league.roster_size, 'slots': league.slots})


@fantasy_api.route('/team-standings', methods=['GET'])
def get_team_standings():
    """A power ranking from each team's category totals, ranked per category. Not the league's
    real standings. view=per_game (default): roster strength, one game each of the best `active`
    players who fit the league's slots (best_starters), schedule-free. Points leagues have one
    category, so the rank sum is the rank by projected points. view=week: this fantasy week's projection,
    only games NBA teams actually play, daily-lineup leagues counting the best `active` players of
    each day (bench players fill empty days) and weekly-lineup leagues their starters' games.
    record: the team's real regular-season head-to-head W-L-T (matchup_results), in a guillotine league the current
    stage's only. standing: the place on that record (wins + ties/2, then FPTS / category points, then
    this ranking). cut: a guillotine stage's bottom `eliminated` of it. Points leagues show real results only: season (null before
    a finished week) is FPTS scored and allowed over all finished weeks, week_points the platform's score of
    this week's matchup so far (null before it starts)."""
    league = current_league()
    suffix = STAT_SUFFIXES.get(request.args.get('stat_type') or default_stat_type(league), '_projected')
    healthy_only = request.args.get('healthy_only', 'true').lower() == 'true'
    view = 'week' if request.args.get('view') == 'week' else 'per_game'
    player_stats = league_player_stats(league)
    injured = set(get_injured_players()) if healthy_only else set()

    # Guillotine: eliminated teams are out of the ranking (their players are free agents).
    teams = list(FantasyTeam.select().where((FantasyTeam.league == league.id) & FantasyTeam.eliminated_stage.is_null()))
    rosters = {t.id: [] for t in teams}
    if teams:
        for ftp in FantasyTeamPlayer.select().where(FantasyTeamPlayer.fantasy_team_id.in_(list(rosters))):
            if ftp.player_name in player_stats and ftp.player_name not in injured:
                rosters[ftp.fantasy_team_id_id].append(ftp.player_name)

    week_start = week_end = schedule = None
    if view == 'week' or league.is_points:
        week_start, week_end, _ = get_current_fantasy_week_dates(league)
    if view == 'week':
        schedule = week_schedule(week_start, week_end)

    team_totals = {}
    for team in teams:
        if view == 'week':
            # Daily lineups: player_week_games picks each day's best `active` from the whole roster.
            counted = rosters[team.id] if league.daily_lineups else best_starters(league, rosters[team.id], player_stats, suffix)
            games, wins = player_week_games(counted, player_stats, schedule, league, suffix, injured)
        else:
            counted = best_starters(league, rosters[team.id], player_stats, suffix)
            games = {p: 1 for p in counted}
            wins = {p: player_stats[p].get(f'WIN%{suffix}', 0) for p in counted}
        totals = calculate_team_totals(counted, player_stats, games, wins, league.categories, suffix)
        team_totals[team.id] = {'team': team_json(team), 'player_count': sum(1 for g in games.values() if g),
                                'games': sum(games.values()),
                                'category_totals': {c: totals.get(c + suffix, 0) for c in league.categories}}

    category_rankings = {}
    for category in league.categories:
        ordered = sorted(team_totals, key=lambda tid: team_totals[tid]['category_totals'][category],
                         reverse=category not in league.inverse_categories)
        category_rankings[category] = {tid: rank for rank, tid in enumerate(ordered, 1)}

    teams_data = [{**data,
                   'category_rankings': {c: category_rankings[c][tid] for c in league.categories},
                   'total_rank_sum': sum(category_rankings[c][tid] for c in league.categories)}
                  for tid, data in team_totals.items()]
    teams_data.sort(key=lambda x: x['total_rank_sum'])

    stage = league.stage_info()
    results = MatchupResult.select().where(MatchupResult.league == league.id)
    if stage and stage.get('stage'):   # records reset each guillotine stage
        results = results.where(MatchupResult.week.between(stage['first_week'], stage['last_week']))
    if league.settings['playoffs']['first_week']:   # seeding is the regular season: playoff results don't move it
        results = results.where(MatchupResult.week < league.settings['playoffs']['first_week'])
    records = {t.id: {'w': 0, 'l': 0, 't': 0} for t in teams}
    scores = dict.fromkeys(records, 0.0)
    for r in results:
        if r.team_id in records:
            for k in ('w', 'l', 't'):
                records[r.team_id][k] += getattr(r, k)
            scores[r.team_id] += r.score or 0

    def standing(i):   # worst first; a full tie goes against the lower-ranked team
        tid = teams_data[i]['team']['id']
        return records[tid]['w'] + records[tid]['t'] / 2, scores[tid], -i

    n_cut = stage.get('eliminated', 0) if stage else 0
    worst_first = sorted(range(len(teams_data)), key=standing)
    cut = set(worst_first[:n_cut])
    place = {i: rank for rank, i in enumerate(reversed(worst_first), 1)}

    season = {}
    if league.is_points:   # every finished week, earlier stages too: the platform's points for / against
        for r in MatchupResult.select().where(MatchupResult.league == league.id):
            if r.team_id in records and r.score is not None and r.opp_score is not None:
                s = season.setdefault(r.team_id, {'for': 0, 'against': 0, 'weeks': 0})
                s['for'] += r.score
                s['against'] += r.opp_score
                s['weeks'] += 1

    now = {}
    if league.is_points:   # sent with every view, so the toggle switches without a gap
        number = next((w['week'] for w in league.weeks() if w['start'] == week_start.isoformat()), None)
        scores = canon.scores(league, number) if number else {}
        now = {t.id: dict(zip(('for', 'against'), scores[t.platform_team_id])) for t in teams if t.platform_team_id in scores}

    for i, row in enumerate(teams_data):
        row['record'] = records[row['team']['id']]
        row['standing'] = place[i]
        row['cut'] = i in cut
        row['season'] = season.get(row['team']['id'])
        row['week_points'] = now.get(row['team']['id'])

    meta = category_meta(league.categories)
    return jsonify({'teams': teams_data, 'categories': [m['key'] for m in meta],
                    'category_names': {m['key']: m['label'] for m in meta}, 'category_meta': meta,
                    'active_slots': league.active_slots, 'view': view, 'stage': stage,
                    'playoffs': league.settings['playoffs'],
                    'week_start': week_start.isoformat() if week_start else None,
                    'week_end': week_end.isoformat() if week_end else None})


# ---------------------------------------------------------------- matchups

def _requested_week(league, week_start_param):
    if week_start_param:
        week_start, week_end, opponent = get_week_info_from_schedule(league, week_start_param)
        if not week_start:
            raise NotFound(f'{week_start_param} is not a week in this league\'s schedule')
        return week_start, week_end, opponent
    return get_current_fantasy_week_dates(league)


@fantasy_api.before_request
def _roster_version_at_start():
    """The roster version when the request STARTED: a response is stamped with it, never with a newer one a refresh
    produced meanwhile (that would pass old data off as new: frontend useRosterRefresh)."""
    import live_roster
    try:
        g.roster_version = live_roster.version(current_league())
    except Exception:   # no such league: the request itself errors elsewhere
        g.roster_version = None


@fantasy_api.after_request
def _roster_version_header(response):
    """X-Roster-Version: my roster in this league (live_roster.version) as of the request's start; a page loaded under
    another one reloads in place (frontend useRosterRefresh)."""
    if g.get('roster_version') is not None:
        response.headers['X-Roster-Version'] = str(g.roster_version)
    return response


@fantasy_api.route('/roster-sync', methods=['POST'])
def roster_sync():
    """Make my roster in the DB what Yahoo / Fantrax shows now (live_roster); pages load the DB first and call this after."""
    import live_roster
    league = current_league()
    changes = live_roster.refresh_my_team(league)
    return jsonify({'version': live_roster.version(league), 'changes': changes, 'status': live_roster.status(league.id)})


@fantasy_api.route('/roster-sync/league', methods=['GET', 'POST'])
def league_sync():
    """The long pull-down (frontend PullToSync). POST: my roster now, then the whole league in the background (rate limits:
    live_roster). GET: whether that is still running, or failed. Copies what the platform shows; a visitor can only start it."""
    import live_roster
    league = current_league()
    if request.method == 'GET':
        return jsonify({'running': live_roster.league_syncing(league), 'failed': live_roster.league_failed(league)})
    changes = live_roster.refresh_my_team(league)
    status = live_roster.status(league.id)
    running = not status['error'] and live_roster.sync_league(league)
    return jsonify({'version': live_roster.version(league), 'changes': changes, 'status': status, 'running': running,
                    'failed': live_roster.league_failed(league)})


@fantasy_api.route('/cache/after-pull', methods=['POST'])
def cache_after_pull():
    """A pull in another process finished (pulls.pull): rebuild the cached pages. This machine only: not in PUBLIC_WRITES."""
    import page_cache
    page_cache.after_pull(str((request.get_json(silent=True) or {}).get('source') or 'a pull')[:40])
    return jsonify({'ok': True}), 202


@fantasy_api.route('/submit-pickup', methods=['POST'])
def submit_pickup_route():
    """Send a pickup to Yahoo / Fantrax, in two calls. {add, drop}: what would be sent, and a token. {token, add, drop, bid}: send
    it. 409 = refused, nothing sent. Only from the owner's tailnet (_tailnet_submit)."""
    import submit_pickup
    data = request.get_json() or {}
    league, add, drop = current_league(), str(data.get('add') or ''), str(data.get('drop') or '') or None
    try:
        if 'token' in data:
            return jsonify(submit_pickup.confirm(league, data['token'], add, drop, data.get('bid')))
        return jsonify(submit_pickup.prepare(league, add, drop))
    except submit_pickup.Refused as e:
        return jsonify({'error': str(e)}), 409


@fantasy_api.route('/analyze')
def analyze():
    """Lineup Optimizer: my week against the opponent (lineup_optimizer.get_matchup). add/drop
    (repeatable): a what-if roster (day: when the claim is made). moves=true: the best pickups for the week's claims.
    Served from page_cache."""
    import page_cache
    from lineup_optimizer import get_matchup
    league = current_league()
    week_start, week_end, opponent = _requested_week(league, request.args.get('week_start'))
    try:   # day=YYYY-MM-DD: the what-if's claim date (a pickup plays from it, a drop until the day before)
        claim_day = date.fromisoformat(request.args['day']) if request.args.get('day') else None
    except ValueError:
        return jsonify({'error': 'day must be YYYY-MM-DD'}), 400
    timeframe = request.args.get('timeframe') or default_stat_type(league)
    if timeframe not in STAT_SUFFIXES:   # it goes into the cache key: a made-up one would force a rebuild every request
        return jsonify({'error': 'unknown timeframe'}), 400
    # add/drop go into the key too: real names only, each once
    adds, drops = (list(dict.fromkeys(request.args.getlist(k))) for k in ('add', 'drop'))
    names = set(adds + drops)
    # compared here, not only in SQL: MySQL also matches other cases and accents
    if names and names - {p.name for p in Player.select(Player.name).where(Player.name.in_(list(names)))}:
        return jsonify({'error': 'unknown player in add/drop'}), 400
    moves = request.args.get('moves', 'false').lower() == 'true'

    def build():
        result = get_matchup(league, timeframe, week_start, week_end, opponent, adds=adds, drops=drops, moves=moves, day=claim_day)
        if 'error' in result:
            return result, 422
        result['categories'] = category_meta(league.categories)
        return result, 200
    body, status = page_cache.serve(league, ('analyze', str(week_start), str(opponent), timeframe, tuple(sorted(adds)),
                                             tuple(sorted(drops)), moves, str(claim_day)), build)
    return jsonify(body), status


@fantasy_api.route('/plan')
def week_plan():
    """Pickup Desk week plan (claim_planner.py): every add, drop and IL move for the rest of the week, today's moves,
    win chance now vs with the plan. Yahoo daily points leagues; elsewhere {supported: false, reason}. Served
    from page_cache."""
    body, status = _week_plan(current_league())
    return jsonify(body), status


@fantasy_api.route('/plan-odds')
def week_plan_odds():
    """What each swap of /api/plan (same parameters) does to my title chance (title_odds.py): {running: true} while it
    is priced in the background. Not for a `keep` what-if: a public visitor could start run after run with them."""
    import title_odds
    league = current_league()
    if request.args.getlist('keep') or league.missing('season_odds'):
        return jsonify({'supported': False})
    plan, status = _week_plan(league)
    return jsonify(title_odds.ask(league, plan) if status == 200 else {'supported': False})


def _week_plan(league):
    """(body, status) of /api/plan for this request."""
    import page_cache
    from claim_planner import cached_week_plan
    week_start, week_end, opponent = _requested_week(league, request.args.get('week_start'))
    after = None
    if request.args.get('after') == 'previous':   # continue from the previous week's plan end state
        sched = sorted(s for s, _ in league.schedule)
        if week_start.isoformat() in sched and sched.index(week_start.isoformat()) > 0:
            after = get_week_info_from_schedule(league, sched[sched.index(week_start.isoformat()) - 1])
    timeframe = request.args.get('timeframe') or default_stat_type(league)
    if timeframe not in STAT_SUFFIXES:
        return {'error': 'unknown timeframe'}, 400
    # keep (repeatable): a what-if plan that may not drop these players of mine
    keep = tuple(sorted(set(request.args.getlist('keep'))))
    if set(keep) - set(get_all_my_team_players(league)):
        return {'error': 'keep: not on my roster'}, 400
    if len(keep) > 5:   # public: a cap on the what-ifs one roster can make
        return {'error': 'keep: at most 5 players'}, 400

    def build():
        try:
            return cached_week_plan(league, timeframe, week_start, week_end, opponent, after, keep), 200
        except RuntimeError as e:   # no feasible plan: a data gap, not a rule conflict
            return {'error': str(e)}, 422
    def cacheable(body):   # a plan built on copied lineups (a Yahoo read failed), cut by the solve budget or missing its view is not kept
        return (body.get('view') or not body.get('supported')) and not (body.get('solver') or {}).get('budget_hit') and \
            not body.get('title_pending') and \
            not any("stored lineups could not be read" in w for w in body.get('warnings') or [])
    import title_odds
    return page_cache.serve(league, ('plan', str(week_start), str(opponent), timeframe,
                                     str(after[0]) if after else None, keep, title_odds.held_stamp(league.id)), build, cacheable)


@fantasy_api.route('/trade-board')
def trade_board_get():
    """Offer board (trade_board.py): the best x-for-(x-1) trades with no scrub offered, ranked by my title chances, and each
    offer's status. A missing or stale board starts a background rebuild (~10 min; `running`)."""
    import trade_board
    league = current_league()
    if not league.capabilities()['trade_finder']:
        return jsonify({'supported': False, 'reason': league.missing_trade_finder()})
    return jsonify({'supported': True, **trade_board.board(league)})


@fantasy_api.route('/trade-board/refresh', methods=['POST'])
def trade_board_refresh():
    import trade_board
    league = current_league()
    if not league.capabilities()['trade_finder']:
        return jsonify({'error': league.missing_trade_finder()}), 400
    return jsonify({'started': trade_board.start(league.id), 'running': True})


@fantasy_api.route('/trade-board/search', methods=['POST'])
def trade_board_search():
    """{player}: every offer that brings me that player (another team's), rated like the board, in the background (~2 min;
    `search_running`, result in /trade-board `search`)."""
    import trade_board
    league = current_league()
    if not league.capabilities()['trade_finder']:
        return jsonify({'error': league.missing_trade_finder()}), 400
    player = str((request.get_json(silent=True) or {}).get('player', ''))
    if player not in trade_board.search_targets(league):
        return jsonify({'error': 'not an active, healthy player on another roster in this league'}), 400
    return jsonify({'started': trade_board.start(league.id, want=player), 'running': True})


@fantasy_api.route('/trade-board/status', methods=['POST'])
def trade_board_status():
    """{key, status: open|offered|declined|accepted, partner, give, get}: the owner marks an offer sent, declined or back open."""
    import trade_board
    league = current_league()
    body = request.get_json(silent=True) or {}
    if not body.get('key'):
        return jsonify({'error': 'key is required'}), 400
    try:
        trade_board.set_status(league, str(body['key'])[:40], body.get('status', 'declined'), str(body.get('partner', ''))[:10],
                               body.get('give') or [], body.get('get') or [])
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    return jsonify({'ok': True})


@fantasy_api.route('/stage-plan')
def stage_plan():
    """Guillotine: the claims for each remaining week of the current stage (lineup_optimizer.plan_stage)."""
    from lineup_optimizer import plan_stage
    import page_cache
    league = current_league()
    timeframe = request.args.get('timeframe') or default_stat_type(league)
    if timeframe not in STAT_SUFFIXES:
        return jsonify({'error': 'unknown timeframe'}), 400

    def build():
        result = plan_stage(league, timeframe)
        return result, 422 if 'error' in result else 200
    body, status = page_cache.serve(league, ('stage-plan', timeframe), build)
    return jsonify(body), status


@fantasy_api.route('/start-day/status')
def start_day_status():
    """The Start tab's badge: does the league have a crowded day (more healthy players with a game than active
    slots), and which days of this week (start_day.status). Cached 60 s, then by page_cache."""
    import start_day
    return jsonify(start_day.status(current_league()))


@fantasy_api.route('/start-day')
def start_day_lineups():
    """Who to start on a crowded day: must-starts, the toss-ups for the open spots, the swing in expected
    categories and week-win chance (start_day.lineups). ?day=YYYY-MM-DD (a day left this week), default today."""
    import start_day
    try:
        day = date.fromisoformat(request.args['day']) if request.args.get('day') else None
    except ValueError:
        return jsonify({'error': 'day must be YYYY-MM-DD'}), 400
    return jsonify(start_day.lineups(current_league(), day))


# ---------------------------------------------------------------- projections (NBA-wide)

def _projection_season():
    return request.args.get('season') or season_label()


@fantasy_api.route('/projections/teams', methods=['GET'])
def get_team_projections():
    """Each team's projected wins: every source, the accuracy-weighted index, its range, the owner's
    adjustment, and last season's record."""
    from projections import team_projection_index, team_strength, TEAM_SOURCE_WEIGHT
    season = _projection_season()
    index = team_projection_index(season)
    strength = team_strength(season)
    sources = sorted({s for row in index.values() for s in row['sources']},
                     key=lambda s: -TEAM_SOURCE_WEIGHT.get(s, 1.0))
    teams = []
    for team in Team.select().order_by(Team.name):
        row = index.get(team.name)
        teams.append({'team': team.name, 'abbreviation': team.abv,
                      'sources': row['sources'] if row else {}, 'index': round(row['wins'], 1) if row else None,
                      'low': row['low'] if row else None, 'high': row['high'] if row else None,
                      'adjustment': row['adjustment'] if row else 0.0,
                      'final': round(row['final'], 1) if row else None,
                      'strength': round(strength.get(team.name, 0.5), 3),
                      'last_record': [team.wins, team.losses] if team.record_season != season else None})
    return jsonify({'season': season, 'teams': teams,
                    'sources': [{'key': s, 'weight': TEAM_SOURCE_WEIGHT.get(s, 1.0)} for s in sources]})


@fantasy_api.route('/projections/teams', methods=['PUT'])
def put_team_projection():
    """The owner's adjustment to a team's projected wins (+/- wins; 0 removes it)."""
    from fantasy_database import TeamProjection
    data = request.get_json() or {}
    season = data.get('season') or season_label()
    team = Team.get_or_none(Team.name == data.get('team'))
    if team is None:
        return jsonify({'error': f"no team {data.get('team')!r}"}), 400
    try:
        adjustment = float(data.get('adjustment') or 0)
    except (TypeError, ValueError):
        return jsonify({'error': 'the adjustment must be a number of wins'}), 400
    if abs(adjustment) > 40:
        return jsonify({'error': 'the adjustment must be within 40 wins'}), 400
    TeamProjection.delete().where((TeamProjection.season == season) & (TeamProjection.source == 'owner')
                                  & (TeamProjection.team == team.name)).execute()
    if adjustment:
        TeamProjection.create(season=season, source='owner', team=team.name, wins=adjustment)
    return jsonify({'team': team.name, 'adjustment': adjustment})


@fantasy_api.route('/projections/players', methods=['GET'])
def get_player_projections():
    """Players' projections for the current league's view: the blended line, each source's line,
    the owner's adjustment, and the league's projection rank and $."""
    from projections import player_lines
    season = _projection_season()
    league = current_league()
    lines = player_lines(season)
    by_player = {}
    for row in PlayerProjection.select().where(PlayerProjection.season == season).dicts():
        by_player.setdefault(row['player_id'], {})[row['source']] = row
    player_stats = league_player_stats(league)
    calculate_auction_values(player_stats, league, value_key='VALUE_proj', out_key='AUCTION_VALUE_proj')
    ids = {p.name: p for p in Player.select(Player.id, Player.name, Player.team, Player.pos)
           .where(Player.id.in_(list(lines)))}
    search = (request.args.get('q') or '').strip().lower()
    try:
        limit = max(1, min(int(request.args.get('limit', 250)), 600))
    except ValueError:
        return jsonify({'error': 'limit must be a whole number'}), 400
    adjustments = {a.player_id: a for a in ProjectionAdjustment.select().where(ProjectionAdjustment.season == season)}
    shown = ['gp', 'min', 'pts', 'reb', 'ast', 'stl', 'blk', 'fg3m', 'tov', 'fga', 'fta']
    rows = []
    for name, stats in player_stats.items():
        player = ids.get(name)
        if player is None or 'RANK_proj' not in stats:
            continue
        if search and search not in name.lower():
            continue
        line = lines[player.id]
        adj = adjustments.get(player.id)
        rows.append({'id': player.id, 'name': name, 'team': player.team, 'position': player.pos,
                     'type': line['type'], 'expert_weight': line['expert_weight'],
                     'rank': stats['RANK_proj'], 'auction_value': stats.get('AUCTION_VALUE_proj', 1),
                     'fpts': stats.get('FPTS_proj') if league.is_points else None,
                     'what_if': _what_if_json(player_stats, league, name),
                     **_ros_json(stats, league),
                     'line': {k: round(line[k], 2) for k in shown},
                     'sources': {s: {k: round(r[k], 2) if r.get(k) is not None else None for k in shown}
                                 for s, r in by_player.get(player.id, {}).items()},
                     'adjustment': {'production': adj.production, 'games': adj.games, 'note': adj.note} if adj else None})
    rows.sort(key=lambda r: r['rank'])
    return jsonify({'season': season, 'players': rows[:limit], 'total': len(rows)})


@fantasy_api.route('/projections/players/<int:player_id>', methods=['PUT'])
def put_player_projection(player_id):
    """The owner's adjustment to a player's projection: `production` scales every counting stat and
    minutes (1.1 = +10%), `games` replaces projected games; 1.0 and no games removes it."""
    data = request.get_json() or {}
    season = data.get('season') or season_label()
    if Player.get_or_none(Player.id == player_id) is None:
        return jsonify({'error': f'no player {player_id}'}), 404
    try:
        production = float(data.get('production') if data.get('production') not in (None, '') else 1.0)
        games = float(data['games']) if data.get('games') not in (None, '') else None
    except (TypeError, ValueError):
        return jsonify({'error': 'production and games must be numbers'}), 400
    if not 0.3 <= production <= 2.0 or (games is not None and not 0 <= games <= 82):
        return jsonify({'error': 'production must be 0.3-2.0 and games 0-82'}), 400
    ProjectionAdjustment.delete().where((ProjectionAdjustment.season == season)
                                        & (ProjectionAdjustment.player_id == player_id)).execute()
    if production != 1.0 or games is not None:
        ProjectionAdjustment.create(season=season, player_id=player_id, production=production, games=games,
                                    note=(data.get('note') or '')[:255] or None)
    return jsonify({'id': player_id, 'production': production, 'games': games})


@fantasy_api.route('/pickups')
def pickups():
    """Free agents ranked by how many more categories they'd win you in a week, with the best drop
    (lineup_optimizer.get_pickup_candidates). Judged against the week's opponent once its roster
    is in, else the league's average team, else an evenly matched team."""
    import page_cache
    from lineup_optimizer import get_pickup_candidates
    league = current_league()
    week_start, week_end, opponent = _requested_week(league, request.args.get('week_start'))
    try:
        limit = max(1, min(int(request.args.get('limit', 40)), 100))
    except ValueError:
        return jsonify({'error': 'limit must be a whole number'}), 400
    timeframe = request.args.get('timeframe') or default_stat_type(league)

    def build():
        result = get_pickup_candidates(league, week_start, week_end, opponent, timeframe, limit=limit)
        if 'error' in result:
            return result, 422
        abbreviations = _team_abbreviations()
        for candidate in result['candidates']:
            team = candidate['team']
            candidate['team_abv'] = abbreviations.get(team) or abbreviations.get(TEAM_DICT.get(team, team)) or team[:3].upper()
        result['categories'] = category_meta(league.categories)
        return result, 200
    body, status = page_cache.serve(league, ('pickups', str(week_start), str(opponent), timeframe, limit), build)
    return jsonify(body), status


# ---------------------------------------------------------------- daily leaders (live)

@fantasy_api.route('/daily-leaders', methods=['GET'])
def get_daily_leaders():
    """Every stat line of a date (default: yesterday until noon Eastern, then today), scored by the league and marked
    mine / taken / free, plus tonight's games. ESPN is refetched every 75 s while games are on (a background poller does
    it unasked); ?refresh=1 asks sooner, at most once a minute (daily_leaders.py)."""
    from daily_leaders import daily_leaders
    date_str = request.args.get('date')
    try:
        target_date = datetime.strptime(date_str, '%Y-%m-%d').date() if date_str else None
    except ValueError:
        return jsonify({'error': 'Invalid date format. Use YYYY-MM-DD'}), 400
    league = current_league()
    result = daily_leaders(league, target_date, force=request.args.get('refresh') == '1')
    result['categories'] = category_meta(league.categories)
    return jsonify(result)


@fantasy_api.route('/player-card', methods=['GET'])
def get_player_card():
    """One player's game log (regular season + preseason) and Projection / Preseason / Season / Last 10 /
    Last 5 averages in the league's categories (player_card.py). ?id=<NBA id> or ?name=."""
    from player_card import card
    pid = request.args.get('id', type=int)
    result = card(current_league(), player_id=pid, name=request.args.get('name'))
    if result is None:
        return jsonify({'error': 'player not found'}), 404
    return jsonify(result)


@app.route('/favicon.ico')
def favicon():
    """Serve a basic favicon response"""
    return '', 204  # No Content response


# The API lives under /api; everything else is the React app (one origin, like the other apps).
app.register_blueprint(fantasy_api, url_prefix='/api')

# Keep today's Daily Leaders current in the background (not under pytest: no network in tests).
if 'pytest' not in sys.modules:
    import page_cache
    from daily_leaders import start_poller
    page_cache.serving = True
    start_poller()
    rotation.start_poller()
    page_cache.keep_players_warm(_players_json)

# Serve the built React app (npm --prefix frontend run build). Unknown paths get index.html.
FRONTEND_BUILD = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'frontend', 'build')


@app.route('/', defaults={'path': ''})
@app.route('/<path:path>')
def serve_frontend(path):
    # safe_join before any filesystem call: on Windows an absolute or \\host\share path would replace the
    # base folder in os.path.join, and isfile on it probes the disk (or signs in to a remote share).
    full = safe_join(FRONTEND_BUILD, path) if path else None
    if full and os.path.isfile(full):
        response = send_from_directory(FRONTEND_BUILD, path)
        if path.startswith('static/'):   # the build puts a content hash in these names: never ask again
            response.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
        return response
    if not os.path.isfile(os.path.join(FRONTEND_BUILD, 'index.html')):
        return jsonify({'error': 'frontend not built: run npm --prefix frontend run build'}), 404
    return send_from_directory(FRONTEND_BUILD, 'index.html')


if __name__ == '__main__':
    # Loopback by default; set FANTASY_HOST to expose it. Never combine FLASK_DEBUG=1 with a
    # non-loopback host: the Werkzeug debugger runs arbitrary code for anyone who can reach it.
    app.run(host=os.getenv('FANTASY_HOST', '127.0.0.1'), port=int(PORT),
            debug=os.getenv('FLASK_DEBUG') == '1')
