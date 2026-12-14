"""Market numbers: pay statistics, recency, employers, the histogram and exchange rates."""

import statistics
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from talent_scout import exchange_rates, nodes
from talent_scout.brief_rules import (
    choose_salary_band,
)
from talent_scout.exchange_rates import FIXED_RATES_PER_USD, get_rate
from talent_scout.market_stats import compute_recency, compute_salary_stats, convert_histogram, top_employers
from talent_scout.salary import normalise_salary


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
    now = datetime(2026, 12, 13, tzinfo=UTC)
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


def salary(annual, employer, title, high=None):
    return {
        "status": "annual",
        "annual": annual,
        "low": annual,
        "high": high or annual,
        "employer": employer,
        "title": title,
    }


def test_pay_counts_one_salary_per_employer_and_title():
    repeated = [salary(170_000 + n, "attainx", "software engineer") for n in range(10)]  # different amounts
    others = [
        salary(100_000, "acme", "software engineer"),
        salary(120_000, "attainx", "data engineer"),
        salary(140_000, "", "software engineer"),
        salary(140_000, "", "software engineer"),
    ]  # no employer name
    stats = compute_salary_stats(repeated + others + [{"status": "missing", "annual": None}])
    assert (stats["disclosed"], stats["disclosed_postings"], stats["duplicates_collapsed"]) == (5, 14, 9)
    assert stats["median"] == 140_000
    assert stats["disclosure_share"] == pytest.approx(14 / 15)


def test_pay_counts_one_salary_per_employer_and_pay_range():
    same_range = [salary(170_000, "attainx", f"programmer {n}", high=180_000) for n in range(5)]
    others = [
        salary(170_000, "attainx", "lead programmer", high=200_000),  # another range
        salary(170_000, "acme", "programmer", high=180_000),  # another employer
        salary(170_000, "", "programmer", high=180_000),
        salary(170_000, "", "tester", high=180_000),
    ]
    stats = compute_salary_stats(same_range + others)
    assert (stats["disclosed"], stats["duplicates_collapsed"]) == (5, 4)


def test_three_disclosing_postings_give_a_band():
    salaries = [
        normalise_salary({"salary_min": amount, "salary_max": amount}, "INR", 1.0) for amount in (1e6, 2e6, 3e6)
    ]
    pay = compute_salary_stats(salaries)
    assert pay["advertised_ranges"] == [] and choose_salary_band(pay)["median"] == 2e6


async def test_histogram_is_fetched_for_the_final_area(monkeypatch):
    asked = []

    async def fake_histogram(what, where, country, use_cache):
        asked.append((what, where, country))
        return {"histogram": {"100": 3}, "calls": 1, "cache_hits": 0, "retries": 0, "errors": []}

    monkeypatch.setattr(nodes, "fetch_salary_histogram", fake_histogram)
    state = {
        "request": {},
        "location": "Shimla",
        "data_area": "Himachal Pradesh",
        "search_plan": {"country_code": "in", "location": "Himachal Pradesh", "title_variants": ["Physiotherapist"]},
        "postings": [],
        "adzuna_calls_used": 4,
    }
    update = await nodes.compute_market_stats(state)
    assert asked == [("Physiotherapist", "Himachal Pradesh", "in")]
    assert update["adzuna_calls_used"] == 5
    assert update["market_stats"]["adzuna_market"]["salary_histogram"]["total_jobs"] == 3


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


@pytest.mark.parametrize(
    "damaged",
    [
        b"<html>Service unavailable</html>",
        b"",
        b"\xff\xfe\x00",
        b"[1, 2]",
        b'{"saved_at": "yesterday", "rate_info": {}}',
        b'{"saved_at": 9999999999}',
        b'{"saved_at": 9999999999, "rate_info": {}}',
        b'{"saved_at": 9999999999, "rate_info": "1.5"}',
        b'{"saved_at": 9999999999, "rate_info": {"from": "INR", "to": "USD", "rate": "x", "source": "s", "date": "d"}}',
    ],
)
async def test_a_damaged_rate_cache_file_is_fetched_again(monkeypatch, tmp_path, damaged):
    monkeypatch.setattr(exchange_rates, "RATES_CACHE_DIR", tmp_path)
    (tmp_path / "INR_USD.json").write_bytes(damaged)
    reply = {"rates": {"USD": 0.0125}, "date": "2026-12-11"}
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=reply))
    monkeypatch.setattr(exchange_rates.httpx, "AsyncClient", lambda **kwargs: REAL_ASYNC_CLIENT(transport=transport))
    assert (await get_rate("INR", "USD"))["rate"] == 0.0125
    assert (await get_rate("INR", "USD"))["rate"] == 0.0125  # and the file was replaced with a good one


async def test_same_currency_needs_no_rate():
    assert (await get_rate("USD", "USD"))["rate"] == 1.0
