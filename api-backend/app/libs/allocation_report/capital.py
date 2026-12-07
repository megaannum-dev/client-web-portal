"""Interim capital split for the allocation report.

ponytail: interim rule until the trading team defines how a subscription's capital is spread over its
accounts: every account gets the model minimum and the first (book dt, pt, inb) takes the remainder.
Replace the body of split_capital, or delete this file and its one import in service.py, when the rule is known.
"""
from decimal import Decimal


class CapitalBelowMinimum(ValueError):
    pass


def split_capital(capital: Decimal, accounts: list[str], minimum: Decimal) -> dict[str, Decimal]:
    """`accounts` is ordered by book (dt, pt, inb). Raises CapitalBelowMinimum if capital < len(accounts) * minimum."""
    floor = len(accounts) * minimum
    if capital < floor:
        raise CapitalBelowMinimum("capital is below the model minimum for this many accounts")
    out = {a: minimum for a in accounts}
    if accounts:
        out[accounts[0]] += capital - floor
    return out
