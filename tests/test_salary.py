"""Reading salaries: annual amounts, currency conversion and pay written as text."""

import pytest

from talent_scout.salary import default_currency, normalise_salary, parse_pay_quote, quote_appears_in_posting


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


def test_parse_6_to_10_lpa():
    assert parse_pay_quote("6-10 LPA") == {"min": 600_000, "max": 1_000_000, "period": "year", "currency": "INR"}


def test_parse_other_pay_formats():
    assert parse_pay_quote("₹50,000 per month") == {"min": 50_000, "max": 50_000, "period": "month", "currency": "INR"}
    assert parse_pay_quote("$80k-$100k") == {"min": 80_000, "max": 100_000, "period": None, "currency": "USD"}
    assert parse_pay_quote("$45/hr") == {"min": 45, "max": 45, "period": "hour", "currency": "USD"}
    assert parse_pay_quote("1.2 crore")["min"] == 12_000_000
    assert parse_pay_quote("3+ years, 8 LPA")["min"] == 800_000  # years of experience are not pay
    assert parse_pay_quote("competitive salary") is None


def test_quote_must_appear_in_the_posting():
    posting = {"title": "Data Analyst", "description": "Great team. CTC  6-10 LPA for the right person."}
    assert quote_appears_in_posting("CTC 6-10 LPA", posting)
    assert quote_appears_in_posting("ctc 6-10 lpa", posting)
    assert not quote_appears_in_posting("CTC 8-12 LPA", posting)
