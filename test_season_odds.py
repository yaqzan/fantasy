from types import SimpleNamespace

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
