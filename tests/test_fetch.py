"""Fetching postings: the call budget, keeping the newest, and when to broaden the search."""

from types import SimpleNamespace

import pytest

from talent_scout import nodes
from talent_scout.models import SearchPlan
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


class FixedModel:
    """Stands in for both model calls made while fetching: the tool calls and the revised plan."""

    def __init__(self, reply):
        self.reply = reply

    def bind_tools(self, tools):
        return self

    async def ainvoke(self, messages):
        return self.reply


class FakeSearch:
    """Stands in for the search_jobs tool: records each call and answers with the given report."""

    def __init__(self, reports: dict):
        self.reports = reports
        self.calls: list[dict] = []

    async def ainvoke(self, args: dict) -> dict:
        self.calls.append(args)
        report = self.reports.get(args["what"], {})
        empty = {"what": args["what"], "count": None, "postings": [], "calls": 1, "cache_hits": 0, "retries": 0}
        return empty | {"errors": []} | report


PLAN = {
    "title_variants": ["Data Analyst", "BI Analyst"],
    "location": "Pune",
    "country_code": "in",
    "max_days_old": 30,
    "target_postings": 100,
}


def search_call(what: str, **changes) -> dict:
    args = {"what": what, "where": "Pune", "country": "in", "max_days_old": 30, "pages": 1} | changes
    return {"name": "search_jobs", "args": args}


def found(title: str, number: int) -> dict:
    return {"id": str(number), "title": title, "company": f"C{number}", "location": "Pune", "description": title}


async def fetch_with(monkeypatch, tool_calls: list[dict], reports: dict, state: dict | None = None):
    search = FakeSearch(reports)
    monkeypatch.setattr(nodes, "get_chat_model", lambda: FixedModel(SimpleNamespace(tool_calls=tool_calls)))
    monkeypatch.setattr(nodes, "search_jobs", search)
    start = {"search_plan": PLAN, "request": {"use_cache": False}, "location": "Pune"}
    return await nodes.fetch_postings(start | (state or {})), search


async def test_fetch_keeps_relevant_postings_and_counts_the_calls(monkeypatch):
    reports = {"Data Analyst": {"count": 70, "postings": [found("Data Analyst", 1), found("Chef", 2)]}}
    update, search = await fetch_with(monkeypatch, [search_call("Data Analyst")], reports)
    assert [p["id"] for p in update["postings"]] == ["1"]
    assert (update["market_size"], update["adzuna_calls_used"]) == (70, 1)
    assert search.calls[0]["use_cache"] is False and search.calls[0]["max_calls"] == 1


async def test_fetch_searches_each_title_itself_when_the_model_makes_no_call(monkeypatch):
    update, search = await fetch_with(monkeypatch, [], {})
    assert [call["what"] for call in search.calls] == ["Data Analyst", "BI Analyst"]
    assert any("made no search_jobs call" in note for note in update["notes"])


async def test_broadening_keeps_country_target_and_first_location(monkeypatch):
    revised = SearchPlan(**(PLAN | {"country_code": "us", "target_postings": 10, "location": "Mumbai"}))
    revised.max_days_old = 90
    monkeypatch.setattr(nodes, "get_structured_model", lambda schema: FixedModel(revised))
    update = await nodes.broaden_search({"search_plan": PLAN, "postings": []})
    assert update["search_plan"] == PLAN | {"max_days_old": 90}
    assert update["broaden_attempts"] == 1


async def test_another_titles_count_is_not_shown_for_the_main_title(monkeypatch):
    reports = {
        "Data Analyst": {"errors": ["HTTP 500"]},
        "BI Analyst": {"count": 12, "postings": [found("BI Analyst", 1)]},
    }
    calls = [search_call("Data Analyst"), search_call("BI Analyst")]
    update, _ = await fetch_with(monkeypatch, calls, reports, {"market_size": 70})
    assert update["market_size"] is None
    assert any("no market-wide count for 'Data Analyst'" in note for note in update["notes"])


async def test_the_main_titles_count_is_found_however_the_model_wrote_it(monkeypatch):
    update, _ = await fetch_with(monkeypatch, [search_call("data analyst")], {"data analyst": {"count": 70}})
    assert update["market_size"] == 70


async def test_searches_stay_within_the_plan(monkeypatch):
    call = search_call("Data Analyst", where="Mumbai", country="us", max_days_old=90)
    update, search = await fetch_with(monkeypatch, [call], {})
    assert {key: search.calls[0][key] for key in ("where", "country", "max_days_old")} == {
        "where": "Pune",
        "country": "in",
        "max_days_old": 30,
    }
    assert sum("the plan's" in note for note in update["notes"]) == 3


async def test_no_note_when_the_model_follows_the_plan(monkeypatch):
    update, _ = await fetch_with(monkeypatch, [search_call("Data Analyst", where="pune", country="IN")], {})
    assert not [note for note in update["notes"] if "the plan's" in note]
