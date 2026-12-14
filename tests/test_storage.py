import pytest
from langgraph.store.memory import InMemoryStore

from talent_scout.analysis import analyse_postings
from talent_scout.database import get_preferences, save_preferences
from talent_scout.planning import plan_request


async def test_save_merge_and_remove_preferences():
    store = InMemoryStore()
    assert await get_preferences(store, "ana") == {}
    await save_preferences(store, "ana", {"currency": "USD"})
    await save_preferences(store, "ana", {"seniority": "mid-level"})
    assert await get_preferences(store, "ana") == {"currency": "USD", "seniority": "mid-level"}
    await save_preferences(store, "ana", {"currency": ""})  # empty value removes it
    assert await get_preferences(store, "ana") == {"seniority": "mid-level"}
    assert await get_preferences(store, "someone-else") == {}  # preferences are per user
    with pytest.raises(ValueError):
        await save_preferences(store, "ana", {"colour": "blue"})


async def test_load_preferences_fills_a_missing_seniority():
    store = InMemoryStore()
    await save_preferences(store, "ana", {"seniority": "mid-level", "currency": "USD"})
    update = await plan_request.load_preferences(
        {"request": {"role": "Engineer", "location": "Texas"}, "user_id": "ana"}, store=store
    )
    assert update["preferences"] == {"seniority": "mid-level", "currency": "USD"}
    assert update["request"]["seniority"] == "mid-level"
    asked = await plan_request.load_preferences(
        {"request": {"role": "Engineer", "location": "Texas", "seniority": "senior"}, "user_id": "ana"}, store=store
    )
    assert asked["request"]["seniority"] == "senior"  # the request wins over the preference


async def test_load_preferences_without_a_store():
    update = await plan_request.load_preferences({"request": {"role": "Nurse", "location": "London"}, "user_id": "cli"})
    assert update["preferences"] == {} and update["notes"] == []


@pytest.mark.parametrize(
    "request_currency, saved, expected",
    [
        ("INR", {"currency": "USD"}, ("INR", "request")),
        (None, {"currency": "USD"}, ("USD", "saved preference")),
        (None, {}, ("INR", "country default")),
    ],
)
async def test_currency_order(monkeypatch, request_currency, saved, expected):
    async def fake_rate(from_currency, to_currency):
        return {"from": from_currency, "to": to_currency, "rate": 1.0, "source": "test", "date": "2026-12-11"}

    async def fake_histogram(what, where, country, use_cache):
        return {"histogram": None, "calls": 0, "cache_hits": 0, "retries": 0, "errors": []}

    monkeypatch.setattr(analyse_postings, "get_rate", fake_rate)
    monkeypatch.setattr(analyse_postings, "fetch_salary_histogram", fake_histogram)
    state = {
        "request": {"currency": request_currency},
        "preferences": saved,
        "search_plan": {"country_code": "in", "location": "Bangalore", "title_variants": ["Data Analyst"]},
        "postings": [],
    }
    update = await analyse_postings.compute_market_stats(state)
    assert (update["currency"], update["currency_source"]) == expected
