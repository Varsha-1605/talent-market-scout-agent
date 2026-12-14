"""Step 5 unit tests: salary normalisation, currency conversion, stats, recency, employers, rate fallback."""

import statistics
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from talent_scout import exchange_rates
from talent_scout.exchange_rates import FIXED_RATES_PER_USD, get_rate
from talent_scout.market_stats import compute_recency, compute_salary_stats, convert_histogram, top_employers
from talent_scout.salary import default_currency, normalise_salary


def pay(low=None, high=None, predicted=False):
    return {"salary_min": low, "salary_max": high, "salary_is_predicted": predicted}


def test_annual_salary_uses_midpoint():
    assert normalise_salary(pay(80_000, 100_000), "USD", 1.0) == {
        "annual": 90_000,
        "low": 80_000,
        "high": 100_000,
        "status": "annual",
    }


def test_hourly_salary_becomes_annual():
    result = normalise_salary(pay(40, 50), "USD", 1.0)
    assert result == {"annual": 45 * 2080, "low": 40 * 2080, "high": 50 * 2080, "status": "hourly_converted"}


def test_monthly_salary_becomes_annual():
    result = normalise_salary(pay(50_000, 70_000), "INR", 1.0)  # ₹60,000 a month
    assert result == {"annual": 720_000, "low": 600_000, "high": 840_000, "status": "monthly_converted"}


def test_one_sided_salary_uses_the_value_given():
    assert normalise_salary(pay(None, 600_000), "INR", 1.0)["annual"] == 600_000


def test_predicted_missing_and_implausible_are_left_out():
    assert normalise_salary(pay(90_000, 90_000, predicted=True), "USD", 1.0)["status"] == "predicted"
    assert normalise_salary(pay(), "USD", 1.0)["status"] == "missing"
    assert normalise_salary(pay(5_000_000, 5_000_000), "USD", 1.0)["status"] == "implausible"


def test_inr_to_usd_and_usd_to_inr_conversion():
    assert normalise_salary(pay(900_000, 900_000), "INR", 0.01)["annual"] == pytest.approx(9_000)
    assert normalise_salary(pay(100_000, 100_000), "USD", 90.0)["annual"] == pytest.approx(9_000_000)


def test_default_currency():
    assert default_currency("in") == "INR"
    assert default_currency("us") == "USD"
    assert default_currency("gb") == "USD"


def test_salary_stats_match_statistics_quantiles():
    amounts = [40_000, 55_000, 60_000, 72_000, 80_000, 95_000, 120_000]
    salaries = [{"annual": a, "status": "annual"} for a in amounts]
    salaries += [{"annual": None, "status": "predicted"}, {"annual": None, "status": "missing"}]
    stats = compute_salary_stats(salaries)
    p25, _, p75 = statistics.quantiles(amounts, n=4, method="inclusive")
    assert stats["median"] == 72_000
    assert (stats["p25"], stats["p75"]) == (p25, p75)
    assert stats["disclosed"] == 7 and stats["postings"] == 9
    assert stats["disclosure_share"] == pytest.approx(7 / 9)
    assert stats["pay_spread"] == pytest.approx((p75 - p25) / 72_000)
    assert stats["excluded_predicted"] == 1 and stats["excluded_missing"] == 1


def test_salary_stats_with_no_disclosed_pay():
    stats = compute_salary_stats([{"annual": None, "status": "missing"}])
    assert stats["median"] is None and stats["disclosed"] == 0 and stats["disclosure_share"] == 0


def test_recency():
    now = datetime(2026, 12, 13, tzinfo=timezone.utc)
    created = [(now - timedelta(days=days)).isoformat() for days in (1, 3, 10, 40)] + ["not a date"]
    recency = compute_recency([{"created": c} for c in created], now)
    assert recency["posted_last_7_days"] == 2
    assert recency["posted_last_30_days"] == 3
    assert recency["share_last_7_days"] == pytest.approx(2 / 5)
    assert recency["median_age_days"] == pytest.approx(6.5)


def test_top_employers_ignore_case_and_blank_names():
    postings = [{"company": "Acme"}, {"company": "ACME"}, {"company": "Beta"}, {"company": ""}]
    assert top_employers(postings) == [{"company": "Acme", "postings": 2}, {"company": "Beta", "postings": 1}]


def test_convert_histogram():
    result = convert_histogram({"200000": 5, "100000": 3}, 0.01)
    assert result == {"buckets": [{"from": 1000.0, "jobs": 3}, {"from": 2000.0, "jobs": 5}], "total_jobs": 8}
    assert convert_histogram(None, 1.0) is None


REAL_ASYNC_CLIENT = httpx.AsyncClient  # kept before the test below patches httpx.AsyncClient


def network_down(request):
    raise httpx.ConnectError("no network", request=request)


async def test_rate_falls_back_to_fixed_table_when_frankfurter_fails(monkeypatch, tmp_path):
    monkeypatch.setattr(exchange_rates, "RATES_CACHE_DIR", tmp_path)  # empty cache
    monkeypatch.setattr(
        exchange_rates.httpx,
        "AsyncClient",
        lambda **kwargs: REAL_ASYNC_CLIENT(transport=httpx.MockTransport(network_down)),
    )
    rate = await get_rate("INR", "USD")
    assert rate["source"].startswith("fixed table")
    assert rate["rate"] == pytest.approx(1 / FIXED_RATES_PER_USD["INR"])


async def test_same_currency_needs_no_rate():
    assert (await get_rate("USD", "USD"))["rate"] == 1.0
