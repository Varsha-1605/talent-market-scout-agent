"""The fixed rules: confidence tags, the salary band and the hiring outlook."""

import pytest
from conftest import brief_state, pay_stats

from talent_scout import brief_nodes
from talent_scout.brief_rules import (
    cap_pay_confidence,
    cap_skill_confidence,
    choose_salary_band,
    confidence_for,
    decide_outlook,
    spread_level,
)


@pytest.mark.parametrize("count, expected", [(14, "Low"), (15, "Medium"), (49, "Medium"), (50, "High")])
def test_confidence_for(count, expected):
    assert confidence_for(count) == expected


def test_caps():
    assert cap_pay_confidence(confidence_for(60), pay_spread=0.6) == "Medium"  # wide spread
    assert cap_pay_confidence(confidence_for(60), pay_spread=0.3) == "High"
    assert cap_skill_confidence(confidence_for(60), share=0.15) == "Medium"
    assert cap_skill_confidence(confidence_for(60), share=0.25) == "High"


@pytest.mark.parametrize(
    "demand, spread, label",
    [
        ("high", "wide", "Hard to fill"),
        ("high", "normal", "Competitive"),
        ("low", "narrow", "Favourable"),
        ("low", "unknown", "Favourable"),  # unknown spread is "not wide"
        ("low", "wide", "Competitive"),
        ("medium", "wide", "Competitive"),
        ("high", "unknown", "Competitive"),  # unknown spread is never "wide"
    ],
)
def test_decide_outlook(demand, spread, label):
    assert decide_outlook({"demand": demand, "pay_spread": spread}) == label


def test_spread_is_unknown_with_few_disclosed_salaries():
    assert spread_level(0.9, disclosed=14) == "unknown"
    assert spread_level(0.9, disclosed=15) == "wide"
    assert spread_level(0.2, disclosed=40) == "narrow"


def test_salary_band_rules():
    normal = choose_salary_band(pay_stats(20))
    assert normal["available"] and normal["confidence"] == "Medium" and normal["note"] is None
    assert normal["source"] == "fetched_postings" and normal["low"] == 80_000
    thin = choose_salary_band(pay_stats(8))
    assert thin["confidence"] == "Low" and "only 8 disclosed salaries" in thin["note"]
    none = choose_salary_band(pay_stats(0))
    assert not none["available"] and none["note"] == "Not enough disclosed pay for a salary band."
    assert choose_salary_band(pay_stats(60, spread=0.6))["confidence"] == "Medium"  # capped by the wide spread


@pytest.mark.parametrize("count, confidence", [(14, "Low"), (15, "Medium"), (50, "High")])
async def test_outlook_confidence_thresholds(count, confidence):
    state = brief_state(disclosed=20)  # both signals known, so only the posting count matters
    state["market_stats"]["fetched_postings"]["pay"]["pay_spread"] = 0.3
    state["postings_analysed"] = count
    assert (await brief_nodes.decide_outlook(state))["outlook"]["confidence"] == confidence


async def test_unknown_signal_caps_the_outlook_at_medium():
    state = brief_state(disclosed=4)
    outlook = (await brief_nodes.decide_outlook(state))["outlook"]
    assert outlook["confidence"] == "Medium"  # 100 postings analysed would be High
    assert outlook["confidence_note"] == "Missing signal: pay spread, so confidence is at most Medium."
