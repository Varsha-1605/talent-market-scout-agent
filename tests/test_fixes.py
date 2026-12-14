"""Unit tests for the fixes made before step 10."""

import argparse
import re

import pytest
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from test_brief import brief_state, draft

import run_agent
from talent_scout import brief_nodes, nodes
from talent_scout.brief_facts import (
    build_facts,
    data_limits,
    recommend_job_title,
    recommend_lead_skills,
    recommend_salary_band,
)
from talent_scout.brief_markdown import recommendations_markdown, write_brief_markdown
from talent_scout.market_stats import compute_salary_stats
from talent_scout.salary import normalise_salary
from talent_scout.scoring import choose_salary_band
from talent_scout.state import AgentState
from talent_scout.wording import count_of, singular_basis


@pytest.mark.parametrize("target, count, route", [(10, 10, "enough"), (10, 9, "broaden"), (500, 29, "broaden")])
def test_enough_postings_follows_a_small_target(target, count, route):
    state = {"postings": [{}] * count, "search_plan": {"target_postings": target}}
    assert nodes.route_after_fetch(state) == route


def test_no_broadening_when_only_the_histogram_call_is_left():
    state = {"postings": [{}] * 5, "adzuna_calls_used": nodes.MAX_ADZUNA_CALLS_PER_RUN - 1}
    assert nodes.route_after_fetch(state) == "continue_with_few"


def test_unclear_request_is_asked_before_the_country_check():
    assert nodes.route_after_check({"request_is_clear": False, "country_code": "ge"}) == "ask_clarifying_questions"
    assert nodes.route_after_check({"request_is_clear": True, "country_code": "ge"}) == "finish_with_error"


async def test_histogram_is_fetched_for_the_final_area(monkeypatch):
    asked = []

    async def fake_histogram(what, where, country, use_cache):
        asked.append((what, where, country))
        return {"histogram": {"100": 3}, "calls": 1, "cache_hits": 0, "retries": 0, "errors": []}

    monkeypatch.setattr(nodes, "fetch_salary_histogram", fake_histogram)
    state = {
        "request": {},
        "location": "Shimla",
        "data_area": "Himachal Pradesh",
        "search_plan": {"country_code": "in", "location": "Himachal Pradesh", "title_variants": ["Physiotherapist"]},
        "postings": [],
        "adzuna_calls_used": 4,
    }
    update = await nodes.compute_market_stats(state)
    assert asked == [("Physiotherapist", "Himachal Pradesh", "in")]
    assert update["adzuna_calls_used"] == 5
    assert update["market_stats"]["adzuna_market"]["salary_histogram"]["total_jobs"] == 3


class FakeModel:
    async def ainvoke(self, messages):
        return draft("There are 198 open jobs. Pay is shown by few.")


@pytest.mark.parametrize(
    "count, attempts, note",
    [
        (14, 2, "Only 14 postings found after 2 broader searches; treat findings as directional."),
        (1, 0, "Only 1 posting found; treat findings as directional."),
        (100, 2, None),
    ],
)
async def test_brief_says_when_there_were_too_few_postings(monkeypatch, count, attempts, note):
    monkeypatch.setattr(brief_nodes, "get_structured_model", lambda schema: FakeModel())
    state = brief_state(disclosed=0)
    state |= {
        "postings": state["postings"][:count],
        "broaden_attempts": attempts,
        "request": {"location": "Bangalore", "use_cache": True},
        "location": "Bangalore",
        "currency": "INR",
        "currency_source": "country default",
        "run_started_at": 0.0,
        "outlook": {"label": "Competitive", "confidence": "High", "postings": count, "signals": [], "rule": "r"},
    }
    state["market_stats"]["exchange_rate"] = {"source": "same currency"}
    state["market_stats"]["fetched_postings"]["recency"] |= {"share_last_7_days": 0.0, "share_last_30_days": 0.0}
    brief = (await brief_nodes.write_brief(state))["brief"]
    assert brief["few_postings_note"] == note
    assert (f"> **Note:** {note}" in write_brief_markdown(brief)) == bool(note)


async def test_low_confidence_outlook_says_so(monkeypatch):
    monkeypatch.setattr(brief_nodes, "get_structured_model", lambda schema: FakeModel())
    state = brief_state(disclosed=0)
    state |= {"postings": state["postings"][:8], "postings_analysed": 8}
    state["market_stats"]["adzuna_market"]["market_size"] = 20
    state["market_stats"]["fetched_postings"]["pay"]["pay_spread"] = None
    state |= await brief_nodes.decide_outlook(state)
    assert (state["outlook"]["label"], state["outlook"]["confidence"]) == ("Favourable", "Low")
    state |= {
        "request": {"location": "Bangalore"},
        "location": "Bangalore",
        "currency": "INR",
        "currency_source": "country default",
        "run_started_at": 0.0,
    }
    state["market_stats"]["exchange_rate"] = {"source": "same currency"}
    state["market_stats"]["fetched_postings"]["recency"] |= {"share_last_7_days": 0.0, "share_last_30_days": 0.0}
    brief = (await brief_nodes.write_brief(state))["brief"]
    reason = "Favourable (Low confidence): only 8 postings and 20 open jobs, so this is directional only."
    assert brief["outlook"]["reason"] == reason
    assert "*Confidence: Low · 8 postings analysed*" in write_brief_markdown(brief)


@pytest.mark.parametrize("count, confidence", [(14, "Low"), (15, "Medium"), (50, "High")])
async def test_outlook_confidence_thresholds(count, confidence):
    state = brief_state(disclosed=20)  # both signals known, so only the posting count matters
    state["market_stats"]["fetched_postings"]["pay"]["pay_spread"] = 0.3
    state["postings_analysed"] = count
    assert (await brief_nodes.decide_outlook(state))["outlook"]["confidence"] == confidence


@pytest.mark.parametrize(
    "salaries, sentence",
    [
        ([(1_800_000, 2_600_000)], "1 posting discloses pay: ₹18–26 lakh a year."),
        ([(2_200_000, None)], "1 posting discloses pay: ₹22 lakh a year."),
        ([(1_800_000, 2_600_000), (1_200_000, 1_200_000)], "2 postings disclose pay: ₹18–26 lakh and ₹12 lakh a year."),
    ],
)
def test_one_or_two_disclosing_postings_show_their_own_pay(salaries, sentence):
    postings = [{"salary_min": low, "salary_max": high} for low, high in salaries]
    state = brief_state(disclosed=0)
    pay = compute_salary_stats([normalise_salary(posting, "INR", 1.0) for posting in postings])
    state["market_stats"]["fetched_postings"]["pay"] = pay

    band = recommend_salary_band(state)
    assert (band["status"], band["confidence"], band["median"]) == ("advertised", "Low", None)
    assert next(fact for fact in build_facts(state) if fact["topic"] == "pay")["statement"] == sentence
    markdown = "\n".join(
        recommendations_markdown(
            {
                "job_title": recommend_job_title(state),
                "salary_band": band,
                "lead_skills": recommend_lead_skills(state),
                "action_points": [],
            }
        )
    )
    assert sentence in markdown and "middle 50%" not in markdown
    assert band["display"] == sentence  # the web page shows this text


def test_three_disclosing_postings_give_a_band():
    salaries = [
        normalise_salary({"salary_min": amount, "salary_max": amount}, "INR", 1.0) for amount in (1e6, 2e6, 3e6)
    ]
    pay = compute_salary_stats(salaries)
    assert pay["advertised_ranges"] == [] and choose_salary_band(pay)["median"] == 2e6


def test_singular_wording():
    assert (count_of(1, "job"), count_of(1234, "posting")) == ("1 job", "1,234 postings")
    assert singular_basis("postings that disclose pay") == "posting that discloses pay"
    state = brief_state(disclosed=1)
    state |= {"postings_analysed": 1, "postings_with_skills": 1, "skill_counts": [], "work_mode_shares": {}}
    state["market_stats"]["fetched_postings"] |= {"count": 1}
    state["market_stats"]["fetched_postings"]["pay"] |= {"postings": 1, "excluded_predicted": 1}
    state["market_stats"]["adzuna_market"] = {
        "market_size": 1,
        "salary_histogram": {"buckets": [{"from": 1, "jobs": 1}], "total_jobs": 1},
    }
    text = " ".join([fact["statement"] for fact in build_facts(state)] + data_limits(state))
    assert not re.search(r"(?<![\d,.])1 (\w+ )?(jobs|postings|days)\b", text), text


async def test_resuming_a_run_cut_off_mid_step(capsys):
    async def stops(state):
        raise RuntimeError("stopped")

    builder = StateGraph(AgentState)
    builder.add_node("fetch_postings", stops)
    builder.add_edge(START, "fetch_postings")
    builder.add_edge("fetch_postings", END)
    graph = builder.compile(checkpointer=MemorySaver())
    with pytest.raises(RuntimeError):
        await graph.ainvoke({"role": "Nurse"}, {"configurable": {"thread_id": "cut"}})

    with pytest.raises(SystemExit) as stopped:
        await run_agent.run(argparse.Namespace(thread_id="cut"), graph, store=None)
    assert stopped.value.code == "This run was interrupted mid-step; please start a new run."
