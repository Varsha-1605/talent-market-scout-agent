import json
import time

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.store.base import BaseStore
from langgraph.types import interrupt

from talent_scout import prompts
from talent_scout.database import get_preferences
from talent_scout.llm import get_structured_model
from talent_scout.models import (
    ClarifiedRequest,
    PlanReview,
    RequestCheck,
    SearchPlan,
)
from talent_scout.planning.plan_edits import apply_plan_edits, describe_plan_changes
from talent_scout.settings import (
    ADZUNA_COUNTRIES,
    is_supported_country,
)


def describe_request(request: dict) -> str:
    lines = [f"Role: {request['role']}", f"Location: {request['location']}"]
    for field in ("seniority", "work_mode", "currency"):
        if request.get(field):
            lines.append(f"{field.replace('_', ' ').capitalize()}: {request[field]}")
    return "\n".join(lines)


async def load_preferences(state: dict, *, store: BaseStore | None = None) -> dict:
    """Load saved preferences and start the run's counters.

    Args:
        state: the graph state.
        store: holds preferences.

    Returns:
        The state fields that change.
    """
    preferences = await get_preferences(store, state.get("user_id"))
    request = dict(state["request"])
    notes = []
    if preferences:
        notes.append(f"Saved preferences loaded: {', '.join(f'{k} {v}' for k, v in sorted(preferences.items()))}.")
    # A saved seniority fills the request, so it isn't asked again.
    if not request.get("seniority") and preferences.get("seniority"):
        request["seniority"] = preferences["seniority"]
        notes.append(f"Seniority '{preferences['seniority']}' comes from your saved preference.")
    return {
        "request": request,
        "run_started_at": time.time(),
        "paused_seconds": 0.0,
        "preferences": preferences,
        "broaden_attempts": 0,
        "adzuna_calls_used": 0,
        "cache_hits": 0,
        "adzuna_retries": 0,
        "postings": [],
        "notes": notes,
    }


MAX_CLARIFYING_QUESTIONS = 3


def add_follow_up_questions(
    questions: list[str], location: str, location_is_broad_area: bool, seniority: str | None
) -> list[str]:
    """Add the area and seniority questions by rule, up to 3 in total."""
    questions = list(questions)
    if location_is_broad_area:
        questions.append(f"Should I search the whole of {location}, or one city in it (which one)?")
    if not seniority:
        questions.append("Which seniority level: entry, mid or senior?")
    return questions[:MAX_CLARIFYING_QUESTIONS]


async def check_request(state: dict) -> dict:
    """Ask whether the request is clear enough to search.

    Args:
        state: the graph state.

    Returns:
        The state fields that change.
    """
    request = state["request"]
    model = get_structured_model(RequestCheck)
    check: RequestCheck = await model.ainvoke(
        [SystemMessage(prompts.CHECK_REQUEST), HumanMessage(describe_request(request))]
    )
    questions = []
    assumptions = []
    if not check.is_clear:
        questions = add_follow_up_questions(
            check.clarifying_questions or [], check.location, check.location_is_broad_area, request.get("seniority")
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
        "paused_at": time.time(),  # used only if the next step is the questions pause
        "assumptions": assumptions,
        "notes": [f"Request check: {'clear' if check.is_clear else 'unclear'}. {check.reason}"],
    }


async def ask_clarifying_questions(state: dict) -> dict:
    """Pause 1: ask the questions and read the answers.

    Args:
        state: the graph state.

    Returns:
        The state fields that change.
    """
    questions = state["clarifying_questions"]
    # The node runs again from the top on resume, so nothing with a side effect may come before this.
    answers = interrupt({"kind": "questions", "questions": questions})
    paused_seconds = seconds_paused(state)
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
        "paused_seconds": paused_seconds,
        "clarifying_answers": answers,
        "role": clarified.role,
        "location": clarified.location,
        "country_code": clarified.country_code.strip().lower(),
        "seniority": clarified.seniority or state.get("seniority"),
        "assumptions": clarified.assumptions,
    }


def seconds_paused(state: dict) -> float:
    """All waiting so far, including the pause just ended."""
    now = time.time()
    return state.get("paused_seconds", 0.0) + now - state.get("paused_at", now)


async def plan_search(state: dict) -> dict:
    """Ask the model for a search plan.

    Args:
        state: the graph state.

    Returns:
        The state fields that change.
    """
    request = state["request"]
    resolved = {
        "role": state["role"],
        "location": state["location"],
        "country": f"{ADZUNA_COUNTRIES.get(state['country_code'], state['country_code'])} ({state['country_code']})",
        "seniority": state.get("seniority"),
        "work_mode": request.get("work_mode"),
    }
    model = get_structured_model(SearchPlan)
    plan: SearchPlan = await model.ainvoke([SystemMessage(prompts.PLAN_SEARCH), HumanMessage(json.dumps(resolved))])
    return {"search_plan": plan.model_dump(), "paused_at": time.time()}


async def review_plan(state: dict) -> dict:
    """Pause 2: apply the user's approval or edits to the plan.

    Args:
        state: the graph state.

    Returns:
        The state fields that change.
    """
    plan = state["search_plan"]
    reply = interrupt({"kind": "plan", "plan": plan})
    paused_seconds = seconds_paused(state)
    review = PlanReview.model_validate(reply or {})
    if not review.approved:
        return {
            "error": "The run was cancelled at the plan review.",
            "paused_seconds": paused_seconds,
            "notes": ["Plan rejected by the user."],
        }

    new_plan, accepted, rejected = apply_plan_edits(plan, review.edits)
    notes = [f"Plan edit rejected: {reason}" for reason in rejected]
    notes.append("Plan approved with edits." if accepted else "Plan approved without edits.")
    return {
        "search_plan": new_plan,
        "approved_plan": new_plan,
        "plan_edits": accepted,
        "plan_changes": describe_plan_changes(plan, new_plan),
        "paused_seconds": paused_seconds,
        "notes": notes,
    }


def route_after_review(state: dict) -> str:
    """Stop a cancelled run, else fetch.

    Args:
        state: the graph state.

    Returns:
        The name of the next node.
    """
    if state.get("error"):
        return "finish_with_error"
    return "fetch_postings"


def route_after_check(state: dict) -> str:
    """Route on whether the request is clear and supported.

    Args:
        state: the graph state.

    Returns:
        The name of the next node.
    """
    # An unclear request is asked about first, because its country is only a guess (e.g. "Georgia").
    if not state.get("request_is_clear"):
        return "ask_clarifying_questions"
    if not is_supported_country(state.get("country_code")):
        return "finish_with_error"
    return "plan_search"


def route_after_clarify(state: dict) -> str:
    """Check the country again after the answers.

    Args:
        state: the graph state.

    Returns:
        The name of the next node.
    """
    if not is_supported_country(state.get("country_code")):
        return "finish_with_error"
    return "plan_search"
