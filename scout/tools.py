"""The job sources as LangChain tools. The model picks which to call and how much to ask for.

The model sees a one-line summary per call; the parsed postings travel as the tool
message's artifact, so they reach the graph state without passing through the model.
"""

import math
import os
from functools import cache

from langchain_core.tools import tool

from . import adzuna, jsearch
from .http import ApiError

MAX_ADS = int(os.getenv("SCOUT_MAX_ADS", "100"))  # per call; lower it on a small API quota


@cache
def adzuna_client() -> adzuna.Adzuna:
    return adzuna.Adzuna.from_env()


@cache
def jsearch_client() -> jsearch.JSearch:
    return jsearch.JSearch.from_env()


def label(source: str, title: str, country: str, location: str, days: int) -> str:
    return f"{source}: '{title}' in {location or 'all of ' + country.upper()}, last {days}d"


def failed(name: str, exc: ApiError, postings: list, total: int = 0) -> tuple[str, dict]:
    artifact = {"label": name, "total": total, "postings": postings, "error": str(exc)}
    artifact["fatal"] = not exc.retryable and not postings
    return f"{name}: failed ({exc}); kept {len(postings)} ads", artifact


def done(name: str, postings: list, total: int | None) -> tuple[str, dict]:
    with_pay = sum(1 for p in postings if p.salary_min and not p.salary_predicted)
    count = f"{total} matching ads, " if total is not None else ""
    summary = f"{name}: {count}returned {len(postings)} ({with_pay} state pay)"
    return summary, {"label": name, "total": total or 0, "postings": postings}


@tool(response_format="content_and_artifact")
def search_adzuna(
    title: str, country: str, location: str = "", max_days_old: int = 30, max_ads: int = 50
) -> tuple[str, dict]:
    """Search Adzuna job ads by title, newest first.

    Best for counting the market: it reports how many ads match in total. Descriptions
    are cut to about 500 characters, so it shows few skills. 50 ads per request.

    Args:
        title: Words that must appear in the job title, e.g. "data analyst".
        country: Two-letter country code, e.g. "in", "us", "gb".
        location: City or region; empty string searches the whole country.
        max_days_old: Only return ads posted within this many days.
        max_ads: How many ads to fetch, 50-200.
    """
    name = label("Adzuna", title, country, location, max_days_old)
    pages = math.ceil(min(max_ads, MAX_ADS) / adzuna.PAGE_SIZE)
    total, postings = 0, []
    try:
        for page in range(1, max(pages, 1) + 1):
            total, batch = adzuna_client().search(country, title, location, max_days_old, page)
            postings += batch
            if len(batch) < adzuna.PAGE_SIZE:
                break
    except ApiError as exc:
        return failed(name, exc, postings, total)
    return done(name, postings, total)


@tool(response_format="content_and_artifact")
def search_google_jobs(
    title: str, country: str, location: str = "", max_days_old: int = 30, max_ads: int = 30
) -> tuple[str, dict]:
    """Search Google for Jobs (LinkedIn, Indeed, Glassdoor, company career sites) via JSearch.

    Best for detail: full descriptions (skills) and more stated salaries. It gives no
    total count, and every 10 ads cost one request from a small quota.

    Args:
        title: Job title, e.g. "data analyst".
        country: Two-letter country code, e.g. "in", "us", "gb".
        location: City or region; empty string searches the whole country.
        max_days_old: Only return ads posted within this many days.
        max_ads: How many ads to fetch, 10-50.
    """
    name = label("Google Jobs", title, country, location, max_days_old)
    pages = max(1, min(math.ceil(min(max_ads, MAX_ADS) / jsearch.PAGE_SIZE), 5))
    try:
        postings = jsearch_client().search(country, title, location, max_days_old, pages)
    except ApiError as exc:
        return failed(name, exc, [])
    return done(name, postings, None)


TOOLS = [search_adzuna, search_google_jobs]
