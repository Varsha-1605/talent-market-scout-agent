import asyncio
import hashlib
import json
import time
from pathlib import Path

import httpx

from talent_scout.settings import ADZUNA_APP_ID, ADZUNA_APP_KEY, ADZUNA_BASE_URL

TIMEOUT_SECONDS = 15
MAX_ATTEMPTS = 3  # first try + 2 retries
BACKOFF_SECONDS = 1.0  # waits 1s, then 2s between attempts
CACHE_DIR = Path("data/adzuna_cache")
CACHE_MAX_AGE_SECONDS = 24 * 60 * 60

# At most 5 Adzuna calls in flight at once, across all runs in this process.
# Rate limits (HTTP 429) are handled by the retry with backoff below.
ADZUNA_SEMAPHORE = asyncio.Semaphore(5)


class AdzunaError(Exception):
    pass


class RetryableError(Exception):
    pass


def cache_path(path: str, params: dict) -> Path:
    """One cache file per request; the API keys are left out of its name."""
    key_text = path + json.dumps(params, sort_keys=True)
    return CACHE_DIR / f"{hashlib.sha256(key_text.encode()).hexdigest()}.json"


def read_cache(path: str, params: dict) -> dict | None:
    """The saved response, or None if it is older than 24 hours or damaged."""
    file = cache_path(path, params)
    if not file.exists():
        return None
    try:
        saved = json.loads(file.read_text(encoding="utf-8"))
        if time.time() - saved["saved_at"] > CACHE_MAX_AGE_SECONDS:
            return None
        return saved["data"]
    except (ValueError, KeyError, TypeError):
        return None


def write_cache(path: str, params: dict, data: dict) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_path(path, params).write_text(json.dumps({"saved_at": time.time(), "data": data}), encoding="utf-8")


async def adzuna_get(path: str, params: dict, use_cache: bool, client: httpx.AsyncClient) -> tuple[dict, bool, int]:
    """Call an Adzuna endpoint, with cache and retries.

    Args:
        path: the endpoint, e.g. "in/search/1".
        params: the query parameters, without the keys.
        use_cache: whether a saved response may be used.
        client: the HTTP client.

    Returns:
        The data, whether it came from the cache, and the retries used.
    """
    if use_cache:
        cached = read_cache(path, params)
        if cached is not None:
            return cached, True, 0

    query = {"app_id": ADZUNA_APP_ID, "app_key": ADZUNA_APP_KEY, "content-type": "application/json", **params}
    url = f"{ADZUNA_BASE_URL}/{path}"
    retries = 0
    async with ADZUNA_SEMAPHORE:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                response = await client.get(url, params=query, timeout=TIMEOUT_SECONDS)
                if response.status_code == 429 or response.status_code >= 500:
                    raise RetryableError(f"HTTP {response.status_code}")
                if response.status_code >= 400:
                    # 401 bad key, 400 bad parameters...: retrying will not help.
                    raise AdzunaError(f"Adzuna refused the request (HTTP {response.status_code}) for {path}")
                data = response.json()
                write_cache(path, params, data)
                return data, False, retries
            # ValueError: the reply was not JSON, e.g. an error page sent with HTTP 200.
            except (RetryableError, httpx.RequestError, ValueError) as error:
                if attempt == MAX_ATTEMPTS:
                    raise AdzunaError(f"Adzuna failed after {MAX_ATTEMPTS} attempts for {path}: {error}") from error
                retries += 1
                await asyncio.sleep(BACKOFF_SECONDS * 2 ** (attempt - 1))
    raise AdzunaError(f"Adzuna was not called for {path}")  # reached only if MAX_ATTEMPTS were below 1
