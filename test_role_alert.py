"""role_alert: the owner's two rules (2026-12-23): push only when an absence raised a free agent's minutes to a
decent projection, and never spam."""
from datetime import date, timedelta

import pandas as pd

import role_alert as ra

D = date(2027, 1, 1)


def _lines(rows):
    return pd.DataFrame([{'player_id': p, 'team': 'DEN', 'date': D + timedelta(days=i), 'min': m}
                         for p, mins in rows.items() for i, m in enumerate(mins) if m])


def test_flags_only_a_free_riser_whose_teammate_newly_went_missing():
    base = {1: [34, 34, 34, 34, 34, 0], 2: [14, 14, 14, 14, 14, 32], 3: [14, 14, 14, 14, 14, 14]}
    day, rate = D + timedelta(days=5), {2: 1.0, 3: 1.0}
    found = ra.openings(_lines(base), day, {2, 3}, rate, line=20.0)
    assert [f['player_id'] for f in found] == [2] and found[0]['causes'] == [1]
    assert not ra.openings(_lines(base), day, {3}, rate, line=20.0)          # rostered
    assert not ra.openings(_lines(base), day, {2, 3}, rate, line=40.0)       # does not project high enough
    assert not ra.openings(_lines({**base, 1: [34] * 6}), day, {2, 3}, rate, line=20.0)              # nobody missing
    assert not ra.openings(_lines({**base, 1: [34, 0, 0, 0, 0, 0]}), day, {2, 3}, rate, line=20.0)   # long gone: not news


def test_no_spam_one_push_a_day_and_no_repeat_within_cooldown():
    found = [{'player_id': i} for i in range(5)]
    sent, _ = ra.due(found, {}, D)
    assert len(sent) == ra.TOP
    state = ra.record({}, sent, D)
    assert ra.due([{'player_id': 9}], state, D) == ([], 'already pushed today')
    later, _ = ra.due(found, state, D + timedelta(days=1))
    assert [f['player_id'] for f in later] == [3, 4]
    assert ra.due(sent, state, D + timedelta(days=ra.COOLDOWN))[0] == sent


def test_a_rest_night_is_not_an_injury():
    """Owner: alert on a reported injury. An unlisted teammate who missed one game is rest (2026-12-23 review)."""
    assert not ra.still_out(left_team=False, listed_out=False, p_next=0.51)
    assert not ra.still_out(left_team=False, listed_out=True, p_next=0.3)     # listed, but expected back
    assert ra.still_out(left_team=False, listed_out=True, p_next=0.9)
    assert ra.still_out(left_team=True, listed_out=False, p_next=None)        # traded or waived
