"""Exchange rates: live from the Frankfurter API (ECB reference rates), cached 24 hours,
with a fixed table as the fallback when the API cannot be reached."""

import json
import time
from pathlib import Path

import httpx

FRANKFURTER_URL = "https://api.frankfurter.dev/v1/latest"  # api.frankfurter.app redirects here
RATES_CACHE_DIR = Path("data/exchange_rates")
RATES_CACHE_MAX_AGE_SECONDS = 24 * 60 * 60

# Fallback: units of each currency per 1 USD, from Frankfurter (ECB) on this date.
FIXED_RATES_DATE = "2026-12-11"
FIXED_RATES_PER_USD = {
    "USD": 1.0,
    "INR": 92.42,
    "GBP": 0.77177,
    "EUR": 0.92421,
    "AUD": 1.5306,
    "BRL": 5.7373,
    "CAD": 1.4348,
    "CHF": 0.85924,
    "MXN": 19.9094,
    "NZD": 1.8544,
    "PLN": 4.1289,
    "SGD": 1.2961,
    "ZAR": 17.473,
}


def fixed_rate(from_currency: str, to_currency: str) -> dict:
    """Rate from the fixed table, going through USD."""
    rate = FIXED_RATES_PER_USD[to_currency] / FIXED_RATES_PER_USD[from_currency]
    return {
        "from": from_currency,
        "to": to_currency,
        "rate": rate,
        "source": "fixed table (Frankfurter/ECB rates saved in the code)",
        "date": FIXED_RATES_DATE,
    }


def read_cached_rate(cache_file: Path) -> dict | None:
    """The saved rate if it is younger than 24 hours, else None (also when the file is missing or damaged)."""
    try:
        saved = json.loads(cache_file.read_text(encoding="utf-8"))
        if time.time() - saved["saved_at"] >= RATES_CACHE_MAX_AGE_SECONDS:
            return None
        rate = saved["rate_info"]
        complete = {"from", "to", "rate", "source", "date"} <= set(rate) and rate["rate"] > 0
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return rate if complete else None


async def get_rate(from_currency: str, to_currency: str) -> dict:
    """How many `to_currency` units one `from_currency` unit buys, with its source and date.

    Order: same currency -> 24-hour cache -> Frankfurter API -> fixed table.
    """
    if from_currency == to_currency:
        return {"from": from_currency, "to": to_currency, "rate": 1.0, "source": "same currency", "date": None}

    cache_file = RATES_CACHE_DIR / f"{from_currency}_{to_currency}.json"
    cached = read_cached_rate(cache_file)
    if cached:
        return cached

    try:
        async with httpx.AsyncClient(timeout=10, follow_redirects=True) as client:
            response = await client.get(FRANKFURTER_URL, params={"from": from_currency, "to": to_currency})
            response.raise_for_status()
            data = response.json()
        exchange_rate = {
            "from": from_currency,
            "to": to_currency,
            "rate": data["rates"][to_currency],
            "source": "Frankfurter API (European Central Bank reference rate)",
            "date": data["date"],
        }
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        return fixed_rate(from_currency, to_currency)

    RATES_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(json.dumps({"saved_at": time.time(), "rate_info": exchange_rate}), encoding="utf-8")
    return exchange_rate
