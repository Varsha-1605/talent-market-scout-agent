"""Fetching postings: the call budget, keeping the newest, and when to broaden the search."""

import pytest

from talent_scout import nodes
from talent_scout.nodes import (
    keep_most_recent,
    route_after_fetch,
    share_out_budget,
)
from talent_scout.settings import MAX_ADZUNA_CALLS_PER_RUN


def fetch_state(postings: int, attempts: int = 0, calls_used: int = 5, errors: list[str] | None = None) -> dict:
    return {
        "postings": [{"id": str(n)} for n in range(postings)],
        "broaden_attempts": attempts,
        "adzuna_calls_used": calls_used,
        "fetch_errors": errors or [],
    }


def test_enough_postings():
    assert route_after_fetch(fetch_state(30)) == "enough"
    assert route_after_fetch(fetch_state(500, attempts=2)) == "enough"


def test_too_few_broadens_while_attempts_left():
    assert route_after_fetch(fetch_state(10, attempts=0)) == "broaden"
    assert route_after_fetch(fetch_state(0, attempts=1)) == "broaden"


def test_too_few_after_two_attempts_continues():
    assert route_after_fetch(fetch_state(10, attempts=2)) == "continue_with_few"


def test_too_few_with_budget_used_up_continues_without_broadening():
    assert route_after_fetch(fetch_state(10, attempts=0, calls_used=MAX_ADZUNA_CALLS_PER_RUN)) == "continue_with_few"


def test_no_postings_and_nothing_left_fails():
    assert route_after_fetch(fetch_state(0, attempts=2)) == "fail"
    assert route_after_fetch(fetch_state(0, attempts=0, calls_used=MAX_ADZUNA_CALLS_PER_RUN)) == "fail"


def test_no_postings_with_adzuna_errors_fails_at_once():
    assert route_after_fetch(fetch_state(0, attempts=0, errors=["Adzuna refused the request (HTTP 401)"])) == "fail"


def test_some_postings_with_errors_still_go_on():
    assert route_after_fetch(fetch_state(40, errors=["one page failed"])) == "enough"


@pytest.mark.parametrize("target, count, route", [(10, 10, "enough"), (10, 9, "broaden"), (500, 29, "broaden")])
def test_enough_postings_follows_a_small_target(target, count, route):
    state = {"postings": [{}] * count, "search_plan": {"target_postings": target}}
    assert nodes.route_after_fetch(state) == route


def test_no_broadening_when_only_the_histogram_call_is_left():
    state = {"postings": [{}] * 5, "adzuna_calls_used": nodes.MAX_ADZUNA_CALLS_PER_RUN - 1}
    assert nodes.route_after_fetch(state) == "continue_with_few"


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
