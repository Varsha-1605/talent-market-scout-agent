"""Adzuna fetches: search_jobs is the LangChain tool bound to the model; the histogram is a plain fetch.

The model chooses search_jobs' visible arguments (title, location, days, pages).
`use_cache` and `max_calls` are InjectedToolArg: hidden from the model and filled in
by fetch_postings, so the model cannot change the budget or the cache.
Each fetch reports how many Adzuna calls it used, cache hits and retries.
"""

import asyncio
import math
from typing import Annotated

import httpx
from langchain_core.tools import InjectedToolArg, tool

from talent_scout.adzuna_client import AdzunaError, adzuna_get
from talent_scout.postings import clean_posting

RESULTS_PER_PAGE = 50
MAX_PAGES_PER_SEARCH = 10


@tool
async def search_jobs(
    what: str,
    where: str,
    country: str,
    max_days_old: int,
    pages: int,
    use_cache: Annotated[bool, InjectedToolArg],
    max_calls: Annotated[int, InjectedToolArg],
) -> dict:
    """Search Adzuna for job postings with one job title. Each page holds up to 50 postings.

    Args:
        what: One job title, e.g. "Data Analyst".
        where: City, state or region, e.g. "Bangalore" or "Texas". Empty string for the whole country.
        country: Two-letter lowercase country code, e.g. "in", "us", "gb".
        max_days_old: Only postings from the last N days.
        pages: How many pages of 50 to fetch (1 to 10).
    """
    params = {"results_per_page": RESULTS_PER_PAGE, "what": what, "max_days_old": max_days_old}
    if where:
        params["where"] = where
    pages = max(1, min(pages, MAX_PAGES_PER_SEARCH, max_calls))
    # count stays None unless page 1 succeeds, so a failed search never reports "0 jobs".
    report = {"what": what, "count": None, "postings": [], "calls": 0, "cache_hits": 0, "retries": 0, "errors": []}
    if max_calls < 1:
        report["errors"].append(f"No Adzuna calls left in this run's budget for '{what}'.")
        return report

    async with httpx.AsyncClient() as client:
        # Page 1 first: its total count tells us how many pages really exist.
        try:
            data, from_cache, retries = await adzuna_get(f"{country.lower()}/search/1", params, use_cache, client)
        except AdzunaError as error:
            report["calls"] += 1  # the failed call still used Adzuna quota
            report["errors"].append(str(error))
            return report
        add_page(report, data, from_cache, retries)
        report["count"] = data.get("count", 0)

        pages_that_exist = math.ceil(report["count"] / RESULTS_PER_PAGE)
        more_pages = range(2, min(pages, pages_that_exist) + 1)
        results = await asyncio.gather(
            *(adzuna_get(f"{country.lower()}/search/{page}", params, use_cache, client) for page in more_pages),
            return_exceptions=True,
        )
    for result in results:
        if isinstance(result, Exception):
            report["calls"] += 1
            report["errors"].append(str(result))
        else:
            add_page(report, *result)
    return report


def add_page(report: dict, data: dict, from_cache: bool, retries: int) -> None:
    """Add one page's postings and its call statistics to the tool's report."""
    report["postings"].extend(clean_posting(raw) for raw in data.get("results", []))
    report["cache_hits" if from_cache else "calls"] += 1
    report["retries"] += retries


async def fetch_salary_histogram(what: str, where: str, country: str, use_cache: bool) -> dict:
    """Adzuna's market-wide salary distribution for a title and location (a plain fetch, not a tool).

    Fetched once per run for the main title by compute_market_stats. Market-wide context only:
    it is Adzuna's own data, never mixed with the postings we fetched.
    """
    report = {"histogram": None, "calls": 0, "cache_hits": 0, "retries": 0, "errors": []}
    params = {"what": what}
    if where:
        params["where"] = where
    async with httpx.AsyncClient() as client:
        try:
            data, from_cache, retries = await adzuna_get(f"{country.lower()}/histogram", params, use_cache, client)
        except AdzunaError as error:
            report["calls"] += 1
            report["errors"].append(str(error))
            return report
    report["histogram"] = data.get("histogram") or {}
    report["cache_hits" if from_cache else "calls"] += 1
    report["retries"] += retries
    return report
