"""role_alert: the owner's two rules (2026-12-23): push only when an absence raised a free agent's minutes to a
decent projection, and never spam."""
from datetime import date, timedelta

import pandas as pd

import role_alert as ra
import role_minutes as rm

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


def test_a_returning_scorer_is_flagged_before_he_plays():
    """Owner 2026-12-25: DiVincenzo came back free after 31 games and nothing said so."""
    lines = _lines({1: [30] * 8, 2: [30, 30, 0, 0, 0, 0, 0, 0]})
    today, gtd = D + timedelta(days=8), {'fantasy_status': 'GTD', 'return_date': D + timedelta(days=8),
                                         'comment': 'He is listed as questionable for tonight.'}
    call = lambda rep, full=33.0: ra.returns(lines, today, {2: 'DEN'}, {2: rep}, {2}, {2: full}, line=30.0)
    assert [(f['kind'], f['missed'], f['listed']) for f in call(gtd)] == [('due', 6, 'questionable')]
    assert not call({**gtd, 'fantasy_status': 'OUT'})                                # not due yet
    assert not call({**gtd, 'comment': 'He is listed as doubtful for tonight.'})
    assert not call(gtd, full=20.0)                                                  # not worth a roster spot
    played = ra.returns(_lines({1: [30] * 8, 2: [30, 30, 0, 0, 0, 0, 0, 24]}), D + timedelta(days=7), {2: 'DEN'}, {},
                        {2}, {2: 33.0}, line=30.0)
    assert [(f['kind'], f['min']) for f in played] == [('back', 24.0)]              # the report never said so
    # four days on he is still a race for the plan's "now" (owner 2026-12-26), though the push is done with him
    later = dict(lines=_lines({1: [30] * 12, 2: [30, 30, 0, 0, 0, 0, 0, 24]}), today=D + timedelta(days=11), teams={2: 'DEN'},
                 reports={}, free={2}, full={2: 33.0}, line=30.0)
    assert not ra.returns(**later) and [f['missed'] for f in ra.returns(**later, recent=14)] == [5]


def test_a_game_time_returner_is_not_rated_out():
    """Bug 2026-12-24: questionable after 31 games read as 94% out, and again once he had played."""
    s = rm.Season.__new__(rm.Season)
    s.m, s.injury, s.played_today = rm.load_model(), {}, set()
    s.H, s.streak, s._sched = lambda p: 30.0, {('MIN', 1): 31}, {'MIN': [D, D + timedelta(days=2)]}
    rep = {'status': 'Out', 'fantasy_status': 'GTD', 'return_date': D, 'quality': 'short', 'comment': 'questionable'}
    assert s.p_out(1, 'MIN', D, 1, {'today': D, 'reports': {1: rep}}) < 0.5
    s.played_today = {1}                                                             # off the report, his final in
    assert s.p_out(1, 'MIN', D + timedelta(days=2), 2, {'today': D, 'reports': {}}) < 0.2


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
