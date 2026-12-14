"""Applying and describing the user's edits at the plan pause."""

from conftest import TEXAS_PLAN

from talent_scout.nodes import (
    route_after_review,
)
from talent_scout.plan_edits import apply_plan_edits, describe_plan_changes

PLAN = {
    "title_variants": ["Data Analyst", "Business Analyst"],
    "location": "Bangalore",
    "country_code": "in",
    "max_days_old": 30,
    "target_postings": 500,
}


def test_no_edits_keeps_plan():
    new_plan, accepted, rejected = apply_plan_edits(PLAN, {})
    assert new_plan == PLAN
    assert accepted == [] and rejected == []


def test_valid_edits_are_applied_and_recorded():
    new_plan, accepted, rejected = apply_plan_edits(PLAN, {"days": "60", "titles": "Data Analyst; BI Analyst"})
    assert new_plan["max_days_old"] == 60
    assert new_plan["title_variants"] == ["Data Analyst", "BI Analyst"]
    assert accepted == [
        "max_days_old: 30 -> 60",
        "title_variants: ['Data Analyst', 'Business Analyst'] -> ['Data Analyst', 'BI Analyst']",
    ]
    assert rejected == []


def test_invalid_values_are_rejected_and_plan_unchanged():
    new_plan, accepted, rejected = apply_plan_edits(PLAN, {"days": "abc", "target": "5000", "titles": ""})
    assert new_plan == PLAN
    assert accepted == []
    assert len(rejected) == 3


def test_unknown_key_and_unsupported_country_are_rejected():
    new_plan, accepted, rejected = apply_plan_edits(PLAN, {"salary": "high", "country": "bd"})
    assert new_plan == PLAN
    assert "unknown field" in rejected[0]
    assert "does not cover" in rejected[1]


def test_valid_edit_kept_when_another_is_rejected():
    new_plan, accepted, rejected = apply_plan_edits(PLAN, {"days": "abc", "location": "Mumbai"})
    assert new_plan["location"] == "Mumbai"
    assert new_plan["max_days_old"] == 30
    assert len(accepted) == 1 and len(rejected) == 1


def test_route_after_review():
    assert route_after_review({}) == "fetch_postings"
    assert route_after_review({"error": "cancelled"}) == "finish_with_error"


def test_plan_edits_in_plain_words():
    edited = TEXAS_PLAN | {
        "title_variants": ["Software Engineer", "Software Developer"],
        "max_days_old": 15,
        "target_postings": 50,
    }
    assert " · ".join(describe_plan_changes(TEXAS_PLAN, edited)) == (
        "Removed title: Systems Engineer · Date range: 30 → 15 days · Target: 500 → 50"
    )
    assert describe_plan_changes(TEXAS_PLAN, TEXAS_PLAN) == []
    assert describe_plan_changes(TEXAS_PLAN, TEXAS_PLAN | {"location": ""}) == ["Location: Texas → whole country"]
