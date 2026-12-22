"""Rule: a Fantrax trade is stored the way it happened or not at all (the room-value fit in trade_finder_cats reads who
gave what). Fixture = a getTransactionDetailsHistory view=TRADE reply, made-up names and ids."""
import copy

import pytest

from pull_fantrax import parse_trades


def _row(tx, pid, name, frm, to, first=False, **extra):
    cells = [{'key': 'from', 'content': frm[1], 'teamId': frm[0]}, {'key': 'to', 'content': to[1], 'teamId': to[0]}]
    if first:
        cells += [{'key': 'obj', 'content': '0'}, {'key': 'date', 'content': 'Mon Nov 16, 2026, 3:00AM'}]
    cells.append({'key': 'week', 'content': '4'})
    return {'scorer': {'scorerId': pid, 'name': name}, 'resultCode': 'EXECUTED', 'executed': True, 'txSetId': tx,
            'deleted': False, 'cells': cells, **extra}


A, B = ('team_a', 'Alpha Squad'), ('team_b', 'Beta Ballers')
REPLY = {'paginatedResultSet': {'totalNumPages': 1}, 'table': {'rows': [
    _row('tx1', 'p1', 'Ann Example', A, B, first=True, numInGroup=3),
    _row('tx1', 'p2', 'Bo Sample', A, B),
    _row('tx1', 'p3', 'Cy Placeholder', B, A),
    _row('tx0', 'p9', 'Vetoed Guy', A, B, first=True, executed=False),
]}}


def test_trade_sides_and_ids():
    (t,) = parse_trades(REPLY)
    assert (t['id'], t['date'], t['period']) == ('tx1', '2026-11-16T03:00:00', 4)
    assert [(m['player_id'], m['from_id'], m['to_id']) for m in t['moves']] == [
        ('p1', 'team_a', 'team_b'), ('p2', 'team_a', 'team_b'), ('p3', 'team_b', 'team_a')]


def test_missing_player_id_raises():
    bad = copy.deepcopy(REPLY)
    del bad['table']['rows'][1]['scorer']['scorerId']
    with pytest.raises(ValueError):
        parse_trades(bad)
