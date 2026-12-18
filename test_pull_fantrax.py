"""pull_fantrax's parsers on data shaped like Fantrax's answers (no network, no DB).

    py -m pytest test_pull_fantrax.py
"""
from pull_fantrax import claim_budget, parse_rules

RULES = {'blocks': [
    {'title': 'Claims/Drops', 'items': [
        {'label': 'Max # of claims per week', 'value': '1 (Free Agents: 1, Waiver Wire: 1) starting every Monday'}]},
    {'title': 'Waiver Wire - Bidding Settings', 'items': [
        {'label': 'Bid tie-breaker', 'value': 'Lowest ranked team in the standings wins the bid'},
        {'label': 'Player claim budget', 'value': '$1,000'},
        {'label': 'Minimum bid', 'value': '$1.00'}]}]}


def test_rules_claims_tiebreak_budget_min_bid():
    assert parse_rules(RULES) == {'claims_per_week': 1, 'tiebreak': 'standings', 'min_bid': 1, 'faab_budget': 1000}


def test_rules_without_bidding_set_only_claims():
    assert parse_rules({'items': [{'label': 'Max # of claims per week', 'value': '2 starting every Monday'}]}) == \
        {'claims_per_week': 2}


def test_claim_budget_left():
    data = {'miscData': {'salaryInfo': {'info': [{'key': 'claimBudget', 'value': '671.00', 'display': '$671.00'}]}}}
    assert claim_budget(data) == 671
    assert claim_budget({'miscData': {}}) is None


def test_injury_tooltip_dates():
    from datetime import date
    from pull_fantrax import parse_injury
    today = date(2026, 12, 18)
    assert parse_injury('Ankle - Out Indefinitely - Expected return Dec 26', today) == ('Ankle', 'Out Indefinitely', date(2026, 12, 26))
    assert parse_injury('Knee - Out Indefinitely - Expected return Jan 12', today)[2] == date(2027, 1, 12)   # next year
    assert parse_injury('Calf - Game-time decision - Expected return Dec 13', today)[2] == date(2026, 12, 13)  # a stale estimate stays in the past
    assert parse_injury('Foot - Out Indefinitely', today) == ('Foot', 'Out Indefinitely', None)
    assert parse_injury('Dec 17, 1:14 PM: Irving (knee) has been ruled out for...', today) is None
