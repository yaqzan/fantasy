from types import SimpleNamespace

from season_odds import SeasonOdds


def test_a_team_holds_only_its_roster_plus_il():
    """season_odds counted every rostered player, so IL returners were free extra depth (2026-12-22)."""
    stats = {p: {'FPTS_projected': v} for p, v in [('star_out', 50), ('a', 40), ('b', 30), ('returner', 45), ('scrub', 10)]}
    played = []
    week = SimpleNamespace(stats=stats, avail={}, injured={'star_out', 'returner'}, returning={'returner': {'d': 0.9}},
                           team=lambda players, *a, **k: played.extend(players) or SimpleNamespace(totals={'FPTS': (0, 0)}))
    odds = SimpleNamespace(wk={1: week}, lg=SimpleNamespace(il_slots=1, roster_size=3), so_far={}, rosters={}, canon={}, _cache={})
    odds.held = lambda *a: SeasonOdds.held(odds, *a)
    SeasonOdds.team_week(odds, 1, 'me', list(stats))
    # star_out sits in the IL spot; the returner takes an active spot, so the scrub is the one that no longer fits
    assert sorted(played) == ['a', 'b', 'returner', 'star_out']
