"""inseason.return_floor: a late debut who opens above an injury-year preseason line gets his minutes back (owner 2026-12-25:
DiVincenzo's projection stayed at bench minutes, so the planner passed on him)."""
import numpy as np

from inseason import return_floor

PRIOR = {'MIN': 20.0, 'PTS': 10.0}


def test_a_returner_opening_above_his_cut_minutes_is_projected_near_last_season():
    up = return_floor(PRIOR, np.array([24.0]), missed=31, last_mpg=30.0)
    assert round(up['MIN'], 1) == 27.0 and round(up['PTS'] / up['MIN'], 2) == 0.5      # per-minute rates unchanged
    assert return_floor(PRIOR, np.array([14.0]), 31, 30.0) is PRIOR                   # not playing that much
    assert return_floor(PRIOR, np.array([24.0, 8.0]), 31, 30.0)['MIN'] == up['MIN']   # one quiet night changes nothing
    assert return_floor(PRIOR, np.array([24.0]), 2, 30.0) is PRIOR                    # no long absence
    assert return_floor(PRIOR, np.array([24.0]), 31, 21.0) is PRIOR                   # line not cut: nothing to give back
    assert return_floor(PRIOR, np.array([24.0]), 31, None) is PRIOR                   # no season to go by
