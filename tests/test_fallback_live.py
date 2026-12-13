"""Live check of retry and fallback in get_structured_model (real OpenAI calls).

The main model name is replaced, for this test only, by one that doesn't exist. The chain should
retry it, then fall back to the fast model and still return a valid RequestCheck.

Skipped by default. Run with:
    RUN_LIVE_TESTS=1 uv run pytest tests/test_fallback_live.py -v -s
"""

import os

import pytest
from langchain_core.tracers.context import collect_runs

from talent_scout import llm
from talent_scout.nodes import check_request
from talent_scout.settings import FAST_MODEL_NAME

pytestmark = pytest.mark.skipif(os.getenv("RUN_LIVE_TESTS") != "1", reason="live test: set RUN_LIVE_TESTS=1")

WRONG_MODEL_NAME = "gpt-model-that-does-not-exist"
REQUEST = {"request": {"role": "Data Analyst", "location": "Bangalore"}}


def model_calls(runs) -> list[tuple[str, bool]]:
    """Every chat-model call inside the collected runs: (model name, succeeded)."""
    calls = []
    pending = list(runs)
    while pending:
        run = pending.pop()
        pending.extend(run.child_runs)
        if run.run_type == "llm":
            params = (run.extra or {}).get("invocation_params", {})
            calls.append((params.get("model_name") or params.get("model"), run.error is None))
    return calls


async def test_wrong_main_model_falls_back(monkeypatch):
    monkeypatch.setattr(llm, "MAIN_MODEL_NAME", WRONG_MODEL_NAME)
    with collect_runs() as collector:
        result = await check_request(REQUEST)
    calls = model_calls(collector.traced_runs)
    print(f"\nModel calls: {calls}")
    print(f"Result: clear={result['request_is_clear']} | {result['notes'][0]}")

    assert result["request_is_clear"] is True and result["country_code"] == "in"
    wrong_calls = [ok for name, ok in calls if name == WRONG_MODEL_NAME]
    assert len(wrong_calls) == 3 and not any(wrong_calls)  # 3 attempts, all failed
    assert (FAST_MODEL_NAME, True) in calls  # the fallback model answered


async def test_correct_model_names_work_normally():
    with collect_runs() as collector:
        result = await check_request(REQUEST)
    calls = model_calls(collector.traced_runs)
    print(f"\nModel calls: {calls}")
    assert result["request_is_clear"] is True and result["country_code"] == "in"
    assert calls == [(llm.MAIN_MODEL_NAME, True)]  # main model answered first time, no fallback
