"""Weekly matchups: a roster's week against its opponent, the pickups that help most, and what-ifs.

One model for the Lineup Optimizer and this CLI. A team's week is the games its
players make the lineup for (player_week_games: daily leagues fill each day's slots, weekly
leagues play their best starters every game). Each category total has a variance from game-to-game
noise, and the chance of beating the opponent in it is normal on the difference
(category_win_chances). A roster's value is its expected categories won; a points league has one
category (FPTS), so that is its chance of winning the week.

    python lineup_optimizer.py [league] [timeframe] [moves] [plan]   # plan: a guillotine stage's claims, week by week
"""
from collections import namedtuple
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from itertools import combinations
from statistics import mean

from fantasy_database import FantasyTeam, FantasyTeamPlayer, MatchupResult, Player
from player_stats import (league_player_stats, week_schedule, player_week_games, best_starters, team_week_totals,
                          calculate_team_totals, AVAILABILITY, TODAY_AVAILABILITY, today_chance,
                          average_week_totals, category_win_chances, category_margins, shot_rate, week_win_chance, small_sample_floor, STAT_SUFFIXES, default_stat_type)
from week_actuals import week_actuals, lineup_of
import canon as canon_mod
import daily_leaders
import availability
import nba_rotation
from fantasy_team_helper import (get_all_my_team_players, get_all_taken_players, my_il_players, claims_left, get_available_players, get_waiver_dates, get_current_fantasy_week_dates,
                                 get_undroppable_players, get_injured_players, get_day_to_day_players, get_team_by_abv)

Side = namedtuple('Side', 'totals games wins carried scheduled')  # a roster's week: team_week_totals, games, wins per player, the played part (week_actuals), games still to play if everyone plays (the platform's total)
# One pickup (add) for one drop (None = open spot), made on `day`: the add plays from that day, the drop until
# the day before (a mid-week claim; player_week_games `windows`). gain: change in expected categories won;
# key: what moves are ranked by (gain, then the margin tie-break, see _value).
Move = namedtuple('Move', 'key gain add drop side chances day')
MARGIN_WEIGHT = 0.01  # a whole SD of lead in a category counts as 1% of a category won
MOVE_POOL = 250      # free agents with games this week tried per claim, best Z-VALUE first (the best move
                     # sat at rank 130 of 421 on 2026-10-13, so 150 was cutting it close)
CLAIM_WAIT = 0.001     # categories a claim loses per day it waits past his first claim day: a rival may take him (a chosen small cost, not fitted)
NEXT_CLAIM_POOL = 30  # later claims only retry the best candidates of the claim before


def timeframe_suffix(timeframe):
    """The key suffix of a stats choice. Callers pass the league's `default_stat_type`."""
    return STAT_SUFFIXES.get(timeframe or 'projected', '_projected')


def _active_roster(league):
    """(my roster without the injured-list slot, the injured-list players): IL players hold no spot and score nothing."""
    il = my_il_players(league)
    return [p for p in get_all_my_team_players(league) if p not in il], sorted(il)


def _injury_statuses(names):
    """{name: Yahoo's status (O, INJ, Q, ...)} for the players who have one: the page flags my Out players and healthy IL ones."""
    return {p.name: p.injury_status for p in Player.select(Player.name, Player.injury_status)
            .where(Player.name.in_(list(names)) & Player.injury_status.is_null(False)) if p.injury_status}


RETURN_MIN_CHANCE = 0.5   # a returning player's game counts (at its chance) only from here up: below it he is out that day


def returning_players(stats, injured, schedule, today, dates=None, odds=None):
    """{name: {day: chance he plays}} for the Out players (Yahoo O/INJ) ESPN gives a return date: each of his team's
    games from today, 1 - role_minutes Season.p_out (ESPN's date with the SLIP spread, tonight's NBA sheet; after a short
    date the absence-streak table for his first game on/after it, then `back()`, ~.75 to play for rotation players; a game-time probable / questionable note after 5+ missed games beats the table, injury_reports.GTD_PLAYS). A game under RETURN_MIN_CHANCE is left out (0): a long shot still
    ranks at his full score in a daily lineup and would push a healthy bench player out of the layers. An Out
    player with no ESPN date is here only while the absence is fresh (24+ minute players first tagged Out played the next team
    game 55%, the ones after 66-68%: 2026-12-21, n=136); a longer one is out all week. {} when the model can't be built.
    `dates`: a dict filled with {name: ESPN return date} for every Out player who has one (the week plan's IL rule).
    `odds`: a dict filled with {name: {day: chance}} before that cut, but 0 for one under it before ESPN's date (what the page shows)."""
    import role_minutes
    s = role_minutes.season(today)
    if s is None:
        return {}
    ctx = role_minutes.context(today, role_minutes.tonight_sheet(today))
    out = {}
    for name in injured:
        st = stats.get(name)
        pid = st and st.get('NBA_ID')
        rep = ctx['reports'].get(pid) if pid is not None else None
        team = s.abv_of_full.get(st.get('TEAM')) if st else None
        dated = rep and rep.get('status') == 'Out' and rep.get('return_date')
        # no date yet: only a fresh absence (at most one game missed) gets chances, from the absence table; more often than not
        # he plays again within the week. Longer ones with no date stay out all week.
        fresh = not dated and s.injury.get(pid) != 'OFS' and s.last_team.get(pid) == team and s.streak.get((team, pid), 0) <= 1
        if not team or not (dated or fresh):
            continue
        if dated and dates is not None:
            rd = rep['return_date']
            dates[name] = rd if isinstance(rd, date) else date.fromisoformat(str(rd)[:10])
        days = sorted(d for d in schedule.get(st['TEAM'], {}) if d >= today)
        chance = {d: round(1.0 - s.p_out(pid, team, d, k, ctx), 3) for d, k in s.team_days(team, days).items()}
        if odds is not None:
            back = dates.get(name) if dates else None
            odds[name] = {d: 0.0 if back and d < back and c < RETURN_MIN_CHANCE else c for d, c in chance.items()}
        chance = {d: c if c >= RETURN_MIN_CHANCE else 0.0 for d, c in chance.items()}
        if any(chance.values()):
            out[name] = chance
    return out


def beside_healthy(returning, stats, schedule, today):
    """Season view: a returner's chance beside a healthy player's at the same distance. His games-played rate
    (availability.py) already counts the games anyone misses and those he has missed, so the chance he is back must not
    count them again: p_out's `back()` held a short injury at .75 to the season's last game while a long one climbed to 1
    (owner 2027-01-01: giving up two stars read as a title gain). Where p_out reads a long date (Out, long, no game-time
    note after a long absence) the figure is already P(he is back): unchanged."""
    import role_minutes
    from injury_reports import GTD_MIN_MISSED, GTD_PLAYS, gtd_word
    s = role_minutes.season(today)
    if s is None or not returning:
        return returning
    reports = role_minutes.context(today, role_minutes.tonight_sheet(today))['reports']
    out = {}
    for name, chance in returning.items():
        st = stats.get(name) or {}
        pid, team = st.get('NBA_ID'), s.abv_of_full.get(st.get('TEAM'))
        rep = reports.get(pid) or {}
        note = gtd_word(rep) in GTD_PLAYS and s.streak.get((team, pid), 0) >= GTD_MIN_MISSED   # p_out then uses back()
        if rep.get('status') == 'Out' and rep.get('return_date') and rep.get('quality') == 'long' and not note:
            out[name] = chance
            continue
        ahead = s.team_days(team, sorted(d for d in schedule.get(st['TEAM'], {}) if d >= today))
        out[name] = {d: min(1.0, c / (1.0 - s.healthy_out(pid, ahead[d]))) if d in ahead else c for d, c in chance.items()}
    return out


def _roster(team):
    return [ftp.player_name for ftp in FantasyTeamPlayer.select().where(FantasyTeamPlayer.fantasy_team_id == team.id)]


class Week:
    """Everything one league-week needs, loaded once: stats as the league sees them, the NBA
    schedule, injuries."""

    def __init__(self, league, week_start, week_end, role_minutes=True):
        self.league = league
        self.use_role_minutes = role_minutes   # False: every game at the player's usual minutes (the pre-2026-11-03 model)
        self._factors, self._shots, self._points = {}, {}, {}
        self.week_start, self.week_end = week_start, week_end
        self.stats = league_player_stats(league)
        self.schedule = week_schedule(week_start, week_end)
        self.injured = set(get_injured_players())
        self.doubtful = get_day_to_day_players()   # {name: chance he plays his next game}
        tagged = self.injured | set(self.doubtful)
        self.doubtful = nba_rotation.tonight_doubtful(self.doubtful, daily_leaders.nba_today())   # a Confirmed starter is not doubtful
        if week_start > daily_leaders.nba_today():   # a day-to-day tag is about his next game: a later week's only when he has none before it
            before = week_schedule(daily_leaders.nba_today(), week_start - timedelta(days=1))
            self.doubtful = {n: c for n, c in self.doubtful.items() if n in self.stats and not before.get(self.stats[n]['TEAM'])}
        # A week under way: games already played are facts (self.actual), the model projects only the rest.
        # Canon: the platform's own lineups for the played days (adds, drops, bench moves, the opponent's real lineup);
        # None = no provider / unreachable: the played part falls back to the best-fit guess (week_actuals.carried).
        # Both are network calls, so they run side by side.
        from projections import norm_name
        today = self.today = daily_leaders.nba_today()
        # own play rate for untagged players (owner 2026-12-22); a tag's chance stays on the flat AVAILABILITY
        self.use_rates({p: r for p, r in availability.rates(today, AVAILABILITY, league, availability.CLOSED_MISS).items() if p not in tagged},
                       availability.second_nights(availability.team_days(week_start - timedelta(days=1))))
        with ThreadPoolExecutor(max_workers=1) as pool:
            fetching = pool.submit(canon_mod.load, league, week_start, week_end, today, norm_name) if today >= week_start else None
            self.actual = week_actuals(week_start, week_end, today)
            self.canon = fetching.result() if fetching else None
        if not self.actual:
            self.canon = None
        self.remaining, self.day_weights = self.actual.remaining(self.schedule) if self.actual else (self.schedule, None)
        me = get_team_by_abv(league, league.my_team) if league.my_team else None
        self.my_canon = me.platform_team_id if me else None
        self.waivers = get_waiver_dates(league)   # {free agent: the day he clears waivers}
        # Out players ESPN expects back this week: they play from then on at that chance (still in `injured`: IL rules)
        self.return_dates = {}   # {Out player: ESPN return date}
        self.return_odds = {}    # {Out player: {day: chance he plays}}, long shots included: only the page reads it
        try:
            self.returning = returning_players(self.stats, self.injured, self.schedule, today, self.return_dates, self.return_odds)
        except Exception as e:   # never block the optimizer on it
            print(f'returning players: {e}')
            self.returning = {}
        self.opponent_now = None   # {category: total so far} of the opponent Week.opponent last returned

    def use_rates(self, rates, b2b, season=False):
        """Each player's own chance to play (availability.rates; a player not in it plays at the flat AVAILABILITY) and the
        {(NBA team, day)} second nights. `season`: season_odds' view (no tonight rule, no seats by position)."""
        self.avail, self.season_view = rates, season
        if season and getattr(self, 'returning', None):
            self.returning = beside_healthy(self.returning, self.stats, self.schedule, self.today)
        self.avail_scale = availability.day_scale([p for p in rates if p in self.stats], lambda p: self.stats[p]['TEAM'],
                                                  self.schedule, rates, b2b, AVAILABILITY)
        if not season:   # tonight's absences are tagged by now: a regular plays at TODAY_AVAILABILITY, whatever his rate
            for p, days in self.avail_scale.items():
                if today_chance(self.stats[p]) == TODAY_AVAILABILITY:
                    days.pop(self.today, None)

    def minutes_factor(self, suffix):
        """{player: {day: factor}}: each remaining game's expected minutes (teammates out or back, ESPN return dates,
        tonight's NBA sheet) over the minutes his `suffix` numbers carry (role_minutes.factors). Built once per suffix;
        {} when switched off or the model can't be built (every game at his usual minutes)."""
        if not self.use_role_minutes:
            return {}
        if suffix not in self._factors:
            import role_minutes
            days = sorted({d for g in self.schedule.values() for d in g})   # the whole week (score_judge narrows remaining)
            try:
                self._shots[suffix] = {}
                self._factors[suffix] = role_minutes.factors(self.stats, days, suffix, shots=self._shots[suffix])
            except Exception as e:   # never block the optimizer on it
                print(f'role_minutes factors: {e}')
                self._factors[suffix], self._shots[suffix] = {}, {}
        return self._factors[suffix]

    def star_shots(self, suffix):
        """{player: {day: star shots / 10}}: his star teammates out or back, against what his numbers carry (role_minutes.factors)."""
        self.minutes_factor(suffix)
        return self._shots.get(suffix, {})

    def points_factor(self, suffix):
        """Points leagues: {player: {day: factor}} on his FPTS a game: minutes_factor x what the star shots do to his scoring."""
        if suffix not in self._points:
            out = {p: dict(days) for p, days in self.minutes_factor(suffix).items()}
            for p, days in self.star_shots(suffix).items():
                rate = shot_rate(self.stats[p], self.league, suffix)
                for d, x in days.items():
                    out.setdefault(p, {})[d] = out.get(p, {}).get(d, 1.0) * (1 + rate * x)
            self._points[suffix] = out
        return self._points[suffix]

    @property
    def start_day(self):
        """The first day a claim can take effect: today in a week under way, else the week's first day."""
        return max(self.week_start, self.actual.today) if self.actual else self.week_start

    def first_claim_day(self, name):
        """The first day a claim on him can take effect. A player on waivers (`waivers`: the date Yahoo shows him
        clearing, `waiver_date`) is claimable from that day (owner saw PJ Washington listed Nov 10, 2026); a plain
        free agent can be claimed now."""
        cleared = self.waivers.get(name)
        return max(self.start_day, cleared) if cleared else self.start_day

    def add_games(self, name):
        """The days of his team's games a claim could still catch (unplayed, not under way, and not before he
        clears waivers: a claim on him lands on that day), earliest first."""
        team = self.stats[name]['TEAM']
        tipped = self.actual.tipped if self.actual else ()
        first = self.first_claim_day(name)
        back = self.returning.get(name, {}) if name in self.injured else None   # Out: only the games he is expected back for
        return sorted(d for d in self.remaining.get(team, {}) if d >= first and (team, d) not in tipped and (back is None or back.get(d)))

    def add_days(self, name):
        """The days a pickup can start from, earliest first: now (a drop that is not worth keeping goes at once), then
        each of his team's games that has not tipped (adding him later keeps the drop's earlier games). An Out player: from his
        return only."""
        games = self.add_games(name)
        if not games or name in self.injured:
            return games
        return sorted({self.first_claim_day(name), *games})

    def can_drop_on(self, name, day):
        """A player whose team's game is under way is locked in his slot: no claim can drop him that day."""
        return not (self.actual and (self.stats.get(name, {}).get('TEAM'), day) in self.actual.tipped)

    def waiting_starters(self, key, names):
        """Those of `names` whom the platform has in a starting slot of team `key` today, whose game has tipped (or ended), and
        who have no line: their slot is locked. Raynaud, 2026-12-21: C read as open for his first minutes, so the plan filled it."""
        from projections import norm_name
        waiting = self.canon.waiting.get(key, {}).get(self.today, ()) if self.canon and self.actual else ()
        started = lambda team: (team, self.today) in self.actual.tipped or self.actual.left.get((team, self.today)) == 0  # noqa: E731
        return [p for p in names if norm_name(p) in waiting and p in self.stats and started(self.stats[p]['TEAM'])] if waiting else []

    def team(self, players, suffix, owned=None, windows=None, canon=None, sit=()):
        """Side for a roster. Weekly-lineup leagues count their best healthy starters' games.
        `owned`: who the played games belong to (default `players`). A what-if roster passes today's: a
        pickup adds only the games still to play, a drop keeps the games he already played for you.
        `windows`: {player: (first day, last day)} for mid-week adds and drops (player_week_games).
        `canon`: the platform team id whose real lineups are the played part (default: mine; False: none, a guess).
        `sit`: {(player, day)} games left out by choice (player_week_games)."""
        league = self.league
        players = [p for p in players if p in self.stats]
        owned = [p for p in (owned if owned is not None else players) if p in self.stats]
        if not league.daily_lineups:
            players = list(best_starters(league, [p for p in players if p not in self.injured], self.stats, suffix))
        carried, locked, taken, held = None, (), None, None
        tipped = self.actual.tipped if self.actual else ()
        key = self.my_canon if canon is None else canon
        lines = self.canon.lines.get(key) if (self.canon and key) else None
        if self.actual and lines is not None:
            from projections import norm_name
            carried = self.actual.canon_carried(lines, league)
            if league.daily_lineups:
                mine = {norm_name(p): p for p in owned}
                locked = {(mine[nn], day) for day, got in lines.items() for nn in got if nn in mine}
                taken = {day: len(got) for day, got in lines.items()}
                held = {day: [fx.get('slot') for fx in got.values()] for day, got in lines.items()}
                for p in self.waiting_starters(key, owned):   # locked in his slot with no line yet: it is not open
                    held.setdefault(self.today, []).append(self.canon.waiting[key][self.today][norm_name(p)])
                    if p not in self.returning or self.returning[p].get(self.today, 0) > 0:   # ruled out tonight: he holds the slot, plays nothing
                        locked.add((p, self.today))
                    taken[self.today] = taken.get(self.today, 0) + 1
        elif self.actual:
            starters = None if league.daily_lineups else set(best_starters(league, owned, self.stats, suffix))
            carried = self.actual.carried(owned, self.stats, league, suffix, starters)
            lineups = lineup_of(self.actual, owned, suffix)
            locked = {(p, day) for day, got in lineups.items() for p in got}
            taken = {day: len(got) for day, got in lineups.items()}
            tipped = {k for k in tipped if self.actual.left.get(k, 1.0) < 1}   # due but not on yet: nobody has a line, so all would count 0
        points = league.is_points   # one category, FPTS: the star shots are in its factor
        mf = self.points_factor(suffix) if points else self.minutes_factor(suffix)
        shots = {} if points else self.star_shots(suffix)
        eff, shot_games = {}, {}
        out = self.injured - set(self.returning)
        games, wins, game_var = player_week_games(players, self.stats, self.remaining, league, suffix, out,
                                                  availability=AVAILABILITY, variance=True, day_weights=self.day_weights,
                                                  tipped=tipped, locked=locked, taken=taken,
                                                  windows=windows, doubtful=self.doubtful, minutes_factor=mf, effective=eff, sit=sit,
                                                  play_chance=self.returning, today=None if self.season_view else self.today, seats=not self.season_view,
                                                  held=held, avail_scale=self.avail_scale, shots=shots, shot_games=shot_games)
        totals = team_week_totals(players, self.stats, eff if mf else games, wins, league.categories, suffix, game_var, carried,
                                  games_played=games if mf else None, shot_games=shot_games)
        # what Yahoo's "games played x/y" total counts: every scheduled game that fits the slots, no availability or injury discount
        scheduled = player_week_games(players, self.stats, self.remaining, league, suffix, (), day_weights=self.day_weights,
                                      tipped=tipped, locked=locked, taken=taken, windows=windows, sit=sit)[0]
        return Side(totals, games, wins, carried, round(sum(scheduled.values())))

    def so_far(self, carried):
        """{category: total so far} for a played part (week_actuals carried), or None before the first game."""
        if carried is None:
            return None
        totals = calculate_team_totals([], self.stats, {}, {}, self.league.categories, '', carried)
        return {c: totals[c] for c in self.league.categories}

    def opponent(self, opponent_abv, suffix):
        """(label, weekly totals) a roster is judged against: the week's opponent once its roster is
        in, else the average of the league's other teams still playing, else (None, None)."""
        league = self.league
        team = get_team_by_abv(league, opponent_abv) if opponent_abv else None
        if team is not None and any(p in self.stats for p in _roster(team)):
            side = self.team(_roster(team), suffix, canon=team.platform_team_id or False)
            self.opponent_now = self.so_far(side.carried)
            return team.name, side.totals
        sides = [self.team(roster, suffix, canon=t.platform_team_id or False)
                 for t, roster in ((t, _roster(t)) for t in FantasyTeam.select().where(
                     (FantasyTeam.league == league.id) & (FantasyTeam.abv != league.my_team)
                     & FantasyTeam.eliminated_stage.is_null()))
                 if any(p in self.stats for p in roster)]
        others = [side.totals for side in sides]
        nows = [self.so_far(side.carried) for side in sides]
        self.opponent_now = {c: mean(n[c] for n in nows) for c in league.categories} if nows and all(nows) else None
        return ('league average', average_week_totals(others)) if others else (None, None)

    def available(self):
        """Everyone a claim could add: the healthy free agents, and the Out ones more likely than not to play a game of this week on
        ESPN's return date (owner 2027-01-02). Daily lineups only: a weekly lineup never starts a player who is Out."""
        dated = {p for p, days in self.returning.items() if p in self.return_dates and max(days.values()) >= 0.5}   # .5: season_odds sets RETURN_MIN_CHANCE to 0
        back = dated - set(get_all_taken_players(self.league)) if dated and self.league.daily_lineups else set()
        return get_available_players(self.league, self.stats) | back

    def free_agents(self, suffix, pool=MOVE_POOL):
        """The best `pool` free agents (by Z-VALUE) with a game left that a claim made now could still catch."""
        playing = [p for p in self.available() if self.add_days(p)]
        return sorted(playing, key=lambda p: self.stats[p].get(f'Z-VALUE{suffix}', 0), reverse=True)[:pool]


def _value(totals, theirs, league):
    """(expected categories won, ranking value). The ranking value adds MARGIN_WEIGHT x the summed
    leads in SDs, so once a category is as good as won or lost (a points league against a much
    weaker team) a bigger margin still ranks higher instead of every move tying at 0. At 0.01 a
    10-SD swing is worth a tenth of a category: a tie-break, never a reason to give up a win."""
    chances = category_win_chances(totals, theirs, league)
    margins = category_margins(totals, theirs, league)
    expected = sum(chances.values())
    lead = sum(z for z in margins.values() if abs(z) != float('inf'))
    return expected, expected + MARGIN_WEIGHT * lead, chances


def _claim_windows(base, add, drop, day):
    """`base` plus one claim made on `day`: the add plays from it, the drop until the day before."""
    windows = dict(base or {})
    windows[add] = (day, None)
    if drop:
        first, last = windows.get(drop, (None, None))
        before = day - timedelta(days=1)
        windows[drop] = (first, before if last is None else min(last, before))
    return windows


def drop_options(league, roster, keep=()):
    """Who can make room for an add. An open spot (None) is the whole answer: nobody is dropped while there is one (owner,
    2026-12-26), even a player whose drop costs nothing this week because he is out."""
    return [None] if len(roster) < league.roster_size else [p for p in roster if p not in keep]


def rank_moves(week, roster, theirs, suffix, candidates, keep=(), owned=None, windows=None, ghosts=()):
    """Every candidate with the drop and the day that suit him best, best first. `keep`: players that
    can't be dropped (undroppable, or added by an earlier claim). `owned`: whose played games count
    (Week.team). `windows`/`ghosts`: earlier claims of the same plan (best_moves): a player dropped
    earlier still plays the days before his drop.

    A daily-lineup claim can be made on any day, and the day matters: DeRozan plays Monday and Tuesday,
    so a pickup whose games start Wednesday should replace him on Wednesday, not now. For each candidate
    every drop is tried for an immediate claim, then the other start days with the drops that did best
    (and the weakest players), the full search being too slow."""
    league = week.league
    owned = roster if owned is None else owned
    daily = league.daily_lineups
    base_expected, base_key, base = _value(week.team(list(roster) + list(ghosts), suffix, owned, windows).totals, theirs, league)
    drops = drop_options(league, roster, keep)
    weakest = sorted((p for p in drops if p), key=lambda p: week.stats[p].get(f'Z-SCORE{suffix}', 0) if p in week.stats else -1e9)[:3]
    moves = []

    def play(add, drop, day):
        if drop and not week.can_drop_on(drop, day):
            return None
        if daily:
            side = week.team(list(roster) + list(ghosts) + [add], suffix, owned, _claim_windows(windows, add, drop, day))
        else:    # a weekly lineup is set once: the swap is for the whole week
            side = week.team([p for p in roster if p != drop] + [add], suffix, owned)
        expected, key, chances = _value(side.totals, theirs, league)
        return Move(key - base_key, expected - base_expected, add, drop, side, chances, day)

    def net(m):   # his key less what waiting for that day costs (CLAIM_WAIT); the move itself reports the plain key
        return m.key - CLAIM_WAIT * (m.day - week.first_claim_day(m.add)).days

    for add in candidates:
        options = week.add_days(add)
        if not options:
            continue
        if not daily:
            options = options[:1]
        # Every drop is scored for a claim at his first playable game (options[0] is "now", which only differs
        # when the drop is worth losing before then); the other days try the best of those drops and the weakest players.
        first = week.add_games(add)[0] if daily else options[0]
        tried = [m for m in (play(add, drop, first) for drop in drops) if m]
        best = max(tried, key=lambda m: m.key, default=None)
        if len(options) > 1:
            ranked_drops = [m.drop for m in sorted(tried, key=lambda m: m.key, reverse=True)]
            blocked = [d for d in drops if d and not week.can_drop_on(d, first)]    # locked at `first`: only a later claim can drop them
            for i, day in enumerate(options):
                if day == first:
                    continue
                if day > first:
                    # a later day only beats the day before it when the drop plays in between
                    plays_between = lambda d: d is not None and any(
                        options[i - 1] <= g < day for g in week.remaining.get(week.stats.get(d, {}).get('TEAM'), {}))
                    shortlist = [d for d in ranked_drops + blocked if plays_between(d)]    # every drop who plays in between
                else:
                    shortlist = ranked_drops[:3] + weakest + blocked
                for drop in dict.fromkeys(shortlist):
                    m = play(add, drop, day)
                    if m and (best is None or net(m) > net(best)):
                        best = m
        if best and daily:
            # The same drop on every earlier day: waiting has to pay for itself.
            sooner = [play(add, best.drop, day) for day in options if day < best.day]
            best = max([m for m in sooner if m] + [best], key=net)
        if best:
            moves.append(best)
    moves.sort(key=net, reverse=True)
    return moves, base


def best_moves(week, roster, theirs, suffix, keep, claims, owned=None):
    """Up to `claims` pickups, greedily: the best single move, then the best move on top of it,
    until the week's claims run out or nothing helps. Exhaustive search over claim combinations is
    out of reach (5 claims from 150 free agents); later claims retry the best NEXT_CLAIM_POOL
    candidates of the claim before. Returns (moves, everyone who plays: the final roster plus players
    dropped on the way, the claims' windows)."""
    owned = list(roster if owned is None else owned)
    moves, roster, keep = [], list(roster), set(keep)
    ghosts, windows = [], {}
    candidates = week.free_agents(suffix)
    for _ in range(claims):
        ranked, _ = rank_moves(week, roster, theirs, suffix, candidates, keep, owned, windows, ghosts)
        if not ranked or ranked[0].key <= 1e-4:
            break
        move = ranked[0]
        moves.append(move)
        if week.league.daily_lineups:
            windows = _claim_windows(windows, move.add, move.drop, move.day)
            ghosts += [move.drop] if move.drop else []
        roster = [p for p in roster if p != move.drop] + [move.add]
        keep.add(move.add)
        candidates = [m.add for m in ranked[1:NEXT_CLAIM_POOL + 1]]
    return moves, roster + ghosts, windows


def _side_json(week, side, theirs, suffix, theirs_now=None):
    """A roster's week for the frontend: per category my total, theirs and my chance (whole-week
    totals: the played part plus the projection); with a game played, what each side has so far
    (now_mine / now_theirs) and the categories I lead; per player the games his team plays and the
    ones he'd count for."""
    league, stats = week.league, week.stats
    chances = category_win_chances(side.totals, theirs, league) if theirs else {}
    mine_now = week.so_far(side.carried)
    return {
        'expected': round(sum(chances.values()), 2) if theirs else None,
        'games_played': int(side.carried.get('GP', 0)) if side.carried else 0,
        'games_total': (int(side.carried.get('GP', 0)) if side.carried else 0) + side.scheduled,
        'leading': _leading(mine_now, theirs_now, league) if mine_now and theirs_now else None,
        'categories': {c: {'mine': side.totals[c][0], 'theirs': theirs[c][0] if theirs else None,
                           'chance': round(chances[c], 3) if theirs else None,
                           'now_mine': mine_now[c] if mine_now else None,
                           'now_theirs': theirs_now[c] if theirs_now else None} for c in league.categories},
        'players': sorted(({'name': p, 'positions': list(stats[p]['Positions']), 'plays': round(side.games.get(p, 0), 1),
                            'games': len(week.schedule.get(stats[p]['TEAM'], {})), 'injured': p in week.injured,
                            'days': sorted(d.isoformat() for d in week.schedule.get(stats[p]['TEAM'], {})),
                            # the games a claim could still catch: unplayed, not under way, not before he clears waivers
                            'open_days': sorted(d.isoformat() for d in week.remaining.get(stats[p]['TEAM'], {})
                                                if (p not in week.waivers or d >= week.first_claim_day(p))
                                                and not (week.actual and (stats[p]['TEAM'], d) in week.actual.tipped)),
                            'score': round(stats[p].get(f'Z-SCORE{suffix}', 0), 1)}
                           for p in side.games), key=lambda r: (-r['plays'], -r['score'])),
    }


def _leading(mine, theirs, league):
    """Categories I am ahead in right now (an exact tie counts as half)."""
    lead = 0.0
    for c in league.categories:
        a, b = mine[c], theirs[c]
        if c in league.inverse_categories:
            a, b = b, a
        lead += 1.0 if a > b else 0.5 if a == b else 0.0
    return lead


def _progress(week, opponent_team=None):
    actual = week.actual
    return {'started': bool(actual), 'today': actual.today.isoformat() if actual else None,
            'live': actual.live if actual else 0, 'final': actual.final if actual else 0,
            'partial': actual.partial if actual else False,
            # true: the played part is Fantrax's own lineups (fantrax_canon); false: a Fantrax league falling back to the best-fit guess; null: not Fantrax
            'canon': _canon_state(week, opponent_team)}


def _canon_state(week, opponent_team):
    """progress.canon: None = no canon provider for the platform or no game yet; True = both teams' played part is the
    platform's own; False = unreachable or a team without a platform id (that side is the best-fit guess)."""
    if not week.actual:
        return None
    return canon_mod.state(week.league, week.canon, week.my_canon, opponent_team)


def _canon_report(week, mine_now, theirs_now, opponent_team):
    """Fantrax's own period totals next to ours, per category: the check that the played part is canon. diff = ours
    minus Fantrax's (0 = agrees; ratios to 3 places). None without canon, or before the opponent is known."""
    if not (week.canon and mine_now and theirs_now and opponent_team is not None and opponent_team.platform_team_id):
        return None
    mine, theirs = week.canon.totals.get(week.my_canon), week.canon.totals.get(opponent_team.platform_team_id)
    if not (mine and theirs):
        return None
    cats = [c for c in week.league.categories if c in mine and c in theirs]
    return {'source': week.canon.source,
            'mine': {c: mine[c] for c in cats}, 'theirs': {c: theirs[c] for c in cats},
            'diff_mine': {c: round(mine_now[c] - mine[c], 3) for c in cats},
            'diff_theirs': {c: round(theirs_now[c] - theirs[c], 3) for c in cats},
            'gaps': week.actual.canon_gaps}


def _resolve_week(league, week_start, week_end, opponent):
    if not (week_start and week_end):
        week_start, week_end, opponent = get_current_fantasy_week_dates(league)
    return week_start, week_end, opponent


def get_matchup(league, timeframe='projected', week_start=None, week_end=None, opponent_abv=None,
                adds=(), drops=(), moves=False, day=None):
    """The Lineup Optimizer: my roster's week against the opponent (league average until the
    opponent's roster is in; no comparison when there's neither). `adds`/`drops`: a what-if roster.
    `day`: the claim date of the what-if (default: now; a pickup plays from it, a drop until the day
    before). `moves`: the best pickups for the week's claims (best_moves)."""
    week_start, week_end, opponent_abv = _resolve_week(league, week_start, week_end, opponent_abv)
    suffix = timeframe_suffix(timeframe)
    week = Week(league, week_start, week_end)
    roster, il = _active_roster(league)
    if not any(p in week.stats for p in roster):
        return {'error': f"No players on your team ({league.my_team or 'set Your team in the league settings'}) "
                         "in this league yet"}
    label, theirs = week.opponent(opponent_abv, suffix)
    undroppable = get_undroppable_players(league)
    claims = claims_left(league, week_start)
    owned = roster + il          # whose played games count: an injured-list player keeps what he played for you
    mine = week.team(roster, suffix, owned)
    theirs_now = week.opponent_now
    result = {
        'progress': _progress(week, get_team_by_abv(league, opponent_abv) if opponent_abv else None),
        'week_start': week_start.isoformat(), 'week_end': week_end.isoformat(),
        'days': (week_end - week_start).days + 1, 'timeframe': timeframe,
        'opponent': label, 'scheduled_opponent': opponent_abv,
        'current': _side_json(week, mine, theirs, suffix, theirs_now),
        'roster': roster, 'il': il, 'undroppable': undroppable, 'claims_per_week': league.claims_per_week,
        'il_slots': league.il_slots, 'injury': _injury_statuses(roster + il),
        'claims_left': claims,
        'free_agents': sorted(get_available_players(league, week.stats),
                              key=lambda p: week.stats[p].get(f'Z-VALUE{suffix}', 0), reverse=True)[:400],
    }
    addable = owned + result['free_agents'] + sorted(week.available() - set(result['free_agents']))   # + the Out ones coming back: the plan may add them
    if league.platform == 'yahoo':   # the page's add / drop links name players by Yahoo's id
        from fantasy_database import Player
        result['yahoo_ids'] = dict(Player.select(Player.name, Player.yahoo_id)
                                   .where(Player.name.in_(addable) & Player.yahoo_id.is_null(False)).tuples())
    opponent_team = get_team_by_abv(league, opponent_abv) if opponent_abv else None
    result['canon'] = _canon_report(week, week.so_far(mine.carried), theirs_now, opponent_team)
    import matchup_view
    points = 'FPTS' if league.is_points else None
    result['view'] = matchup_view.week_view(week, suffix, lambda d: roster, opponent_team if theirs else None, totals=points and {
        'mine': mine.totals[points][0], 'theirs': theirs and theirs[points][0]})
    result['team_days'] = matchup_view.team_days(week)
    result['people'] = matchup_view.people(week, suffix, addable)
    if label and label != 'league average' and opponent_team is not None:
        # players only: theirs=None skips the category chances this would throw away
        their_side = _side_json(week, week.team(_roster(opponent_team), suffix, canon=opponent_team.platform_team_id or False), None, suffix)
        result['opponent_players'] = their_side['players']
        result['opponent_games_played'] = their_side['games_played']
        result['opponent_games_total'] = their_side['games_total']
        result['opponent_claims_left'] = claims_left(league, week_start, opponent_abv)
    if adds or drops:
        added = [p for p in adds if p in week.stats and p not in roster]
        what_if = [p for p in roster if p not in drops] + added
        start = max(day, week.start_day) if day else week.start_day
        # a waiver add lands on his waiver date (first_claim_day), and Yahoo makes the claim's drop then too: the claim
        # starts on the latest add's date, so a drop keeps playing until it
        start = max([start] + [week.first_claim_day(p) for p in added])
        locked_drop = next((p for p in drops if p in week.stats and not week.can_drop_on(p, start)), None) if league.daily_lineups else None
        if day and not (week.week_start <= day <= week.week_end):
            result['what_if'] = {'error': f'{day.isoformat()} is outside this week'}
        elif locked_drop:
            result['what_if'] = {'error': f"{locked_drop}'s game is under way, so he can't be dropped before tomorrow"}
        elif len(what_if) > league.roster_size:
            result['what_if'] = {'error': f"That roster has {len(what_if)} players and the league allows "
                                          f"{league.roster_size}: drop {len(what_if) - league.roster_size} more"}
        else:
            windows = {}
            if league.daily_lineups:
                for p in added:
                    windows[p] = (start, None)   # never before he clears waivers (start is past every add's claim day)
                for p in drops:
                    windows[p] = (None, start - timedelta(days=1))
            players = what_if + ([p for p in drops if p in roster] if windows else [])
            result['what_if'] = {**_side_json(week, week.team(players, suffix, owned, windows), theirs, suffix, theirs_now),
                                 'adds': list(adds), 'drops': list(drops), 'day': start.isoformat(),
                                 'view': None if league.is_points else matchup_view.week_view(
                                     week, suffix, lambda d: what_if if d >= start or not league.daily_lineups else roster, opponent_team if theirs else None),
                                 'day_options': {p: [d.isoformat() for d in week.add_days(p)] if league.daily_lineups else [] for p in added}}
    if moves:
        import keepers
        steps, final, windows = best_moves(week, roster, theirs or mine.totals, suffix,
                                           keepers.undroppable(league, week.stats), claims, owned)
        result['moves'] = {**_side_json(week, week.team(final, suffix, owned, windows), theirs, suffix, theirs_now),
                           'steps': [{'add': m.add, 'drop': m.drop, 'day': m.day.isoformat(), 'gain': round(m.gain, 3),
                                      'add_score': round(week.stats[m.add].get(f'Z-SCORE{suffix}', 0), 1),
                                      'drop_score': round(week.stats[m.drop].get(f'Z-SCORE{suffix}', 0), 1) if m.drop else None}
                                     for m in steps]}
    return result


def get_pickup_candidates(league, week_start=None, week_end=None, opponent_abv=None, timeframe='projected',
                          limit=40):
    """The Lineup Optimizer's candidate list (`/api/pickups`): free agents ranked by how many more categories they'd win me this week, each
    with the drop that suits him best (or an open spot). Only his team's games count, and in
    daily-lineup leagues only the days he'd make my lineup. Judged against Week.opponent, else a
    copy of my team (an even match)."""
    week_start, week_end, opponent_abv = _resolve_week(league, week_start, week_end, opponent_abv)
    suffix = timeframe_suffix(timeframe)
    week = Week(league, week_start, week_end)
    stats = week.stats
    roster, il = _active_roster(league)
    if not any(p in stats for p in roster):
        return {'error': f"No players on your team ({league.my_team or 'set Your team in the league settings'}) "
                         "in this league yet"}
    owned = roster + il
    mine = week.team(roster, suffix, owned).totals
    label, theirs = week.opponent(opponent_abv, suffix)
    theirs = theirs or mine
    import keepers
    undroppable = keepers.undroppable(league, stats)   # flags + the calculated keep rule (keepers.py)
    if len(roster) >= league.roster_size and all(p in undroppable for p in roster):
        return {'error': 'Roster full and every player is kept (flag or keep rule)'}
    candidates = week.free_agents(suffix)
    ranked, base = rank_moves(week, roster, theirs, suffix, candidates, undroppable, owned)
    floor = small_sample_floor(stats)
    rows = []
    for m in ranked[:limit]:
        p = stats[m.add]
        # his games from the claim day; a week not yet started shows his whole schedule (the claim day is only a suggestion),
        # but never a game before he clears waivers
        days = [d for d in week.add_games(m.add) if not week.actual or d >= m.day]
        rows.append({
            'name': m.add, 'team': p['TEAM'], 'positions': list(p['Positions']),
            'gp': p.get('GP') or 0, 'small_sample': (p.get('GP') or 0) < floor,
            # on waivers: Yahoo's own date (a claim lands that day); none for a week that starts after he clears (a plain free agent then)
            'waiver_from': week.waivers[m.add].isoformat() if week.waivers.get(m.add, date.min) >= week.start_day else None,
            'games': len(days), 'days': [d.isoformat() for d in days], 'day': m.day.isoformat(),
            'day_options': [d.isoformat() for d in week.add_days(m.add)] if league.daily_lineups else [],   # a weekly lineup is set once
            'plays': round(m.side.games.get(m.add, 0), 1), 'expected_wins': round(m.side.wins.get(m.add, 0.0), 2),
            'score': round(p.get(f'Z-SCORE{suffix}', 0), 1), 'gain': round(m.gain, 3), 'drop': m.drop,
            'drop_score': round(stats[m.drop].get(f'Z-SCORE{suffix}', 0), 1) if m.drop else None,
            'category_changes': {c: m.side.totals[c][0] - mine[c][0] for c in league.categories},
            'chance_changes': {c: round(m.chances[c] - base[c], 3) for c in league.categories},
        })
    claims = None
    if not league.is_points:
        import matchup_view
        claims = matchup_view.claim_options(week, roster, theirs, suffix, ranked, set(roster) - set(undroppable), owned)
    return {
        'claims': claims,
        'week_start': week_start.isoformat(), 'week_end': week_end.isoformat(), 'timeframe': timeframe,
        'today': week.actual.today.isoformat() if week.actual else None,
        'opponent': label, 'expected_categories': round(sum(base.values()), 2),
        'my_week': {c: {'total': mine[c][0], 'opponent': theirs[c][0], 'chance': round(base[c], 3)}
                    for c in league.categories},
        'candidates': rows, 'tried': len(candidates), 'claims_per_week': league.claims_per_week,
        'claims_left': claims_left(league, week_start), 'il': il,
    }


STAGE_TIEBREAK = 0.01   # of P(cut) per expected category over the stage: categories only break near-ties
STAGE_DRAWS = 20000     # simulated stages behind a P(cut); every path is scored on the same draws


class StageCut:
    """P(my team is cut) at the end of a guillotine stage: the `cut` worst records go, a record being weeks won (a
    tied week half), category points breaking a tie, then a coin. `records`: {team: (weeks won, category points)} so
    far this stage, every team alive. `weeks`: per remaining week (pairs, chances): `pairs` the matchups known (mine),
    the other teams paired at random each draw; `chances[(a, b)]` = [P(a wins the category)] for every two rivals who
    can meet. Each category is its own draw (category_win_chances, as week_win_chance). The rivals' weeks are drawn
    once; a path only redraws mine (`__call__`), on the same uniforms, so two paths differ by their chances alone."""

    def __init__(self, records, weeks, me, cut, n_categories, draws=STAGE_DRAWS, seed=0):
        import numpy as np
        rng = np.random.default_rng(seed)
        teams = sorted(records)
        ix = {t: i for i, t in enumerate(teams)}
        self.me, self.cut, self.n = ix[me], cut, n_categories
        rows = np.arange(draws)
        self.wins = np.tile(np.array([float(records[t][0]) for t in teams]), (draws, 1))
        self.points = np.tile(np.array([float(records[t][1]) for t in teams]), (draws, 1))
        self.weeks = []    # (my opponent per draw, -1 = none; my uniforms)
        for pairs, chances in weeks:
            matches = [(np.full(draws, ix[a]), np.full(draws, ix[b])) for a, b in pairs]
            rest = np.array([ix[t] for t in teams if not any(t in p for p in pairs)])
            if len(rest) > 1:
                order = rest[np.argsort(rng.random((draws, len(rest))), axis=1)]
                matches += [(order[:, k], order[:, k + 1]) for k in range(0, len(rest) - 1, 2)]
            p = np.full((len(teams), len(teams), self.n), 0.5)
            for (a, b), c in chances.items():
                p[ix[a], ix[b]], p[ix[b], ix[a]] = c, 1 - np.asarray(c)
            partner = np.full(draws, -1)
            for a, b in matches:
                partner = np.where(a == self.me, b, np.where(b == self.me, a, partner))
                theirs = (a != self.me) & (b != self.me)
                cats = (rng.random((draws, self.n)) < p[a, b]).sum(1)
                won = (cats > self.n / 2) + 0.5 * (cats == self.n / 2)
                r, a, b = rows[theirs], a[theirs], b[theirs]
                self.wins[r, a] += won[theirs]
                self.wins[r, b] += 1 - won[theirs]
                self.points[r, a] += cats[theirs]
                self.points[r, b] += self.n - cats[theirs]
            self.weeks.append((partner, rng.random((draws, self.n))))
        self.coin = rng.random(self.wins.shape) * 1e-3

    def __call__(self, mine):
        """P(cut) for my category chances in each remaining week ([P(I win the category)], the weeks in order)."""
        import numpy as np
        wins, points = self.wins.copy(), self.points.copy()
        for (partner, uniform), chances in zip(self.weeks, mine):
            cats = (uniform < np.asarray(chances)).sum(1)
            won = (cats > self.n / 2) + 0.5 * (cats == self.n / 2)
            on = partner >= 0
            wins[on, self.me] += won[on]
            points[on, self.me] += cats[on]
            wins[np.flatnonzero(on), partner[on]] += 1 - won[on]
            points[np.flatnonzero(on), partner[on]] += self.n - cats[on]
        points = points + self.coin
        below = (wins < wins[:, [self.me]]) | ((wins == wins[:, [self.me]]) & (points < points[:, [self.me]]))
        return float((below.sum(1) < self.cut).mean())


def faab_wins(league, info):
    """{'used', 'limit'} of my FAAB wins in the stage under way (`waivers.faab_per_stage`), None when the league has no limit."""
    limit = league.waivers['faab_per_stage']
    team = get_team_by_abv(league, league.my_team)
    if not limit or team is None:
        return None
    from fantasy_database import WaiverBid
    used = WaiverBid.select().where((WaiverBid.league == league.id) & (WaiverBid.team == team.id)
                                    & (WaiverBid.day >= info['start']) & (WaiverBid.day <= info['end'])).count()
    return {'used': used, 'limit': limit}


def plan_stage(league, timeframe='projected', beam=4, alternatives=5):
    """The claims for the rest of the current guillotine stage, week by week. Each week has
    `claims_left` claims (the current week: what the platform says is left; later weeks: `claims_per_week`), the
    roster carries over, and every week is judged against that
    week's scheduled opponent (the league average where its roster isn't in). A path is ranked by what the stage is
    decided on, P(we are cut) (StageCut: the stage's records so far, `matchup_results`; every alive team's week; the
    roster held after the path's last claim), less STAGE_TIEBREAK per expected category over the stage. A beam search
    keeps the `beam` best rosters by that, so a pickup that only pays off a
    week later (a 4-game week next, a better matchup) still shows. The stage's weeks only: the
    pool of eliminated teams' players and next stage's opponents aren't known yet.
    Per week: the claim(s), the week's expected categories before and after, and `alternatives`
    next-best claims on that path (the blind auction can be lost)."""
    import matchup_view
    info = league.stage_info()
    if not info or info.get('stage') is None:
        return {'error': 'This league has no stage in play (not a guillotine league, or the season is over)'}
    suffix = timeframe_suffix(timeframe)
    today = date.today().isoformat()
    weeks = [w for w in league.weeks()[info['first_week'] - 1:info['last_week']] if w['end'] >= today]
    if not weeks:
        return {'error': 'No weeks left in this stage'}
    roster = get_all_my_team_players(league)
    import keepers
    undroppable = keepers.undroppable(league)   # flags + the calculated keep rule (keepers.py)
    owned0 = list(roster)    # the current week's played games belong to today's roster, not to a path's claims
    built, ranks, held = {}, {}, {}    # the alternatives pass below repeats the beam pass's weeks and its first rank_moves

    def week_of(w):
        key = (w['start'], w['end'])
        if key not in built:
            built[key] = Week(league, date.fromisoformat(w['start']), date.fromisoformat(w['end']))
        return built[key]

    def ranked_moves(week, r, theirs, candidates, keep, windows=None, ghosts=()):
        key = (id(week), tuple(r), repr(sorted(theirs.items())), tuple(candidates), frozenset(keep),
               repr(sorted((windows or {}).items())), tuple(ghosts))
        if key not in ranks:
            ranks[key] = rank_moves(week, r, theirs, suffix, candidates, keep, owned0, windows, ghosts)
        return ranks[key]

    for w in weeks:
        if not any(p in week_of(w).stats for p in roster):
            return {'error': f"No players on your team ({league.my_team}) in this league yet"}
    against = [week_of(w).opponent(w['opponent'] or None, suffix) for w in weeks]
    # every alive team's record this stage and its weeks (Week.team, as Week.opponent builds the opponent); my opponents
    alive = {t.id: t for t in FantasyTeam.select().where((FantasyTeam.league == league.id) & FantasyTeam.eliminated_stage.is_null())}
    records = {t.abv: [0.0, 0.0] for t in alive.values()}
    if league.my_team not in records:
        return {'error': f"Your team ({league.my_team}) is not alive in this league"}
    for r in MatchupResult.select().where((MatchupResult.league == league.id) & (MatchupResult.week >= info['first_week'])
                                          & (MatchupResult.week <= info['last_week'])):
        if r.team_id in alive:
            records[alive[r.team_id].abv][0] += r.w + r.t / 2
            records[alive[r.team_id].abv][1] += r.score or 0
    order = lambda chances: [chances[c] for c in league.categories]
    stage_weeks = []
    for w in weeks:
        week = week_of(w)
        sides = {t.abv: week.team(_roster(t), suffix, canon=t.platform_team_id or False).totals
                 for t in alive.values() if t.abv != league.my_team and any(p in week.stats for p in _roster(t))}
        stage_weeks.append(([(league.my_team, w['opponent'])] if w['opponent'] in sides else [],
                            {(a, b): order(category_win_chances(sides[a], sides[b], league)) for a, b in combinations(sorted(sides), 2)}))
    # each_category standings count categories, not weeks: no P(cut) there, the stage ranks by expected categories
    cut = (StageCut(records, stage_weeks, league.my_team, info['eliminated'] or info['teams'] - 1, len(league.categories))
           if league.is_points or league.one_win_a_week else None)

    def held_chances(i, r):
        """My chances in week i with roster `r` (no claim that week)."""
        key = (i, tuple(sorted(r)))
        if key not in held:
            mine = week_of(weeks[i]).team(r, suffix, owned0).totals
            held[key] = category_win_chances(mine, against[i][1] or mine, league)
        return held[key]

    def score(done, chances, r):
        """(rank key, P(cut)) of a path: `done` its chances in the weeks before, `chances` the next week's, `r` held after."""
        path = done + [chances] + [held_chances(i, r) for i in range(len(done) + 1, len(weeks))]
        expected = sum(sum(c.values()) for c in path)
        if cut is None:
            return -expected, None
        p = cut([order(c) for c in path])
        return p - STAGE_TIEBREAK * expected, p

    n_claims = {w['start']: claims_left(league, w['start']) for w in weeks}

    def search(barred=frozenset()):
        """The best path of claims over the stage's weeks, adding nobody in `barred`."""
        states = [((0.0, 0.0), roster, undroppable, [], [])]    # ((rank key, P(cut)), roster, keep, plan so far, chances per week)
        for w, (label, theirs) in zip(weeks, against):
            week = week_of(w)
            pool = [p for p in week.free_agents(suffix) if p not in barred]
            grown = []
            for _s, state_roster, keep, plan, done in states:
                theirs_now = theirs or week.team(state_roster, suffix, owned0).totals
                _, _, chances0 = _value(week.team(state_roster, suffix, owned0).totals, theirs_now, league)
                options = [(state_roster, keep, [], chances0)]       # no claim
                frontier = [(state_roster, keep, [], None, {}, [])]    # + the claims' windows and dropped players
                for _ in range(n_claims[w['start']]):
                    nxt = []
                    for r, k, made, _e, win, ghosts in frontier:
                        ranked, _ = ranked_moves(week, r, theirs_now, [c for c in pool if c not in r], k, win, ghosts)
                        for m in ranked:
                            r2 = [p for p in r if p != m.drop] + [m.add]
                            daily = league.daily_lineups
                            nxt.append((r2, k | {m.add}, made + [m], score(done, m.chances, r2)[0],
                                        _claim_windows(win, m.add, m.drop, m.day) if daily else win,
                                        ghosts + ([m.drop] if daily and m.drop else [])))
                    nxt.sort(key=lambda t: t[3])
                    for r2, k2, made, _e, _w, _g in nxt[:beam]:
                        options.append((r2, k2, made, made[-1].chances))
                    frontier = nxt[:beam]
                for r2, k2, made, chances in options:
                    grown.append((score(done, chances, r2), r2, k2, plan + [{
                        'week': w['week'], 'start': w['start'], 'end': w['end'], 'opponent': label,
                        'person': next((x.owner_name for x in alive.values() if x.abv == w['opponent']), None),
                        'before': round(sum(chances0.values()), 2), 'after': round(sum(chances.values()), 2),
                        'win_before': round(week_win_chance(chances0.values()), 3), 'win_after': round(week_win_chance(chances.values()), 3),
                        'claims': [{'add': m.add, 'drop': m.drop, 'day': m.day.isoformat(), 'gain': round(m.gain, 3),
                                    'games': sum(1 for d in week.add_games(m.add) if d >= m.day)} for m in made],
                        'alternatives': []}], done + [chances]))
            # one state per distinct roster, the best rank
            best = {}
            for t in grown:
                key = tuple(sorted(t[1]))
                if key not in best or t[0][0] < best[key][0][0]:
                    best[key] = t
            states = sorted(best.values(), key=lambda t: t[0][0])[:beam]
        return states[0]

    (_, cut_chance), final, _, plan, done = search()
    # the next-best claims for each week of the chosen path, by the P(cut) of the path with that claim instead
    path = list(get_all_my_team_players(league))
    cards = {}   # the Matchup page's claim card for the claim still to make and next week's: the plan's pick, then its backup
    soon = (date.today() + timedelta(days=7)).isoformat()
    for i, (step, w) in enumerate(zip(plan, weeks)):
        if not n_claims[w['start']]:
            continue    # no claim left this week: nothing to bid on
        week = week_of(w)
        theirs = against[i][1] or week.team(path, suffix, owned0).totals
        ranked, _ = ranked_moves(week, path, theirs, [c for c in week.free_agents(suffix) if c not in path], undroppable)
        chosen = {c['add'] for c in step['claims']}
        others = sorted((m for m in ranked if m.add not in chosen),
                        key=lambda m: score(done[:i], m.chances, [p for p in path if p != m.drop] + [m.add])[0])
        step['alternatives'] = [{'add': m.add, 'drop': m.drop, 'day': m.day.isoformat(), 'gain': round(m.gain, 3)}
                                for m in others[:alternatives]]
        if w['start'] <= soon:
            picked = []
            if step['claims']:
                first = step['claims'][0]['add']
                backup = [c['add'] for c in search({first})[3][i]['claims'][:1]]   # a rival takes him: the plan without him
                by_name = {m.add: m for m in ranked}
                if first in by_name:   # the drop the plan makes for him
                    by_name[first] = by_name[first]._replace(drop=step['claims'][0]['drop'])
                # all the others: claim_options cuts the list, and reaches past waiver players for the midnight race
                picked = [by_name[n] for n in dict.fromkeys([first, *backup, *(m.add for m in others)]) if n in by_name]
            cards[w['start']] = matchup_view.claim_options(week, path, theirs, suffix, picked, set(path) - set(undroppable), owned0)
        for c in step['claims']:
            path = [p for p in path if p != c['drop']] + [c['add']]
    return {'stage': info['stage'], 'timeframe': timeframe, 'claims_per_week': league.claims_per_week,
            'cut_chance': None if cut_chance is None else round(cut_chance, 3),
            'expected_total': round(sum(w['after'] for w in plan), 2), 'expected_wins': round(sum(w['win_after'] for w in plan), 2),
            'faab_wins': faab_wins(league, info), 'weeks': plan, 'final_roster': final, 'cards': cards}


def main(league=None, timeframe=None, moves=False, plan=False):
    """Print this week's matchup for a league (default: the active one).

    :param str league: league id
    :param str timeframe: pre, proj, projected (recent form), season, 5 or 10; default: the league's
    :param bool moves: also find the best pickups for the week's claims
    :param bool plan: the claims for each remaining week of the guillotine stage
    """
    from leagues import get_league, CATEGORY_CATALOG
    config = get_league(league)
    timeframe = timeframe or default_stat_type(config)
    if plan:
        result = plan_stage(config, timeframe)
        if 'error' in result:
            print(result['error'])
            return
        print(f"{config.name}: stage {result['stage']} plan ({timeframe}), "
              + (f"P(cut) {result['cut_chance']:.1%}, " if result['cut_chance'] is not None else '') +
              f"{result['expected_wins']} weeks won, {result['expected_total']} categories over {len(result['weeks'])} weeks"
              + (" | FAAB wins this stage {used} of {limit}".format(**result['faab_wins']) if result['faab_wins'] else ''))
        for w in result['weeks']:
            print(f"week {w['week']} {w['start']} vs {w['opponent'] or 'TBD'}: {w['before']} -> {w['after']} categories, win {w['win_before']:.0%} -> {w['win_after']:.0%}")
            for c in w['claims']:
                print(f"  + {c['add']} ({c['games']} g, from {c['day']})  - {c['drop'] or 'open spot'}  (+{c['gain']:.2f})")
            for c in w['alternatives']:
                print(f"    alt {c['add']} (from {c['day']})  - {c['drop'] or 'open spot'}  (+{c['gain']:.2f})")
        return
    data = get_matchup(config, timeframe, moves=moves)
    if 'error' in data:
        print(data['error'])
        return
    current = data['current']
    against = data['opponent'] or 'opponent TBD'
    print(f"{config.name}: {data['week_start']} to {data['week_end']} vs {against} ({timeframe})")
    if current['expected'] is not None:
        print(f"expected categories won: {current['expected']} of {len(config.categories)}")
    for category, row in current['categories'].items():
        theirs = '' if row['theirs'] is None else f"{row['theirs']:9.2f}  {row['chance']:4.0%}"
        print(f"  {CATEGORY_CATALOG[category]['label']:>5}  {row['mine']:9.2f}  {theirs}")
    for step in data.get('moves', {}).get('steps', []):
        print(f"  + {step['add']} (from {step['day']})  - {step['drop'] or 'open spot'}  (+{step['gain']:.2f})")


if __name__ == '__main__':
    import defopt
    defopt.run(main)
