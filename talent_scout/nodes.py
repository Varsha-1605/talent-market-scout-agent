"""Graph nodes. Each takes the state and returns only the fields it changes."""

import asyncio
import json

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.types import interrupt

from talent_scout import prompts
from talent_scout.llm import get_chat_model, get_structured_model
from talent_scout.models import ClarifiedRequest, PlanReview, RequestCheck, SearchPlan
from talent_scout.plan_edits import apply_plan_edits
from talent_scout.postings import clean_posting
from talent_scout.settings import ADZUNA_COUNTRIES, is_supported_country, supported_countries_text
from talent_scout.tools import search_jobs


def describe_request(request: dict) -> str:
    """The hiring request as short text for the prompts."""
    lines = [f"Role: {request['role']}", f"Location: {request['location']}"]
    for field in ("seniority", "work_mode", "currency"):
        if request.get(field):
            lines.append(f"{field.replace('_', ' ').capitalize()}: {request[field]}")
    return "\n".join(lines)


async def load_preferences(state: dict) -> dict:
    """Load the user's saved preferences (empty until the Store is added in step 9)."""
    return {"preferences": {}, "adzuna_calls_used": 0}


MAX_CLARIFYING_QUESTIONS = 3


def add_follow_up_questions(
    questions: list[str], location: str, location_is_broad_area: bool, seniority: str | None
) -> list[str]:
    """Add the standard follow-up questions to an unclear request's questions, up to 3 in total.

    The LLM asks about what made the request unclear; these two are added by rule:
    whole area or one city (if the location is a state or region), and seniority (if none was given).
    """
    questions = list(questions)
    if location_is_broad_area:
        questions.append(f"Should I search the whole of {location}, or one city in it (which one)?")
    if not seniority:
        questions.append("Which seniority level: entry, mid or senior?")
    return questions[:MAX_CLARIFYING_QUESTIONS]


async def check_request(state: dict) -> dict:
    """Ask the LLM whether the request is clear enough to search for."""
    request = state["request"]
    model = get_structured_model(RequestCheck)
    check: RequestCheck = await model.ainvoke(
        [SystemMessage(prompts.CHECK_REQUEST), HumanMessage(describe_request(request))]
    )
    questions = []
    assumptions = []
    if not check.is_clear:
        questions = add_follow_up_questions(
            check.clarifying_questions, check.location, check.location_is_broad_area, request.get("seniority")
        )
    elif check.location_is_broad_area:
        assumptions.append(f"Searching the whole of {check.location}, as no city was given.")
    return {
        "request_is_clear": check.is_clear,
        "clarifying_questions": questions,
        "role": check.role,
        "location": check.location,
        "country_code": check.country_code.strip().lower(),
        "seniority": request.get("seniority"),
        "assumptions": assumptions,
        "notes": [f"Request check: {'clear' if check.is_clear else 'unclear'}. {check.reason}"],
    }


async def ask_clarifying_questions(state: dict) -> dict:
    """Pause 1: show the questions, wait for answers, then turn them into a specific request.

    interrupt() stops the run here. When the user resumes with Command(resume=answers),
    this node runs again from the top and interrupt() returns the answers.
    """
    questions = state["clarifying_questions"]
    answers = interrupt({"kind": "questions", "questions": questions})
    if isinstance(answers, str):
        answers = [answers]
    answers = [str(answer).strip() for answer in answers]
    while len(answers) < len(questions):
        answers.append("")  # an unanswered question is treated as a vague answer

    question_and_answers = "\n".join(
        f"Q: {question}\nA: {answer or '(no answer)'}" for question, answer in zip(questions, answers)
    )
    model = get_structured_model(ClarifiedRequest)
    clarified: ClarifiedRequest = await model.ainvoke(
        [
            SystemMessage(prompts.READ_CLARIFYING_ANSWERS),
            HumanMessage(f"{describe_request(state['request'])}\n\n{question_and_answers}"),
        ]
    )
    return {
        "clarifying_answers": answers,
        "role": clarified.role,
        "location": clarified.location,
        "country_code": clarified.country_code.strip().lower(),
        "seniority": clarified.seniority or state.get("seniority"),
        "assumptions": clarified.assumptions,
    }


async def plan_search(state: dict) -> dict:
    """Ask the LLM for a search plan: title variants, location, date range, target postings."""
    request = state["request"]
    resolved = {
        "role": state["role"],
        "location": state["location"],
        "country": f"{ADZUNA_COUNTRIES.get(state['country_code'], state['country_code'])} ({state['country_code']})",
        "seniority": state.get("seniority"),
        "work_mode": request.get("work_mode"),
    }
    model = get_structured_model(SearchPlan)
    plan: SearchPlan = await model.ainvoke(
        [SystemMessage(prompts.PLAN_SEARCH), HumanMessage(json.dumps(resolved))]
    )
    return {"search_plan": plan.model_dump()}


async def review_plan(state: dict) -> dict:
    """Pause 2: show the plan, then apply the user's approval or edits.

    interrupt() stops the run; Command(resume={"approved": ..., "edits": {...}}) continues it.
    Edits that fail the plan's checks are rejected and noted; the rest are applied.
    """
    plan = state["search_plan"]
    reply = interrupt({"kind": "plan", "plan": plan})
    review = PlanReview.model_validate(reply or {})
    if not review.approved:
        return {"error": "The run was cancelled at the plan review.", "notes": ["Plan rejected by the user."]}

    new_plan, accepted, rejected = apply_plan_edits(plan, review.edits)
    notes = [f"Plan edit rejected: {reason}" for reason in rejected]
    notes.append("Plan approved with edits." if accepted else "Plan approved without edits.")
    return {"search_plan": new_plan, "plan_edits": accepted, "notes": notes}


def route_after_review(state: dict) -> str:
    """Cancelled at the plan pause -> stop; approved -> fetch."""
    if state.get("error"):
        return "finish_with_error"
    return "fetch_postings"


async def fetch_postings(state: dict) -> dict:
    """The model decides the search_jobs calls for the plan; Python runs them in parallel."""
    plan = state["search_plan"]
    model = get_chat_model().bind_tools([search_jobs])
    reply = await model.ainvoke(
        [SystemMessage(prompts.FETCH_POSTINGS), HumanMessage(f"Approved search plan:\n{json.dumps(plan, indent=2)}")]
    )
    tool_calls = [call for call in reply.tool_calls if call["name"] == "search_jobs"]
    notes = [f"Model called search_jobs({json.dumps(call['args'])})" for call in tool_calls]
    if not tool_calls:
        notes.append("The model made no tool call, so no postings were fetched.")

    results = await asyncio.gather(
        *(search_jobs.ainvoke(call["args"]) for call in tool_calls), return_exceptions=True
    )
    postings = []
    counts = []
    for call, result in zip(tool_calls, results):
        if isinstance(result, Exception):
            notes.append(f"search_jobs for '{call['args'].get('what')}' failed: {result}")
            continue
        counts.append(result["count"])
        postings.extend(clean_posting(raw) for raw in result["results"])

    notes.append(f"Fetched {len(postings)} postings from {len(tool_calls)} Adzuna calls.")
    return {
        "postings": postings,
        "market_size": max(counts) if counts else None,
        "adzuna_calls_used": state.get("adzuna_calls_used", 0) + len(tool_calls),
        "notes": notes,
    }


async def finish_with_error(state: dict) -> dict:
    """End the run with a clear message instead of a brief."""
    if state.get("error"):
        return {}
    code = state.get("country_code") or "unknown"
    return {
        "error": (
            f"The location '{state.get('location')}' is in a country Adzuna does not cover ({code}). "
            f"Supported countries: {supported_countries_text()}."
        )
    }


def route_after_check(state: dict) -> str:
    """Clarify decision: unsupported country -> error, unclear -> ask, clear -> plan."""
    if not is_supported_country(state.get("country_code")):
        return "finish_with_error"
    if not state.get("request_is_clear"):
        return "ask_clarifying_questions"
    return "plan_search"


def route_after_clarify(state: dict) -> str:
    """After the answers: the country may have changed, so check it again."""
    if not is_supported_country(state.get("country_code")):
        return "finish_with_error"
    return "plan_search"
