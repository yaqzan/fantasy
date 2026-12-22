"""Guillotine cut rule (leagues.md "Guillotine leagues"): the `per_stage` worst W-L records over the stage are cut,
category points breaking a tie on wins. The stage plan ranks claims by this chance (lineup_optimizer.StageCut).

    py -3.11 -m pytest test_stage_cut.py
"""
from lineup_optimizer import StageCut


def test_worst_records_cut_category_points_break_ties():
    records = {'A': (1, 10), 'B': (1, 9), 'C': (2, 5)}   # stage over: no weeks left
    assert StageCut(records, [], 'A', 1, 9, draws=100)([]) == 0.0
    assert StageCut(records, [], 'B', 1, 9, draws=100)([]) == 1.0
    assert StageCut(records, [], 'C', 1, 9, draws=100)([]) == 0.0
