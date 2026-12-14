"""API tests: memory mode, with a small fake graph that has both real pauses (no LLM, no Adzuna)."""

import asyncio
import time
from contextlib import asynccontextmanager
from functools import partial
from itertools import pairwise

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.store.memory import InMemoryStore
from langgraph.types import interrupt

from talent_scout.nodes import load_preferences
from talent_scout.state import AgentState
from talent_scout.web import app as web_app
from talent_scout.web import runs as web_runs
from talent_scout.web.app import create_app
from talent_scout.web.rate_limit import RunLimiter

PLAN = {
    "title_variants": ["Data Engineer"],
    "location": "Pune",
    "country_code": "in",
    "max_days_old": 30,
    "target_postings": 500,
}


async def check_request(state: dict) -> dict:
    if state["request"]["role"] == "Boom":
        raise RuntimeError("the model failed")
    if state["request"]["role"] == "Hang":
        await asyncio.sleep(3600)
    return {}


async def ask_clarifying_questions(state: dict) -> dict:
    return {"clarifying_answers": interrupt({"kind": "questions", "questions": ["Which kind of engineer?"]})}


async def review_plan(state: dict) -> dict:
    review = interrupt({"kind": "plan", "plan": PLAN})
    return {} if review["approved"] else {"error": "The run was cancelled at the plan review."}


async def write_brief(state: dict) -> dict:
    if state.get("error"):
        return {}
    return {"brief": {"role": "Data Engineer", "answers": state["clarifying_answers"], "request": state["request"]}}


def fake_graph(checkpointer, store):
    graph = StateGraph(AgentState)
    nodes = [load_preferences, check_request, ask_clarifying_questions, review_plan, write_brief]
    for node in nodes:
        graph.add_node(node.__name__, node)
    names = [START] + [node.__name__ for node in nodes] + [END]
    for before, after in pairwise(names):
        graph.add_edge(before, after)
    return graph.compile(checkpointer=checkpointer, store=store)


def shared_storage():
    """One checkpointer and store that several apps can open, like a database across server restarts."""
    checkpointer, store = MemorySaver(), InMemoryStore()

    @asynccontextmanager
    async def storage():
        yield checkpointer, store, "memory"

    return storage


def make_client(storage=None, **limits) -> TestClient:
    return TestClient(create_app(storage or shared_storage(), fake_graph, partial(RunLimiter, **limits)))


def start(client, role="Data Engineer", location="Pune", user="ana"):
    return client.post(f"/api/runs?user_id={user}", json={"role": role, "location": location})


def wait_for_status(client, thread_id: str, expected: str) -> dict:
    for _ in range(200):
        report = client.get(f"/api/runs/{thread_id}").json()
        if report["status"] != "running":
            break
        time.sleep(0.01)
    assert report["status"] == expected, report
    return report


def test_full_run_with_both_pauses_and_downloads(monkeypatch):
    monkeypatch.setattr(web_app, "write_brief_markdown", lambda brief: f"# {brief['role']}\n")
    with make_client() as client:
        response = start(client)
        assert response.status_code == 202
        url = f"/api/runs/{response.json()['thread_id']}"
        thread_id = response.json()["thread_id"]

        report = wait_for_status(client, thread_id, "waiting_for_answers")
        assert report["questions"] == ["Which kind of engineer?"]
        assert report["steps_done"] == ["load_preferences", "check_request"]
        assert client.post(f"{url}/plan", json={"approved": True}).status_code == 409  # not at that pause
        assert client.get(f"{url}/brief.json").status_code == 409

        assert client.post(f"{url}/answers", json={"answers": ["software"]}).status_code == 202
        report = wait_for_status(client, thread_id, "waiting_for_plan")
        assert report["plan"] == PLAN

        sent = client.post(f"{url}/plan", json={"approved": True, "edits": {"days": "60", "target": "abc"}}).json()
        assert sent["accepted"] == ["max_days_old: 30 -> 60"] and len(sent["rejected"]) == 1
        report = wait_for_status(client, thread_id, "done")
        assert report["steps_done"][-1] == "write_brief"

        brief = client.get(f"{url}/brief.json")
        assert brief.json()["answers"] == ["software"] and "attachment" in brief.headers["content-disposition"]
        markdown = client.get(f"{url}/brief.md")
        assert markdown.text == "# Data Engineer\n" and markdown.headers["content-type"].startswith("text/markdown")
        assert client.post(f"{url}/answers", json={"answers": ["again"]}).status_code == 409


def test_cancelled_and_failed_runs_report_an_error():
    with make_client() as client:
        thread_id = start(client).json()["thread_id"]
        wait_for_status(client, thread_id, "waiting_for_answers")
        client.post(f"/api/runs/{thread_id}/answers", json={"answers": []})
        wait_for_status(client, thread_id, "waiting_for_plan")
        client.post(f"/api/runs/{thread_id}/plan", json={"approved": False})
        assert "cancelled" in wait_for_status(client, thread_id, "error")["error"]

        failed = start(client, role="Boom").json()["thread_id"]
        assert "RuntimeError" in wait_for_status(client, failed, "error")["error"]
        assert client.get("/api/health").json() == {"status": "ok", "storage": "memory"}


def test_the_page_and_its_files_are_served():
    with make_client() as client:
        page = client.get("/")
        assert "/static/app.js" in page.text and "/static/style.css" in page.text
        assert client.get("/static/app.js").status_code == 200
        assert client.get("/static/style.css").status_code == 200


def test_unknown_id_is_404():
    with make_client() as client:
        assert client.get("/api/runs/nothing").status_code == 404
        assert client.get("/api/runs/nothing/brief.md").status_code == 404
        assert client.post("/api/runs/nothing/answers", json={"answers": ["x"]}).status_code == 404


def test_sixth_run_from_one_ip_is_refused():
    with make_client() as client:
        for _ in range(5):
            assert start(client).status_code == 202
        refused = start(client)
        assert refused.status_code == 429 and "5 runs a day" in refused.json()["detail"]


def test_total_daily_limit_and_invalid_requests_do_not_count():
    with make_client(per_ip=10, in_total=1) as client:
        assert start(client, role="").status_code == 422
        assert start(client, location=None).status_code == 422
        assert start(client).status_code == 202
        assert "daily limit of 1 runs" in start(client).json()["detail"]


def test_preferences_save_load_and_fill_the_location():
    with make_client() as client:
        saved = client.put("/api/preferences?user_id=ana", json={"currency": "USD", "location": "Pune"})
        assert saved.json() == {"currency": "USD", "location": "Pune"}
        client.put("/api/preferences?user_id=ana", json={"currency": None})  # removes only the currency
        assert client.get("/api/preferences?user_id=ana").json() == {"location": "Pune"}
        assert client.get("/api/preferences?user_id=someone-else").json() == {}
        assert client.put("/api/preferences?user_id=ana", json={"currency": "XYZ"}).status_code == 422
        assert client.get("/api/preferences?user_id=a.b").status_code == 422
        assert start(client, location=None).status_code == 202


def test_a_paused_run_is_still_there_after_a_restart():
    storage = shared_storage()
    with make_client(storage) as client:
        thread_id = start(client).json()["thread_id"]
        wait_for_status(client, thread_id, "waiting_for_answers")
    with make_client(storage) as restarted:
        report = restarted.get(f"/api/runs/{thread_id}").json()
        assert report["status"] == "waiting_for_answers" and report["questions"] == ["Which kind of engineer?"]


def test_a_run_cut_off_mid_step_says_so():
    storage = shared_storage()
    with make_client(storage) as client:
        thread_id = start(client, role="Hang").json()["thread_id"]
        time.sleep(0.2)
        assert client.get(f"/api/runs/{thread_id}").json()["status"] == "running"
    with make_client(storage) as restarted:
        report = restarted.get(f"/api/runs/{thread_id}").json()
        assert report["status"] == "interrupted" and "start a new run" in report["error"]


def test_a_finished_run_is_forgotten_after_a_while_but_a_paused_one_is_not(monkeypatch):
    with make_client() as client:
        paused = start(client).json()["thread_id"]
        wait_for_status(client, paused, "waiting_for_answers")
        finished = start(client, role="Boom").json()["thread_id"]
        wait_for_status(client, finished, "error")

        monkeypatch.setattr(web_runs, "FINISHED_RUN_KEPT_SECONDS", 0)
        wait_for_status(client, start(client).json()["thread_id"], "waiting_for_answers")

        assert client.get(f"/api/runs/{finished}").status_code == 404
        assert client.get(f"/api/runs/{paused}").json()["status"] == "waiting_for_answers"
