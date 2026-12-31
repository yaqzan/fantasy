from types import SimpleNamespace

import pytest

from season_odds import SeasonOdds


def _odds(stats, nights, il, size, **week):
    """A one-week SeasonOdds over a lineup of one slot a night: each night's best player scores."""
    def team(players, *a, **k):
        days = {d for p in players for d in nights[p]}
        return SimpleNamespace(totals={'FPTS': (sum(max(stats[p]['FPTS_projected'] for p in players if d in nights[p])
                                                    for d in days), 0)})
    wk = SimpleNamespace(stats=stats, avail={}, team=team, **{'injured': set(), 'returning': {}, **week})
    odds = SimpleNamespace(wk={1: wk}, lg=SimpleNamespace(il_slots=il, roster_size=size), so_far={}, _bench={})
    odds.bench = lambda *a: SeasonOdds.bench(odds, *a)
    odds.on_il = lambda *a: SeasonOdds.on_il(odds, *a)
    return odds


def test_a_team_holds_only_its_roster_plus_il():
    """season_odds counted every rostered player, so IL returners were free extra depth (2026-12-22)."""
    stats = {p: {'FPTS_projected': v} for p, v in [('star_out', 50), ('a', 40), ('b', 30), ('returner', 45), ('scrub', 10)]}
    nights = {p: {i} for i, p in enumerate(stats)}
    odds = _odds(stats, nights, 1, 3, injured={'star_out', 'returner'}, returning={'returner': {'d': 0.9}})
    # star_out sits in the IL spot; the returner takes an active spot, so the scrub is the one that no longer fits
    assert sorted(SeasonOdds.held(odds, 1, list(stats), 3)) == ['a', 'b', 'returner', 'star_out']


def test_who_sits_is_who_the_lineup_misses_least():
    """2026-12-26: kept by projection, a player whose games collided with a better teammate's stayed over one on quiet
    nights, so dropping him raised the season's modelled points."""
    stats = {p: {'FPTS_projected': v} for p, v in [('star', 40), ('collides', 30), ('quiet', 20)]}
    odds = _odds(stats, {'star': {1}, 'collides': {1}, 'quiet': {2}}, 0, 2)
    assert sorted(SeasonOdds.held(odds, 1, list(stats), 2)) == ['quiet', 'star']


def _season(monkeypatch, *weeks):
    """The odds of a 6-team league after one regular week, 4 in the playoffs (weeks 2 and 3), all rosters alike. weeks: each one's
    Yahoo matchups (team, team, points, points, consolation game?), final but for a last one marked 'live'."""
    import availability
    import claim_planner
    import fantasy_database
    import lineup_optimizer as lo
    import pull_yahoo
    live = weeks[-1] == 'live'
    weeks = weeks[:-1] if live else weeks

    def scoreboard(path):
        w = int(path.rsplit('=', 1)[1])
        over = not (live and w == len(weeks))
        return [{'status': 'postevent' if over else 'midevent', 'teams': [(a, pa), (b, pb)], 'consolation': bool(c),
                 'winner': (a if pa > pb else b) if over and pa != pb else None} for a, b, pa, pb, *c in weeks[w - 1]] if w <= len(weeks) else []
    teams = [SimpleNamespace(abv=t, platform_team_id=t, eliminated_stage=None, season_adds=0, adds_week=0, adds_used=0) for t in 'ABCDEF']
    monkeypatch.setattr(pull_yahoo, 'fetch', lambda path: path)
    monkeypatch.setattr(pull_yahoo, 'parse_scoreboard', scoreboard)
    monkeypatch.setattr(fantasy_database, 'FantasyTeam', SimpleNamespace(league='', select=lambda: SimpleNamespace(where=lambda *_: teams)))
    monkeypatch.setattr(lo, 'RETURN_MIN_CHANCE', lo.RETURN_MIN_CHANCE)   # __init__ lowers it
    monkeypatch.setattr(lo, '_roster', lambda t: [])

    def week(_, start, end):   # 1000 +- 100 a team; under way: what it has, and half of that to come
        now = {t: p for a, b, pa, pb, *_ in weeks[-1] for t, p in ((a, pa), (b, pb))} if live and end.day == 7 * len(weeks) else None
        fpts = lambda team: (1000, 100 ** 2) if now is None else (now.get(team, 0) + 500, 100 ** 2 / 2)  # noqa: E731
        return SimpleNamespace(use_rates=lambda *a, **k: None, team=lambda *a, canon: SimpleNamespace(totals={'FPTS': fpts(canon)}))
    monkeypatch.setattr(lo, 'Week', week)
    monkeypatch.setattr(claim_planner, 'pickup_points', lambda *_: 0.0)
    for f in ('rates', 'second_nights', 'team_days'):
        monkeypatch.setattr(availability, f, lambda *_: {})
    days = [{'week': w, 'start': f'2027-03-{7 * w - 6:02d}', 'end': f'2027-03-{7 * w:02d}', 'days': 7} for w in (1, 2, 3)]
    lg = SimpleNamespace(id='', platform_league_id='', my_team='A', roster_size=13, il_slots=0, missing=lambda _: None, weeks=lambda: days,
                         playoffs={'first_week': 2, 'teams': 4, 'byes': 0, 'reseed': True})
    out = SeasonOdds(lg, log=lambda *_: None).run(sims=4000)
    assert out['title'].sum() == pytest.approx(1)
    return dict(zip('ABCDEF', out['title'])), dict(zip('ABCDEF', out['playoff']))


REGULAR = [('A', 'F', 1060, 900), ('B', 'E', 1050, 910), ('C', 'D', 1040, 1030)]   # seeds A B C D
ROUND_1 = [('A', 'D', 900, 1000), ('B', 'C', 1000, 900), ('E', 'F', 900, 950, True)]   # A is out
FINAL = [('B', 'D', 300, 900), ('A', 'C', 990, 100)]   # A's game for 3rd place: Yahoo doesn't flag it as consolation (2025-26)


def test_the_playoffs_are_played_from_yahoos_results(monkeypatch):
    """2026-12-31: with no regular week left every strength was nan, so one team read 1.0 whatever the rosters, and playoff rounds
    already played were simulated again: knocked-out teams could still win."""
    title, playoff = _season(monkeypatch, REGULAR)
    assert all(.1 < title[t] < .5 for t in 'ABCD') and playoff == {**dict.fromkeys('ABCD', 1), 'E': 0, 'F': 0}
    title, _ = _season(monkeypatch, REGULAR, [('A', 'D', 100, 700), ('B', 'C', 400, 400), ('E', 'F', 900, 0, True)], 'live')
    assert title['A'] < .02 and title['D'] > .3 and title['E'] == title['F'] == 0   # the played part of the round under way counts
    title, playoff = _season(monkeypatch, REGULAR, ROUND_1)
    assert title['A'] == title['C'] == 0 and .2 < title['B'] < .8 and playoff['A'] == 1
    title, _ = _season(monkeypatch, REGULAR, ROUND_1, FINAL, 'live')
    assert title['D'] > .95 and title['B'] + title['D'] == 1
    assert _season(monkeypatch, REGULAR, ROUND_1, FINAL)[0] == {**dict.fromkeys('ABCDEF', 0), 'D': 1}


def test_a_tied_playoff_game_goes_to_the_higher_seed(monkeypatch):
    """Rule (2026-12-31): Yahoo's own winner, else the higher seed. Without it the lower seed would play on."""
    title, _ = _season(monkeypatch, REGULAR, [('D', 'A', 1000, 1000), ('B', 'C', 1000, 900)])
    assert title['A'] > .2 and title['D'] == 0
