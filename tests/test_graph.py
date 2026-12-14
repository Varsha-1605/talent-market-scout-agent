import asyncio
from types import SimpleNamespace

import httpx
import pytest
from langgraph.types import Command

from talent_scout.analysis import analyse_postings
from talent_scout.brief import write_brief
from talent_scout.fetching import adzuna_client, fetch_postings
from talent_scout.graph import build_graph
from talent_scout.models import (
    ActionPointDraft,
    BatchAnalysis,
    BriefDraft,
    InsightDraft,
    PostingAnalysis,
    RequestCheck,
    SearchPlan,
    SkillGroups,
)
from talent_scout.planning import plan_request

REAL_ASYNC_CLIENT = httpx.AsyncClient
PLAN = SearchPlan(
    title_variants=["Data Analyst"], location="Austin", country_code="us", max_days_old=30, target_postings=100
)


class FakeStructuredModel:
    def __init__(self, schema, request_is_clear: bool):
        self.schema = schema
        self.request_is_clear = request_is_clear

    async def ainvoke(self, messages):
        if self.schema is RequestCheck:
            return RequestCheck(
                is_clear=self.request_is_clear,
                reason="test",
                role="Data Analyst",
                location="Austin",
                country_code="us",
                clarifying_questions=None if self.request_is_clear else ["Which kind of analyst?"],
                location_is_broad_area=False,
            )
        if self.schema is SearchPlan:
            return PLAN
        if self.schema is BatchAnalysis:
            sent = messages[1].content
            return BatchAnalysis(
                postings=[
                    PostingAnalysis(
                        posting_id=str(n), skills=["SQL"], work_mode="remote", seniority="mid", stated_pay=None
                    )
                    for n in range(100)
                    if f'"id": "{n}"' in sent
                ]
            )
        if self.schema is SkillGroups:
            return SkillGroups(groups=[])
        if self.schema is BriefDraft:
            return BriefDraft(
                summary="Demand is steady. Some employers show pay.",
                insights=[InsightDraft(fact_ids=[1], text="Jobs are open across the market.")] * 3,
                action_points=[ActionPointDraft(fact_ids=[1], text="Post the job soon.")],
                outlook_reason="Demand and pay are both moderate.",
            )
        return SimpleNamespace(
            role="Data Analyst", location="Austin", country_code="us", seniority=None, assumptions=[]
        )


class FakeToolCallingModel:
    """Makes no tool call, so the agent searches each planned title itself."""

    def bind_tools(self, tools):
        return self

    async def ainvoke(self, messages):
        return SimpleNamespace(tool_calls=[])


@pytest.fixture
def fake_services(monkeypatch, tmp_path):
    """Set up the fakes; the returned settings let a test change what they answer."""
    settings = SimpleNamespace(request_is_clear=True, jobs=40)

    def adzuna(request):
        if request.url.path.endswith("/histogram"):
            return httpx.Response(200, json={"histogram": {"60000": 10, "90000": 30}})
        results = [
            {
                "id": n,
                "title": "Data Analyst",
                "company": {"display_name": f"Company {n}"},
                "description": "SQL",
                "salary_min": 80_000 + n * 1000,
                "salary_max": 90_000 + n * 1000,
                "created": "2026-12-10T10:00:00Z",
            }
            for n in range(settings.jobs)
        ]
        return httpx.Response(200, json={"count": settings.jobs, "results": results})

    def structured_model(schema, use_fast_model=False):
        return FakeStructuredModel(schema, settings.request_is_clear)

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: REAL_ASYNC_CLIENT(transport=httpx.MockTransport(adzuna)))
    monkeypatch.setattr(adzuna_client, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(adzuna_client, "ADZUNA_SEMAPHORE", asyncio.Semaphore(5))
    monkeypatch.setattr(plan_request, "get_structured_model", structured_model)
    monkeypatch.setattr(fetch_postings, "get_structured_model", structured_model)
    monkeypatch.setattr(analyse_postings, "get_structured_model", structured_model)
    monkeypatch.setattr(write_brief, "get_structured_model", structured_model)
    monkeypatch.setattr(fetch_postings, "get_chat_model", lambda use_fast_model=False: FakeToolCallingModel())
    return settings


CONFIG = {"configurable": {"thread_id": "test"}}
START = {"request": {"role": "Data Analyst", "location": "Austin", "currency": "USD", "use_cache": False}}


async def run_to_plan_pause(graph) -> dict:
    await graph.ainvoke(START, CONFIG)
    return (await graph.aget_state(CONFIG)).interrupts[0].value


async def test_an_approved_plan_ends_in_a_brief(fake_services):
    graph = build_graph()
    pause = await run_to_plan_pause(graph)
    assert pause == {"kind": "plan", "plan": PLAN.model_dump()}

    state = await graph.ainvoke(Command(resume={"approved": True}), CONFIG)

    brief = state["brief"]
    assert brief["fetched_postings"]["count"] == 40
    assert brief["market_wide"]["market_size"] == 40
    assert brief["recommendations"]["job_title"]["title"] == "Data Analyst"
    assert brief["recommendations"]["salary_band"]["status"] == "recommended"
    assert brief["outlook"]["label"] == "Favourable"
    assert state["adzuna_calls_used"] == 2  # one search page and the histogram


async def test_clarifying_answers_lead_on_to_the_plan(fake_services):
    fake_services.request_is_clear = False
    graph = build_graph()
    await graph.ainvoke(START, CONFIG)
    assert (await graph.aget_state(CONFIG)).interrupts[0].value["kind"] == "questions"

    await graph.ainvoke(Command(resume=["data"]), CONFIG)

    assert (await graph.aget_state(CONFIG)).interrupts[0].value["kind"] == "plan"


async def test_a_rejected_plan_stops_the_run_before_any_search(fake_services):
    graph = build_graph()
    await run_to_plan_pause(graph)

    state = await graph.ainvoke(Command(resume={"approved": False}), CONFIG)

    assert state["error"] == "The run was cancelled at the plan review."
    assert "brief" not in state and state["adzuna_calls_used"] == 0


async def test_no_postings_broadens_twice_then_says_why(fake_services):
    fake_services.jobs = 0
    graph = build_graph()
    await run_to_plan_pause(graph)

    state = await graph.ainvoke(Command(resume={"approved": True}), CONFIG)

    assert state["broaden_attempts"] == 2
    assert state["error"].startswith("No relevant postings found for Data Analyst")
