"""Thin Adzuna search client: retries, backoff and a small disk cache.

Only the /search endpoint is used. Adzuna's own histogram and top-company endpoints
are deliberately avoided: every aggregate in the brief is computed by this project.
"""

import hashlib
import json
import os
import time
from datetime import datetime
from pathlib import Path

import httpx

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


class AdzunaError(Exception):
    def __init__(self, message: str, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


class Adzuna:
    def __init__(
        self,
        app_id: str,
        app_key: str,
        client: httpx.Client | None = None,
        cache_dir: Path | None = None,
        cache_ttl: int = 12 * 3600,
        retries: int = 3,
    ):
        self.app_id, self.app_key = app_id, app_key
        self.client = client or httpx.Client(timeout=20)
        self.cache_dir, self.cache_ttl, self.retries = cache_dir, cache_ttl, retries

    @classmethod
    def from_env(cls) -> "Adzuna":
        app_id, app_key = os.getenv("ADZUNA_APP_ID"), os.getenv("ADZUNA_APP_KEY")
        if not app_id or not app_key:
            raise AdzunaError("ADZUNA_APP_ID and ADZUNA_APP_KEY are not set")
        cache = os.getenv("SCOUT_CACHE_DIR", ".cache/adzuna")
        return cls(app_id, app_key, cache_dir=Path(cache) if cache else None)

    def search(
        self, country: str, what: str, where: str = "", max_days_old: int = 30, page: int = 1
    ) -> tuple[int, list[Posting]]:
        if country not in CURRENCY:
            raise AdzunaError(f"Adzuna does not cover country '{country}'")
        params = {
            "what": what,
            "results_per_page": PAGE_SIZE,
            "max_days_old": max_days_old,
            "sort_by": "date",
            "content-type": "application/json",
        }
        if where:
            params["where"] = where
        data = self._get(BASE_URL.format(country=country, page=page), params)
        postings = [p for raw in data.get("results", []) if (p := _parse(raw, what))]
        return int(data.get("count") or 0), postings

    def _get(self, url: str, params: dict) -> dict:
        key = hashlib.sha1(json.dumps([url, params], sort_keys=True).encode()).hexdigest()
        if cached := self._read_cache(key):
            return cached

        auth = {"app_id": self.app_id, "app_key": self.app_key}
        delay = 1.0
        for attempt in range(self.retries + 1):
            try:
                response = self.client.get(url, params={**params, **auth})
            except httpx.TransportError as exc:
                error = AdzunaError(f"network error: {exc.__class__.__name__}", retryable=True)
            else:
                if response.status_code == 200:
                    data = response.json()
                    self._write_cache(key, data)
                    return data
                retryable = response.status_code == 429 or response.status_code >= 500
                error = AdzunaError(f"Adzuna returned HTTP {response.status_code}", retryable)
                if retryable and (wait := response.headers.get("Retry-After", "")).isdigit():
                    delay = max(delay, float(wait))
            if not error.retryable or attempt == self.retries:
                raise error
            time.sleep(delay)
            delay *= 2
        raise AssertionError("unreachable")

    def _read_cache(self, key: str) -> dict | None:
        if not self.cache_dir:
            return None
        path = self.cache_dir / f"{key}.json"
        if path.exists() and time.time() - path.stat().st_mtime < self.cache_ttl:
            return json.loads(path.read_text())
        return None

    def _write_cache(self, key: str, data: dict) -> None:
        if self.cache_dir:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            (self.cache_dir / f"{key}.json").write_text(json.dumps(data))


def _parse(raw: dict, query: str) -> Posting | None:
    """Turn one Adzuna result into a Posting. Malformed rows are dropped, not fatal."""
    try:
        return Posting(
            id=str(raw["id"]),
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
