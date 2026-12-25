"""Rule (owner 2026-12-24): waiting to claim a player is not free, a rival may take him. The week plan used to put a pickup on
the last day that scored the same (Derrick Jones Jr. "tomorrow" on a night with no games)."""
import claim_planner as cp


def plan_moves(drop_plays_first):
    days = 4
    on = lambda *ts: [20.0 if t in ts else 0.0 for t in range(days)]  # noqa: E731
    player = lambda v, **k: cp.PlayerData(team='X', fpts=20.0, elig=['UTIL'], v=v, game=[x > 0 for x in v], **k)  # noqa: E731
    players = {'Scrub': player(on(0) if drop_plays_first else on(), owned=True), 'Pickup': player(on(2), first_add=0)}
    inst = cp.Instance(league='x', week_start='', week_end='', suffix='', days=[str(t) for t in range(days)], slots=['UTIL'],
                       open_slots=[['UTIL']] * days, n_slots=[1] * days, players=players, stored_lineup=[], stored_source='',
                       healthy_in_il=[], claims_left=1, N=1, K=0, avail=0.86, my_carried=0.0, live_const=0.0,
                       opp_mean=0.0, opp_var=1.0, notes=[])
    return {(m['type'], m['player']): m['t'] for m in cp.solve(inst).moves}


def test_a_pickup_goes_on_the_first_day_that_costs_nothing():
    assert plan_moves(False) == {('drop', 'Scrub'): 0, ('add', 'Pickup'): 0}    # nobody plays before him: now
    assert plan_moves(True) == {('drop', 'Scrub'): 1, ('add', 'Pickup'): 1}     # the drop plays today: right after it
