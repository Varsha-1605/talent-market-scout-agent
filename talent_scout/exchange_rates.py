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
    """The saved rate, or None if it is missing, damaged or older than 24 hours."""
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
    """Get the exchange rate between two currencies.

    Args:
        from_currency: the currency held.
        to_currency: the currency wanted.

    Returns:
        The rate with its source and date.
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
