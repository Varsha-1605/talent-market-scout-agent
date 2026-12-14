"""The Adzuna client (retries, cache, parallel cap) and the search tool's call budget.

No real network: httpx.MockTransport answers every request.
"""

import asyncio
import json
import time

import httpx
import pytest

from talent_scout import adzuna_client
from talent_scout.adzuna_client import AdzunaError, adzuna_get
from talent_scout.tools import fetch_salary_histogram, search_jobs


@pytest.fixture(autouse=True)
def fast_and_isolated(monkeypatch, tmp_path):
    """No real waiting between retries, and a fresh cache folder per test."""
    monkeypatch.setattr(adzuna_client, "BACKOFF_SECONDS", 0)
    monkeypatch.setattr(adzuna_client, "CACHE_DIR", tmp_path / "cache")
    # A new cap for each test: a semaphore belongs to the event loop that first uses it.
    monkeypatch.setattr(adzuna_client, "ADZUNA_SEMAPHORE", asyncio.Semaphore(5))


REAL_ASYNC_CLIENT = httpx.AsyncClient  # kept before any test patches httpx.AsyncClient


def client_with(handler) -> httpx.AsyncClient:
    return REAL_ASYNC_CLIENT(transport=httpx.MockTransport(handler))


def page(count: int, ids: list[int]) -> dict:
    return {
        "count": count,
        "results": [{"id": i, "title": "Data Analyst", "company": {"display_name": f"C{i}"}} for i in ids],
    }


async def test_429_then_200_retries_and_succeeds():
    answers = iter([httpx.Response(429), httpx.Response(200, json={"count": 1, "results": []})])
    async with client_with(lambda request: next(answers)) as client:
        data, from_cache, retries = await adzuna_get("in/search/1", {"what": "x"}, False, client)
    assert data["count"] == 1 and not from_cache and retries == 1


async def test_repeated_500_raises_after_three_attempts():
    attempts = []

    def handler(request):
        attempts.append(request)
        return httpx.Response(500)

    async with client_with(handler) as client:
        with pytest.raises(AdzunaError):
            await adzuna_get("in/search/1", {"what": "x"}, False, client)
    assert len(attempts) == 3


async def test_timeout_is_retried():
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            raise httpx.ReadTimeout("slow", request=request)
        return httpx.Response(200, json={"count": 0, "results": []})

    async with client_with(handler) as client:
        _, _, retries = await adzuna_get("in/search/1", {"what": "x"}, False, client)
    assert retries == 1 and len(calls) == 2


async def test_401_is_not_retried():
    attempts = []

    def handler(request):
        attempts.append(request)
        return httpx.Response(401)

    async with client_with(handler) as client:
        with pytest.raises(AdzunaError, match="401"):
            await adzuna_get("in/search/1", {"what": "x"}, False, client)
    assert len(attempts) == 1


async def test_cache_hit_skips_http_and_old_entry_is_fetched_again():
    hits = []

    def handler(request):
        hits.append(request)
        return httpx.Response(200, json={"count": 7, "results": []})

    params = {"what": "Data Analyst"}
    async with client_with(handler) as client:
        await adzuna_get("in/search/1", params, True, client)  # fills the cache
        data, from_cache, _ = await adzuna_get("in/search/1", params, True, client)
        assert from_cache and data["count"] == 7 and len(hits) == 1

        # Make the cache entry 25 hours old: it must be fetched again.
        file = adzuna_client.cache_path("in/search/1", params)
        saved = json.loads(file.read_text())
        saved["saved_at"] = time.time() - 25 * 60 * 60
        file.write_text(json.dumps(saved))
        _, from_cache, _ = await adzuna_get("in/search/1", params, True, client)
    assert not from_cache and len(hits) == 2


async def test_no_more_than_five_calls_at_once():
    in_flight = 0
    most_in_flight = 0

    async def handler(request):
        nonlocal in_flight, most_in_flight
        in_flight += 1
        most_in_flight = max(most_in_flight, in_flight)
        await asyncio.sleep(0.05)
        in_flight -= 1
        return httpx.Response(200, json={"count": 0, "results": []})

    async with client_with(handler) as client:
        await asyncio.gather(*(adzuna_get(f"in/search/{n}", {"what": "x"}, False, client) for n in range(1, 11)))
    assert most_in_flight == 5


async def test_search_jobs_stops_at_its_call_budget(monkeypatch):
    requested_pages = []

    def handler(request):
        requested_pages.append(request.url.path.rsplit("/", 1)[-1])
        return httpx.Response(200, json=page(1000, [len(requested_pages)]))

    monkeypatch.setattr("talent_scout.tools.httpx.AsyncClient", lambda: client_with(handler))
    report = await search_jobs.ainvoke(
        {
            "what": "Data Analyst",
            "where": "",
            "country": "in",
            "max_days_old": 30,
            "pages": 8,
            "use_cache": False,
            "max_calls": 3,
        }
    )
    assert report["calls"] == 3 and sorted(requested_pages) == ["1", "2", "3"]


async def test_search_jobs_fetches_only_pages_that_exist(monkeypatch):
    requested = []

    def handler(request):
        requested.append(request)
        return httpx.Response(200, json=page(60, [len(requested)]))  # 60 postings = 2 pages

    monkeypatch.setattr("talent_scout.tools.httpx.AsyncClient", lambda: client_with(handler))
    report = await search_jobs.ainvoke(
        {
            "what": "Data Analyst",
            "where": "",
            "country": "in",
            "max_days_old": 30,
            "pages": 10,
            "use_cache": False,
            "max_calls": 10,
        }
    )
    assert report["calls"] == 2 and report["count"] == 60


async def test_salary_histogram_is_returned_with_its_call_count(monkeypatch):
    def handler(request):
        return httpx.Response(200, json={"histogram": {"60000": 4}})

    monkeypatch.setattr("talent_scout.tools.httpx.AsyncClient", lambda: client_with(handler))
    report = await fetch_salary_histogram("Data Analyst", "Austin", "US", use_cache=False)
    assert report == {"histogram": {"60000": 4}, "calls": 1, "cache_hits": 0, "retries": 0, "errors": []}


async def test_a_failed_salary_histogram_is_reported_not_raised(monkeypatch):
    monkeypatch.setattr(
        "talent_scout.tools.httpx.AsyncClient", lambda: client_with(lambda request: httpx.Response(401))
    )
    report = await fetch_salary_histogram("Data Analyst", "", "us", use_cache=False)
    assert report["histogram"] is None and report["calls"] == 1 and "401" in report["errors"][0]


async def test_a_reply_that_is_not_json_is_retried_then_reported():
    attempts = []

    def handler(request):
        attempts.append(request)
        return httpx.Response(200, text="<html>Service unavailable</html>")

    async with client_with(handler) as client:
        with pytest.raises(AdzunaError, match="after 3 attempts"):
            await adzuna_get("in/search/1", {"what": "x"}, False, client)
    assert len(attempts) == 3


@pytest.mark.parametrize("content", ["not json", '{"data": {}}', "[]"])
async def test_a_damaged_cache_file_is_fetched_again(content):
    params = {"what": "Data Analyst"}
    adzuna_client.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    adzuna_client.cache_path("in/search/1", params).write_text(content, encoding="utf-8")

    async with client_with(lambda request: httpx.Response(200, json={"count": 2, "results": []})) as client:
        data, from_cache, _ = await adzuna_get("in/search/1", params, True, client)

    assert data["count"] == 2 and not from_cache
