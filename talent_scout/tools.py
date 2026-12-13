"""LangChain tools the model can call. The model chooses the arguments."""

import httpx
from langchain_core.tools import tool

from talent_scout.settings import ADZUNA_APP_ID, ADZUNA_APP_KEY, ADZUNA_BASE_URL


@tool
async def search_jobs(what: str, where: str, country: str, max_days_old: int = 30, page: int = 1) -> dict:
    """Search Adzuna for job postings.

    Args:
        what: Job title or keywords, e.g. "Data Analyst".
        where: City, state or region, e.g. "Bangalore" or "Texas". Empty string for the whole country.
        country: Two-letter lowercase country code, e.g. "in", "us", "gb".
        max_days_old: Only postings from the last N days.
        page: Results page number, starting at 1.
    """
    params = {
        "app_id": ADZUNA_APP_ID,
        "app_key": ADZUNA_APP_KEY,
        "results_per_page": 50,
        "what": what,
        "max_days_old": max_days_old,
        "content-type": "application/json",
    }
    if where:
        params["where"] = where
    url = f"{ADZUNA_BASE_URL}/{country.lower()}/search/{page}"
    async with httpx.AsyncClient(timeout=15) as client:
        response = await client.get(url, params=params)
        response.raise_for_status()
        data = response.json()
    return {"count": data.get("count", 0), "results": data.get("results", [])}
