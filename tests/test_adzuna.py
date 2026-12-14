"""Step 3 unit tests: Adzuna client retries, cache, parallel cap, budget; dedupe and relevance.

No real network: httpx.MockTransport answers every request.
"""

import asyncio
import json
import time

import httpx
import pytest

from talent_scout import adzuna_client
from talent_scout.adzuna_client import AdzunaError, adzuna_get
from talent_scout.nodes import keep_most_recent, share_out_budget
from talent_scout.postings import dedupe_postings, is_relevant
from talent_scout.tools import search_jobs


@pytest.fixture(autouse=True)
def fast_and_isolated(monkeypatch, tmp_path):
    """No real waiting between retries, and a fresh cache folder per test."""
    monkeypatch.setattr(adzuna_client, "BACKOFF_SECONDS", 0)
    monkeypatch.setattr(adzuna_client, "CACHE_DIR", tmp_path / "cache")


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

    adzuna_client.ADZUNA_SEMAPHORE = asyncio.Semaphore(5)  # bind to this test's event loop
    async with client_with(handler) as client:
        await asyncio.gather(*(adzuna_get(f"in/search/{n}", {"what": "x"}, False, client) for n in range(1, 11)))
    assert most_in_flight == 5


async def test_search_jobs_stops_at_its_call_budget(monkeypatch):
    requested_pages = []

    def handler(request):
        requested_pages.append(request.url.path.rsplit("/", 1)[-1])
        return httpx.Response(200, json=page(1000, [len(requested_pages)]))

    monkeypatch.setattr("talent_scout.tools.httpx.AsyncClient", lambda: client_with(handler))
    adzuna_client.ADZUNA_SEMAPHORE = asyncio.Semaphore(5)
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
    adzuna_client.ADZUNA_SEMAPHORE = asyncio.Semaphore(5)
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


def test_share_out_budget_gives_pages_until_budget_runs_out():
    calls = [
        {"name": "search_jobs", "args": {"what": "A", "pages": 4}},
        {"name": "search_jobs", "args": {"what": "B", "pages": 4}},
        {"name": "search_jobs", "args": {"what": "C", "pages": 2}},
    ]
    shares = [share for _, share in share_out_budget(calls, calls_left=6)]
    assert shares == [4, 2, 0]


def test_keep_most_recent_keeps_newest():
    postings = [{"id": str(day), "created": f"2026-12-{day:02d}T10:00:00Z"} for day in range(1, 11)]
    kept = keep_most_recent(postings, 3)
    assert [p["id"] for p in kept] == ["10", "9", "8"]


def posting(id_, title, company="Acme", location="Bangalore"):
    return {"id": id_, "title": title, "company": company, "location": location}


def test_dedupe_by_id_and_by_title_company_location():
    postings = [
        posting("1", "Data Analyst"),
        posting("1", "Data Analyst (copy)"),  # same id
        posting("2", "Data  Analyst", company="ACME", location="bangalore"),  # same job, new id
        posting("3", "Data Analyst", company="Other Co"),
    ]
    assert [p["id"] for p in dedupe_postings(postings)] == ["1", "3"]


def test_is_relevant():
    variants = ["Data Analyst", "BI Analyst"]
    assert is_relevant("Senior Data Analyst - SQL", variants)
    assert is_relevant("BI Analyst (Power BI)", variants)
    assert not is_relevant("Data Engineer", variants)
    assert not is_relevant("Business Analyst", variants)
