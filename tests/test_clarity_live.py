import os

import pytest

from talent_scout.planning.plan_request import check_request

# Real OpenAI calls. Run with: RUN_LIVE_TESTS=1 uv run pytest tests/test_clarity_live.py -v
pytestmark = pytest.mark.skipif(os.getenv("RUN_LIVE_TESTS") != "1", reason="live test: set RUN_LIVE_TESTS=1")

CASES = [
    ("Nurse", "London", True),
    ("Data Analyst", "Bangalore", True),
    ("Accountant", "Mumbai", True),
    ("Electrician", "Texas", True),
    ("Engineer", "Texas", False),
    ("Manager", "Bangalore", False),
    ("Analyst", "London", False),
]


@pytest.mark.parametrize("role, location, expected_clear", CASES)
async def test_clarity_check(role, location, expected_clear):
    result = await check_request({"request": {"role": role, "location": location}})
    print(f"\n{role}, {location}: clear={result['request_is_clear']} | {result['notes'][0]}")
    for question in result["clarifying_questions"]:
        print(f"   Q: {question}")
    for assumption in result["assumptions"]:
        print(f"   Assumption: {assumption}")
    assert result["request_is_clear"] is expected_clear
    assert len(result["clarifying_questions"]) <= 3
