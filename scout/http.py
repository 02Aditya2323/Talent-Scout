"""GET with retries, backoff and a small disk cache, shared by the job sources."""

import hashlib
import json
import os
import time
from pathlib import Path

import httpx


class ApiError(Exception):
    def __init__(self, message: str, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


class CachedClient:
    def __init__(
        self,
        name: str,
        client: httpx.Client | None = None,
        cache_dir: Path | None = None,
        cache_ttl: int = 12 * 3600,
        retries: int = 3,
    ):
        self.name = name
        self.client = client or httpx.Client(timeout=30)
        self.cache_dir, self.cache_ttl, self.retries = cache_dir, cache_ttl, retries

    def get(self, url: str, params: dict, secrets: dict) -> dict:
        """`secrets` go into the request (as headers or params) but never into the cache key."""
        key = hashlib.sha1(json.dumps([url, params], sort_keys=True).encode()).hexdigest()
        if cached := self._read_cache(key):
            return cached

        query = {**params, **secrets.get("params", {})}
        delay = 1.0
        for attempt in range(self.retries + 1):
            try:
                response = self.client.get(url, params=query, headers=secrets.get("headers"))
            except httpx.TransportError as exc:
                error = ApiError(f"{self.name} network error: {exc.__class__.__name__}", True)
            else:
                if response.status_code == 200:
                    data = response.json()
                    self._write_cache(key, data)
                    return data
                retryable = response.status_code == 429 or response.status_code >= 500
                error = ApiError(f"{self.name} returned HTTP {response.status_code}", retryable)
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
        if not self.cache_dir:
            return
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            (self.cache_dir / f"{key}.json").write_text(json.dumps(data))
        except OSError:
            pass  # a read-only disk only costs the cache, never the search


def cache_dir(source: str) -> Path | None:
    root = os.getenv("SCOUT_CACHE_DIR", ".cache")
    return Path(root) / source if root else None
