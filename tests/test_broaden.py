"""Step 4 unit tests: the enough-postings decision after each fetch."""

from talent_scout.nodes import MAX_ADZUNA_CALLS_PER_RUN, route_after_fetch


def state(postings: int, attempts: int = 0, calls_used: int = 5, errors: list[str] | None = None) -> dict:
    return {
        "postings": [{"id": str(n)} for n in range(postings)],
        "broaden_attempts": attempts,
        "adzuna_calls_used": calls_used,
        "fetch_errors": errors or [],
    }


def test_enough_postings():
    assert route_after_fetch(state(30)) == "enough"
    assert route_after_fetch(state(500, attempts=2)) == "enough"


def test_too_few_broadens_while_attempts_left():
    assert route_after_fetch(state(10, attempts=0)) == "broaden"
    assert route_after_fetch(state(0, attempts=1)) == "broaden"


def test_too_few_after_two_attempts_continues():
    assert route_after_fetch(state(10, attempts=2)) == "continue_with_few"


def test_too_few_with_budget_used_up_continues_without_broadening():
    assert route_after_fetch(state(10, attempts=0, calls_used=MAX_ADZUNA_CALLS_PER_RUN)) == "continue_with_few"


def test_no_postings_and_nothing_left_fails():
    assert route_after_fetch(state(0, attempts=2)) == "fail"
    assert route_after_fetch(state(0, attempts=0, calls_used=MAX_ADZUNA_CALLS_PER_RUN)) == "fail"


def test_no_postings_with_adzuna_errors_fails_at_once():
    assert route_after_fetch(state(0, attempts=0, errors=["Adzuna refused the request (HTTP 401)"])) == "fail"


def test_some_postings_with_errors_still_go_on():
    assert route_after_fetch(state(40, errors=["one page failed"])) == "enough"
