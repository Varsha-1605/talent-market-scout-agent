"""Graph nodes. Each takes the state and returns only the fields it changes."""

import asyncio
import json
import math

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.types import interrupt

from talent_scout import prompts
from talent_scout.exchange_rates import get_rate
from talent_scout.llm import get_chat_model, get_structured_model
from talent_scout.market_stats import compute_recency, compute_salary_stats, convert_histogram, top_employers
from talent_scout.models import ClarifiedRequest, PlanReview, RequestCheck, SearchPlan
from talent_scout.plan_edits import apply_plan_edits
from talent_scout.postings import dedupe_postings, is_relevant
from talent_scout.salary import LOCAL_CURRENCY, default_currency, normalise_salary
from talent_scout.settings import (
    ADZUNA_COUNTRIES,
    MAX_ADZUNA_CALLS_PER_RUN,
    USE_CACHE,
    is_supported_country,
    supported_countries_text,
)
from talent_scout.tools import MAX_PAGES_PER_SEARCH, RESULTS_PER_PAGE, fetch_salary_histogram, search_jobs


def describe_request(request: dict) -> str:
    """The hiring request as short text for the prompts."""
    lines = [f"Role: {request['role']}", f"Location: {request['location']}"]
    for field in ("seniority", "work_mode", "currency"):
        if request.get(field):
            lines.append(f"{field.replace('_', ' ').capitalize()}: {request[field]}")
    return "\n".join(lines)


async def load_preferences(state: dict) -> dict:
    """Load the user's saved preferences (empty until the Store is added in step 9)."""
    return {
        "preferences": {},
        "broaden_attempts": 0,
        "adzuna_calls_used": 0,
        "cache_hits": 0,
        "adzuna_retries": 0,
        "postings": [],
    }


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


def default_search_calls(plan: dict) -> list[dict]:
    """Tool calls built from the plan, used only if the model makes no search_jobs call."""
    pages_each = max(1, math.ceil(plan["target_postings"] / RESULTS_PER_PAGE / len(plan["title_variants"])))
    return [
        {
            "name": "search_jobs",
            "args": {
                "what": title,
                "where": plan["location"],
                "country": plan["country_code"],
                "max_days_old": plan["max_days_old"],
                "pages": pages_each,
            },
        }
        for title in plan["title_variants"]
    ]


def share_out_budget(search_calls: list[dict], calls_left: int) -> list[tuple[dict, int]]:
    """Give each search_jobs call its share of the remaining Adzuna calls: (args, max_calls).

    Each search gets the pages it asked for (1 to 10) while calls remain; later ones may get 0.
    """
    shared = []
    for call in search_calls:
        wanted = max(1, min(int(call["args"].get("pages", 1)), MAX_PAGES_PER_SEARCH))
        share = min(wanted, calls_left)
        calls_left -= share
        shared.append((call["args"], share))
    return shared


def keep_most_recent(postings: list[dict], limit: int) -> list[dict]:
    """The `limit` newest postings (by Adzuna's created date), newest first."""
    return sorted(postings, key=lambda posting: posting.get("created") or "", reverse=True)[:limit]


async def fetch_postings(state: dict) -> dict:
    """The model decides the search_jobs calls for the plan; Python runs them in parallel within the call budget.

    The salary histogram is a plain Python fetch, once per run, for the main title (market-wide context).
    New postings are de-duplicated, filtered to titles that match the plan, and added to earlier ones.
    """
    plan = state["search_plan"]
    main_title = plan["title_variants"][0]
    use_cache = state["request"].get("use_cache", USE_CACHE)
    calls_used = state.get("adzuna_calls_used", 0)
    calls_left = MAX_ADZUNA_CALLS_PER_RUN - calls_used
    need_histogram = state.get("salary_histogram") is None and calls_left > 0
    if need_histogram:
        calls_left -= 1  # the histogram's call is set aside first

    model = get_chat_model().bind_tools([search_jobs])
    situation = f"Approved search plan:\n{json.dumps(plan, indent=2)}\n\nAdzuna calls left: {calls_left}."
    reply = await model.ainvoke([SystemMessage(prompts.FETCH_POSTINGS), HumanMessage(situation)])
    search_calls = [call for call in reply.tool_calls if call["name"] == "search_jobs"]
    notes = [f"Model called search_jobs({json.dumps(call['args'])})" for call in search_calls]
    if not search_calls:
        search_calls = default_search_calls(plan)
        notes.append("The model made no search_jobs call, so the agent searched each planned title itself.")

    searches = [
        search_jobs.ainvoke({**args, "use_cache": use_cache, "max_calls": share})
        for args, share in share_out_budget(search_calls, calls_left)
    ]
    if need_histogram:
        searches.append(fetch_salary_histogram(main_title, plan["location"], plan["country_code"], use_cache))
    reports = await asyncio.gather(*searches, return_exceptions=True)

    new_postings = []
    counts_by_title = {}
    histogram = state.get("salary_histogram")
    calls = cache_hits = retries = 0
    errors = []
    for report in reports:
        if isinstance(report, Exception):
            errors.append(f"Adzuna fetch failed: {report}")
            continue
        calls += report["calls"]
        cache_hits += report["cache_hits"]
        retries += report["retries"]
        errors.extend(report["errors"])
        if "postings" in report:
            new_postings.extend(report["postings"])
            if report["count"] is not None:
                counts_by_title[report["what"]] = report["count"]
        elif report["histogram"] is not None:
            histogram = report["histogram"]
    errors = list(dict.fromkeys(errors))  # the same error from several calls is listed once

    unique_new = dedupe_postings(new_postings)
    relevant_new = [posting for posting in unique_new if is_relevant(posting["title"], plan["title_variants"])]
    all_relevant = dedupe_postings(state.get("postings", []) + relevant_new)
    all_postings = keep_most_recent(all_relevant, plan["target_postings"])

    market_size = counts_by_title.get(main_title, max(counts_by_title.values(), default=state.get("market_size")))
    notes.append(
        f"Fetched {len(new_postings)} postings (Adzuna calls: {calls}, from cache: {cache_hits}, retries: {retries}); "
        f"{len(unique_new)} after removing duplicates; {len(relevant_new)} match the planned titles. "
        f"Postings kept so far: {len(all_postings)}."
    )
    if len(all_relevant) > len(all_postings):
        notes.append(
            f"Kept the {len(all_postings)} most recent of {len(all_relevant)} relevant postings "
            f"(target: {plan['target_postings']})."
        )
    if need_histogram and histogram is not None:
        notes.append(f"Fetched Adzuna's market-wide salary histogram for '{main_title}' (context only).")
    if cache_hits:
        notes.append(f"Used the 24-hour cache for {cache_hits} Adzuna requests.")
    if counts_by_title:
        notes.append(
            f"Adzuna lists {market_size} jobs matching '{main_title}' in {plan['location'] or 'the whole country'} "
            "(market-wide count, separate from the postings we fetched)."
        )
    notes.extend(f"Adzuna error: {error}" for error in errors)
    update = {
        "postings": all_postings,
        "market_size": market_size,
        "salary_histogram": histogram,
        "adzuna_calls_used": calls_used + calls,
        "cache_hits": state.get("cache_hits", 0) + cache_hits,
        "adzuna_retries": state.get("adzuna_retries", 0) + retries,
        "fetch_errors": errors,
    }
    # Which area the data covers: the plan's location, which broadening may have widened.
    country_name = ADZUNA_COUNTRIES.get(plan["country_code"], plan["country_code"])
    update["data_area"] = plan["location"] or f"the whole of {country_name}"

    # Use the same rule as the graph's routing to write notes when this is the last fetch.
    route = route_after_fetch({**state, **update})
    if route in ("enough", "continue_with_few") and plan["location"] != state["location"]:
        notes.append(f"Data covers {update['data_area']}, not only {state['location']} (the search was widened).")
    if route == "continue_with_few":
        notes.append(
            f"Only {len(all_postings)} relevant posting(s) after {state.get('broaden_attempts', 0)} broader searches "
            f"(we aim for at least {MIN_RELEVANT_POSTINGS}); continuing with what we have, so treat the brief as directional."
        )
    return {**update, "notes": notes}


async def compute_market_stats(state: dict) -> dict:
    """All market numbers, in plain Python: pay, recency, top employers, and Adzuna's market-wide data.

    Numbers from our fetched postings and Adzuna's market-wide numbers are kept in separate sections.
    """
    request = state["request"]
    country = state["search_plan"]["country_code"]
    if request.get("currency"):
        currency, currency_source = request["currency"], "request"
    else:
        currency, currency_source = default_currency(country), "country default"
    local_currency = LOCAL_CURRENCY[country]
    rate_info = await get_rate(local_currency, currency)

    postings = state["postings"]
    salaries = [normalise_salary(posting, local_currency, rate_info["rate"]) for posting in postings]
    pay = compute_salary_stats(salaries)
    market_stats = {
        "currency": currency,
        "period": "annual",
        "exchange_rate": rate_info,
        "fetched_postings": {
            "count": len(postings),
            "area": state.get("data_area"),
            "pay": pay,
            "recency": compute_recency(postings),
            "top_employers": top_employers(postings),
        },
        "adzuna_market": {
            "market_size": state.get("market_size"),
            "salary_histogram": convert_histogram(state.get("salary_histogram"), rate_info["rate"]),
        },
    }

    notes = [f"Currency: {currency} ({currency_source}), annual pay."]
    if rate_info["source"] != "same currency":
        notes.append(
            f"Exchange rate: 1 {local_currency} = {rate_info['rate']:.6g} {currency} "
            f"({rate_info['source']}, {rate_info['date']})."
        )
    notes.append(
        f"Pay: {pay['disclosed']} of {pay['postings']} postings disclose usable pay "
        f"({pay['hourly_converted']} hourly and {pay['monthly_converted']} monthly figures converted to annual); "
        f"left out: {pay['excluded_predicted']} Adzuna estimates, {pay['excluded_missing']} with no salary, "
        f"{pay['excluded_implausible']} implausible."
    )
    return {"currency": currency, "currency_source": currency_source, "market_stats": market_stats, "notes": notes}


MIN_RELEVANT_POSTINGS = 30  # fewer than this after a fetch -> broaden the search
MAX_BROADEN_ATTEMPTS = 2


def route_after_fetch(state: dict) -> str:
    """Enough-postings decision after each fetch.

    enough            -> at least MIN_RELEVANT_POSTINGS, analyse them
    fail              -> 0 postings and Adzuna errors (broadening cannot fix an outage or a bad key),
                         or 0 postings with no attempts or calls left
    broaden           -> too few, with broadening attempts and Adzuna calls left
    continue_with_few -> too few but nothing left to try; analyse what we have
    """
    count = len(state.get("postings", []))
    if count >= MIN_RELEVANT_POSTINGS:
        return "enough"
    if count == 0 and state.get("fetch_errors"):
        return "fail"
    can_broaden = (
        state.get("broaden_attempts", 0) < MAX_BROADEN_ATTEMPTS
        and state.get("adzuna_calls_used", 0) < MAX_ADZUNA_CALLS_PER_RUN
    )
    if can_broaden:
        return "broaden"
    if count == 0:
        return "fail"
    return "continue_with_few"


async def broaden_search(state: dict) -> dict:
    """Ask the LLM to widen the plan: attempt 1 widens dates and titles, attempt 2 also widens the location."""
    plan = state["search_plan"]
    attempt = state.get("broaden_attempts", 0) + 1
    situation = (
        f"Broadening attempt {attempt} of {MAX_BROADEN_ATTEMPTS}.\n"
        f"Relevant postings found so far: {len(state.get('postings', []))}.\n"
        f"Current plan:\n{json.dumps(plan, indent=2)}"
    )
    model = get_structured_model(SearchPlan)
    revised: SearchPlan = await model.ainvoke([SystemMessage(prompts.BROADEN_SEARCH), HumanMessage(situation)])
    new_plan = revised.model_dump()
    # Python keeps what must not change, whatever the model wrote.
    new_plan["country_code"] = plan["country_code"]
    new_plan["target_postings"] = plan["target_postings"]
    if attempt == 1:
        new_plan["location"] = plan["location"]  # only attempt 2 widens the area

    changes = [f"{field}: {plan[field]!r} -> {new_plan[field]!r}" for field in plan if plan[field] != new_plan[field]]
    note = f"Broadening attempt {attempt}: " + ("; ".join(changes) if changes else "the model made no change.")
    return {"search_plan": new_plan, "broaden_attempts": attempt, "notes": [note]}


async def finish_with_error(state: dict) -> dict:
    """End the run with a clear message instead of a brief."""
    if state.get("error"):
        return {}
    if not is_supported_country(state.get("country_code")):
        code = state.get("country_code") or "unknown"
        return {
            "error": (
                f"The location '{state.get('location')}' is in a country Adzuna does not cover ({code}). "
                f"Supported countries: {supported_countries_text()}."
            )
        }
    if state.get("fetch_errors"):
        return {
            "error": "Could not get postings from Adzuna, so no brief was written. "
            "Adzuna said: " + " | ".join(state["fetch_errors"])
        }
    plan = state.get("search_plan", {})
    return {
        "error": (
            f"No relevant postings found for {', '.join(plan.get('title_variants', []))} "
            f"in {plan.get('location') or 'the whole country'} after {state.get('broaden_attempts', 0)} "
            "broader searches, so no brief was written."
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
