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
