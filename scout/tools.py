"""The jobs API as a LangChain tool.

The model sees a one-line summary per call; the parsed postings travel as the tool
message's artifact, so they reach the graph state without passing through the model.
"""

from functools import cache

from langchain_core.tools import tool

from .adzuna import PAGE_SIZE, Adzuna, AdzunaError


@cache
def client() -> Adzuna:
    return Adzuna.from_env()


@tool(response_format="content_and_artifact")
def search_jobs(
    title: str, country: str, location: str = "", max_days_old: int = 30, pages: int = 1
) -> tuple[str, dict]:
    """Search live job ads on Adzuna, newest first.

    Args:
        title: Job title keywords, e.g. "data analyst".
        country: Two-letter Adzuna country code, e.g. "in", "us", "gb".
        location: City or region; empty string searches the whole country.
        max_days_old: Only return ads posted within this many days.
        pages: Pages of 50 ads to fetch, 1-4. Use more pages for common roles.
    """
    pages = max(1, min(pages, 4))
    label = f"'{title}' in {location or 'all of ' + country.upper()}, last {max_days_old}d"
    total, postings = 0, []
    try:
        for page in range(1, pages + 1):
            total, batch = client().search(country, title, location, max_days_old, page)
            postings += batch
            if len(batch) < PAGE_SIZE:
                break
    except AdzunaError as exc:
        artifact = {"label": label, "total": total, "postings": postings, "error": str(exc)}
        artifact["fatal"] = not exc.retryable and not postings
        return f"{label}: failed ({exc}); kept {len(postings)} ads", artifact

    with_pay = sum(1 for p in postings if p.salary_min and not p.salary_predicted)
    summary = f"{label}: {total} matching ads, returned {len(postings)} ({with_pay} state pay)"
    return summary, {"label": label, "total": total, "postings": postings}
