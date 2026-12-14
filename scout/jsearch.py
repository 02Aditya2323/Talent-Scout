"""JSearch by OpenWeb Ninja: Google for Jobs results (LinkedIn, Indeed, Glassdoor, career
sites) with full descriptions and parsed salaries. https://www.openwebninja.com/api/jsearch

Only /search-v2 is used; the estimated-salary endpoints are left alone for the same reason
as Adzuna's aggregates.
"""

import os
from datetime import datetime

from .http import ApiError, CachedClient, cache_dir
from .schemas import Posting

SEARCH_URL = "https://api.openwebninja.com/jsearch/search-v2"
PAGE_SIZE = 10  # one credit per page
PERIODS = {"HOUR": "hour", "DAY": "day", "WEEK": "week", "MONTH": "month", "YEAR": "year"}
DESCRIPTION_CHARS = 2500  # qualifications first, then the description, kept within a batch


class JSearch:
    def __init__(self, api_key: str, http: CachedClient | None = None):
        self.secrets = {"headers": {"x-api-key": api_key}}
        self.http = http or CachedClient("JSearch", cache_dir=cache_dir("jsearch"))

    @classmethod
    def from_env(cls) -> "JSearch":
        if not (key := os.getenv("JSEARCH_API_KEY")):
            raise ApiError("JSEARCH_API_KEY is not set")
        return cls(key)

    def search(
        self, country: str, title: str, where: str = "", max_days_old: int = 30, pages: int = 1
    ) -> list[Posting]:
        params = {
            "query": f"{title} jobs in {where}" if where else f"{title} jobs",
            "country": country,
            "date_posted": date_filter(max_days_old),
            "num_pages": pages,
        }
        data = self.http.get(SEARCH_URL, params, self.secrets)
        if data.get("status") not in (None, "OK"):
            raise ApiError(f"JSearch returned status {data.get('status')}")
        jobs = (data.get("data") or {}).get("jobs") or []
        return [p for raw in jobs if (p := parse(raw, title))]


def date_filter(days: int) -> str:
    for limit, value in ((1, "today"), (3, "3days"), (7, "week"), (30, "month")):
        if days <= limit:
            return value
    return "all"


def parse(raw: dict, query: str) -> Posting | None:
    try:
        quals = (raw.get("job_highlights") or {}).get("Qualifications") or []
        text = " ".join(quals) + "\n" + (raw.get("job_description") or "")
        types = raw.get("job_employment_types") or []
        place = raw.get("job_location") or ", ".join(
            x for x in (raw.get("job_city"), raw.get("job_state")) if x
        )
        return Posting(
            id=f"js-{raw['job_id']}",
            source="jsearch",
            title=raw["job_title"].strip(),
            company=raw.get("employer_name"),
            location=place or "",
            created=datetime.fromisoformat(
                raw["job_posted_at_datetime_utc"].replace("Z", "+00:00")
            ),
            description=text.strip()[:DESCRIPTION_CHARS],
            url=raw.get("job_apply_link", ""),
            salary_min=raw.get("job_min_salary"),
            salary_max=raw.get("job_max_salary"),
            salary_period=PERIODS.get(raw.get("job_salary_period") or ""),
            contract_time="full_time" if "FULLTIME" in types else None,
            contract_type="contract" if "CONTRACTOR" in types else None,
            remote=bool(raw.get("job_is_remote")),
            query=query,
        )
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
