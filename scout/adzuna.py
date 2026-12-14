"""Adzuna job search (https://developer.adzuna.com).

Only the /search endpoint is used. Adzuna's own histogram and top-company endpoints
are deliberately avoided: every aggregate in the brief is computed by this project.
"""

import os
from datetime import datetime

from .http import ApiError, CachedClient, cache_dir
from .schemas import Posting

BASE_URL = "https://api.adzuna.com/v1/api/jobs/{country}/search/{page}"
PAGE_SIZE = 50

CURRENCY = {
    "at": "EUR",
    "au": "AUD",
    "be": "EUR",
    "br": "BRL",
    "ca": "CAD",
    "ch": "CHF",
    "de": "EUR",
    "es": "EUR",
    "fr": "EUR",
    "gb": "GBP",
    "in": "INR",
    "it": "EUR",
    "mx": "MXN",
    "nl": "EUR",
    "nz": "NZD",
    "pl": "PLN",
    "sg": "SGD",
    "us": "USD",
    "za": "ZAR",
}


class Adzuna:
    def __init__(self, app_id: str, app_key: str, http: CachedClient | None = None):
        self.secrets = {"params": {"app_id": app_id, "app_key": app_key}}
        self.http = http or CachedClient("Adzuna", cache_dir=cache_dir("adzuna"))

    @classmethod
    def from_env(cls) -> "Adzuna":
        app_id, app_key = os.getenv("ADZUNA_APP_ID"), os.getenv("ADZUNA_APP_KEY")
        if not app_id or not app_key:
            raise ApiError("ADZUNA_APP_ID and ADZUNA_APP_KEY are not set")
        return cls(app_id, app_key)

    def search(
        self, country: str, title: str, where: str = "", max_days_old: int = 30, page: int = 1
    ) -> tuple[int, list[Posting]]:
        if country not in CURRENCY:
            raise ApiError(f"Adzuna does not cover country '{country}'")
        params = {
            "title_only": title,  # match the job title, not any word in the ad
            "results_per_page": PAGE_SIZE,
            "max_days_old": max_days_old,
            "sort_by": "date",
            "content-type": "application/json",
        }
        if where:
            params["where"] = where
        data = self.http.get(BASE_URL.format(country=country, page=page), params, self.secrets)
        postings = [p for raw in data.get("results", []) if (p := parse(raw, title))]
        return int(data.get("count") or 0), postings


def parse(raw: dict, query: str) -> Posting | None:
    """Turn one Adzuna result into a Posting. Malformed rows are dropped, not fatal."""
    try:
        return Posting(
            id=f"az-{raw['id']}",
            source="adzuna",
            title=raw["title"].strip(),
            company=(raw.get("company") or {}).get("display_name"),
            location=(raw.get("location") or {}).get("display_name", ""),
            created=datetime.fromisoformat(raw["created"].replace("Z", "+00:00")),
            description=raw.get("description", ""),
            url=raw.get("redirect_url", ""),
            salary_min=raw.get("salary_min"),
            salary_max=raw.get("salary_max"),
            salary_predicted=str(raw.get("salary_is_predicted", "0")) == "1",
            contract_time=raw.get("contract_time"),
            contract_type=raw.get("contract_type"),
            query=query,
        )
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
