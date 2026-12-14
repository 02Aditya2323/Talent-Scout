"""Salary normalisation: every stated salary becomes one number per posting, per year.

Postings mix hourly, daily, monthly and annual pay, and Adzuna also fills in its own
estimates. Estimates are excluded. The period comes from the text when the analysis
step found one, otherwise from the size of the number.
"""

from functools import cache

import httpx

from .schemas import PayPeriod, Posting

PER_YEAR = {"year": 1, "month": 12, "day": 260, "hour": 2080}

# Upper bounds (hour, day, month) for a figure to be read as that period, by currency.
# Anything above the month bound is read as annual.
_USD_LIKE = (200, 1_500, 20_000)
PERIOD_BOUNDS = {
    "INR": (2_000, 15_000, 150_000),
    "BRL": (500, 3_000, 40_000),
    "MXN": (1_500, 10_000, 150_000),
    "ZAR": (1_500, 10_000, 150_000),
    "PLN": (500, 3_000, 40_000),
}


def guess_period(amount: float, currency: str) -> str:
    hour, day, month = PERIOD_BOUNDS.get(currency, _USD_LIKE)
    if amount < hour:
        return "hour"
    if amount < day:
        return "day"
    if amount < month:
        return "month"
    return "year"


def annual_pay(posting: Posting, currency: str, stated_period: str = "unknown") -> float | None:
    """Annual midpoint of the stated salary, or None if the posting states none."""
    if posting.salary_predicted:
        return None
    low, high = posting.salary_min, posting.salary_max
    values = [v for v in (low, high) if v and v > 0]
    if not values:
        return None
    midpoint = sum(values) / len(values)
    period = stated_period if stated_period in PER_YEAR else guess_period(midpoint, currency)
    return midpoint * PER_YEAR[period]


def per_period(annual: float, period: PayPeriod) -> float:
    return annual / PER_YEAR[period]


@cache
def fx_rate(base: str, target: str) -> tuple[float, str] | None:
    """Latest ECB reference rate via the public Frankfurter API, or None if unavailable."""
    if base == target:
        return 1.0, ""
    try:
        response = httpx.get(
            "https://api.frankfurter.dev/v1/latest",
            params={"base": base, "symbols": target},
            timeout=10,
        )
        response.raise_for_status()
        data = response.json()
        return float(data["rates"][target]), data["date"]
    except (httpx.HTTPError, KeyError, ValueError):
        return None
