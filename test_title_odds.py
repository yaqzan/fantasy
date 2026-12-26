from types import SimpleNamespace

import numpy as np

import title_odds


def test_each_move_is_priced_alone_and_a_stream_is_not_priced():
    """Owner 2026-12-26: the title chance of each pickup. Priced one after another, an add's number depended on the drop
    before it; a player added and dropped the same week says nothing about the season."""
    worth = {'star': 10, 'bench': 1, 'good': 6, 'stream': 3}
    so = SimpleNamespace(ix={'me': 0}, so_far={}, wk={1: None}, mw={1: {'me': (11, 0)}},
                         team_week=lambda w, abv, players: (sum(worth[p] for p in players), 0),
                         run=lambda d, sims: {'title': np.array([(11 + d[1]['me']) / 100])})
    move = lambda kind, p: {'type': kind, 'player': p}  # noqa: E731
    plan = {'days': [{'date': 'd1', 'transactions': [move('drop', 'bench'), move('add', 'stream')]},
                     {'date': 'd2', 'transactions': [move('drop', 'stream'), move('add', 'good'), move('drop', 'star')]}],
            'view': {'moves': [{'add': 'stream', 'drop': 'bench', 'date': 'd1'}, {'add': 'good', 'drop': 'stream', 'date': 'd2'}]},
            'end_roster': {'roster': ['good'], 'il': []}}
    skip = title_odds.streamed(plan)
    assert skip == {'stream'} and title_odds.start_roster(plan) == ['bench', 'star']
    out = title_odds.price(SimpleNamespace(my_team='me'), ['bench', 'star'], title_odds.moves_of(plan), skip, so=so)
    assert [(m['add'], m['drop'], m['title']) for m in out['moves']] == [
        ('stream', 'bench', -0.01), ('good', 'stream', 0.06), (None, 'star', -0.1)]
