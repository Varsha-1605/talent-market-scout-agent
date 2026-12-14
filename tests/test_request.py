import pytest
from pydantic import ValidationError

from talent_scout.graph import finish_with_error
from talent_scout.models import RequestCheck
from talent_scout.planning import plan_request
from talent_scout.planning.plan_request import add_follow_up_questions, route_after_check, route_after_clarify
from talent_scout.settings import is_supported_country


def test_route_after_check_clear_request_goes_to_plan():
    assert route_after_check({"request_is_clear": True, "country_code": "in"}) == "plan_search"


def test_route_after_check_unclear_request_goes_to_questions():
    assert route_after_check({"request_is_clear": False, "country_code": "us"}) == "ask_clarifying_questions"


def test_route_after_check_unsupported_country_goes_to_error():
    assert route_after_check({"request_is_clear": True, "country_code": "bd"}) == "finish_with_error"


def test_route_after_clarify():
    assert route_after_clarify({"country_code": "us"}) == "plan_search"
    assert route_after_clarify({"country_code": "bd"}) == "finish_with_error"


def make_check(questions, is_clear=False):
    return RequestCheck(
        is_clear=is_clear,
        reason="r",
        role="Engineer",
        location="Texas",
        country_code="us",
        clarifying_questions=questions,
        location_is_broad_area=True,
    )


def test_request_check_accepts_one_to_three_questions():
    assert len(make_check(["Which kind of engineer?"]).clarifying_questions) == 1
    assert len(make_check(["a", "b", "c"]).clarifying_questions) == 3


def test_request_check_rejects_zero_or_more_than_three_questions():
    with pytest.raises(ValidationError):
        make_check([])
    with pytest.raises(ValidationError):
        make_check(None)  # unclear but no questions
    with pytest.raises(ValidationError):
        make_check(["a", "b", "c", "d"])


def test_request_check_clear_request_has_no_questions():
    assert make_check(None, is_clear=True).clarifying_questions is None
    with pytest.raises(ValidationError):
        make_check(["a"], is_clear=True)


def test_follow_up_questions_for_broad_area_and_no_seniority():
    questions = add_follow_up_questions(["Which kind of engineer?"], "Texas", True, None)
    assert len(questions) == 3
    assert "whole of Texas" in questions[1]
    assert "seniority" in questions[2]


def test_follow_up_questions_for_city_with_seniority_given():
    assert add_follow_up_questions(["Which kind of manager?"], "Bangalore", False, "senior") == [
        "Which kind of manager?"
    ]


def test_follow_up_questions_never_more_than_three():
    questions = add_follow_up_questions(["Role?", "Place?"], "Texas", True, None)
    assert questions == ["Role?", "Place?", "Should I search the whole of Texas, or one city in it (which one)?"]


def test_is_supported_country():
    assert is_supported_country("in")
    assert is_supported_country("us")
    assert is_supported_country("GB")
    assert not is_supported_country("bd")
    assert not is_supported_country("")
    assert not is_supported_country(None)


def test_unclear_request_is_asked_before_the_country_check():
    assert (
        plan_request.route_after_check({"request_is_clear": False, "country_code": "ge"}) == "ask_clarifying_questions"
    )
    assert plan_request.route_after_check({"request_is_clear": True, "country_code": "ge"}) == "finish_with_error"


async def test_error_for_an_unsupported_country_lists_the_supported_ones():
    result = await finish_with_error({"country_code": "bd", "location": "Dhaka"})
    assert "'Dhaka'" in result["error"] and "India (in)" in result["error"]


async def test_error_repeats_what_adzuna_said():
    result = await finish_with_error({"country_code": "in", "fetch_errors": ["HTTP 401"]})
    assert result["error"].endswith("Adzuna said: HTTP 401")


async def test_an_error_already_set_is_kept():
    assert await finish_with_error({"error": "cancelled", "country_code": "bd"}) == {}
