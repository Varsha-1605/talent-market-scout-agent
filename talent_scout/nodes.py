"""Graph nodes. Each takes the state and returns only the fields it changes."""

import asyncio
import json
import math
import time
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.store.base import BaseStore
from langgraph.types import Send, interrupt

from talent_scout import prompts
from talent_scout.exchange_rates import get_rate
from talent_scout.llm import get_chat_model, get_structured_model
from talent_scout.market_stats import compute_recency, compute_salary_stats, convert_histogram, top_employers
from talent_scout.models import (
    BatchAnalysis,
    ClarifiedRequest,
    PlanReview,
    RequestCheck,
    SearchPlan,
    SkillGroups,
)
from talent_scout.plan_edits import apply_plan_edits, describe_plan_changes
from talent_scout.postings import dedupe_postings, employer_key, has_advertised_pay, is_relevant, normalise_text
from talent_scout.salary import (
    LOCAL_CURRENCY,
    PERIOD_CUTOFFS,
    default_currency,
    normalise_salary,
    parse_pay_quote,
    quote_appears_in_posting,
)
from talent_scout.settings import (
    ADZUNA_COUNTRIES,
    ANALYSIS_USES_FAST_MODEL,
    MAX_ADZUNA_CALLS_PER_RUN,
    USE_CACHE,
    is_supported_country,
    supported_countries_text,
)
from talent_scout.skills import (
    check_skill_groups,
    count_shares,
    count_skills,
    names_by_key,
    requested_matches,
    seniority_level,
)
from talent_scout.storage import get_preferences
from talent_scout.tools import (
    MAX_PAGES_PER_SEARCH,
    RESULTS_PER_PAGE,
    HistogramReport,
    fetch_salary_histogram,
    search_jobs,
)
from talent_scout.wording import count_of, pick_verb


def describe_request(request: dict) -> str:
    """The hiring request as short text for the prompts."""
    lines = [f"Role: {request['role']}", f"Location: {request['location']}"]
    for field in ("seniority", "work_mode", "currency"):
        if request.get(field):
            lines.append(f"{field.replace('_', ' ').capitalize()}: {request[field]}")
    return "\n".join(lines)


async def load_preferences(state: dict, *, store: BaseStore | None = None) -> dict:
    """Load the user's saved preferences from the Store and start the run's counters.

    A saved seniority fills a request that has none (so it isn't asked again); a saved currency is
    used by compute_market_stats when the request names none.
    """
    preferences = await get_preferences(store, state.get("user_id"))
    request = dict(state["request"])
    notes = []
    if preferences:
        notes.append(f"Saved preferences loaded: {', '.join(f'{k} {v}' for k, v in sorted(preferences.items()))}.")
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
    """Pause 1: show the questions, wait for answers, then turn them into a specific request.

    interrupt() stops the run here. When the user resumes with Command(resume=answers),
    this node runs again from the top and interrupt() returns the answers.
    """
    questions = state["clarifying_questions"]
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
    """All waiting for the user so far, counting the pause that has just ended."""
    now = time.time()
    return state.get("paused_seconds", 0.0) + now - state.get("paused_at", now)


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
    plan: SearchPlan = await model.ainvoke([SystemMessage(prompts.PLAN_SEARCH), HumanMessage(json.dumps(resolved))])
    return {"search_plan": plan.model_dump(), "paused_at": time.time()}


async def review_plan(state: dict) -> dict:
    """Pause 2: show the plan, then apply the user's approval or edits.

    interrupt() stops the run; Command(resume={"approved": ..., "edits": {...}}) continues it.
    Edits that fail the plan's checks are rejected and noted; the rest are applied.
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


# search_jobs argument -> the plan field it must match. The model only chooses the title and the pages.
ARGUMENTS_FIXED_BY_THE_PLAN = {"where": "location", "country": "country_code", "max_days_old": "max_days_old"}


def keep_searches_to_the_plan(search_calls: list[dict], plan: dict) -> tuple[list[dict], list[str]]:
    """Set each call's location, country and date range to the plan's, so no search goes beyond what the
    user approved (or what broadening changed). Returns (calls, a note for each value that was changed)."""
    kept, notes = [], []
    for call in search_calls:
        args = dict(call["args"])
        for argument, field in ARGUMENTS_FIXED_BY_THE_PLAN.items():
            asked = args.get(argument)
            if asked is not None and str(asked).strip().casefold() != str(plan[field]).strip().casefold():
                notes.append(
                    f"The model asked for {argument} {asked!r} when searching '{args.get('what')}'; "
                    f"the plan's {plan[field]!r} was used."
                )
            args[argument] = plan[field]
        kept.append(call | {"args": args})
    return kept, notes


HISTOGRAM_CALLS = 1  # kept back from the searches, for compute_market_stats


async def choose_searches(plan: dict, calls_left: int) -> tuple[list[dict], list[str]]:
    """The model decides the search_jobs calls for the plan; Python fills in if it makes none, and keeps
    every call within the plan. Returns (calls, notes)."""
    model = get_chat_model().bind_tools([search_jobs])
    situation = f"Approved search plan:\n{json.dumps(plan, indent=2)}\n\nAdzuna calls left: {calls_left}."
    reply = await model.ainvoke([SystemMessage(prompts.FETCH_POSTINGS), HumanMessage(situation)])
    search_calls: list[dict] = [dict(call) for call in reply.tool_calls if call["name"] == "search_jobs"]
    notes = [f"Model called search_jobs({json.dumps(call['args'])})" for call in search_calls]
    if not search_calls:
        search_calls = default_search_calls(plan)
        notes.append("The model made no search_jobs call, so the agent searched each planned title itself.")
    search_calls, plan_notes = keep_searches_to_the_plan(search_calls, plan)
    return search_calls, notes + plan_notes


async def run_searches(search_calls: list[dict], calls_left: int, use_cache: bool) -> list[dict | BaseException]:
    """Run the searches in parallel, each within its share of the call budget."""
    searches = [
        search_jobs.ainvoke({**args, "use_cache": use_cache, "max_calls": share})
        for args, share in share_out_budget(search_calls, calls_left)
    ]
    return await asyncio.gather(*searches, return_exceptions=True)


def add_up_search_reports(reports: list[dict | BaseException]) -> dict:
    """One total over all searches: postings, job counts by title, call statistics and distinct errors."""
    totals: dict[str, Any] = {
        "postings": [],
        "counts_by_title": {},
        "calls": 0,
        "cache_hits": 0,
        "retries": 0,
        "errors": [],
    }
    for report in reports:
        if isinstance(report, BaseException):
            totals["errors"].append(f"Adzuna fetch failed: {report}")
            continue
        for statistic in ("calls", "cache_hits", "retries"):
            totals[statistic] += report[statistic]
        totals["errors"].extend(report["errors"])
        totals["postings"].extend(report["postings"])
        if report["count"] is not None:
            totals["counts_by_title"][report["what"].strip().casefold()] = report["count"]
    totals["errors"] = list(dict.fromkeys(totals["errors"]))  # the same error from several calls is listed once
    return totals


def merge_new_postings(state: dict, new_postings: list[dict], plan: dict) -> tuple[dict, list[str]]:
    """Add the relevant new postings to the earlier ones, without repeats, keeping at most the target.

    Returns (the state fields that change, notes).
    """
    # Off-title ads are dropped first, so one of them can't stand in for a relevant ad with the same text.
    distinct_new = list({posting["id"]: posting for posting in new_postings}.values())
    relevant_new = [posting for posting in distinct_new if is_relevant(posting["title"], plan["title_variants"])]
    repeated_ids = set(state.get("repeated_ad_ids") or [])
    all_relevant = dedupe_postings(state.get("postings", []) + relevant_new, repeated_ids)
    kept = keep_most_recent(all_relevant, plan["target_postings"])

    notes = [
        (
            f"{count_of(len(distinct_new), 'distinct ad')}; "
            f"{len(relevant_new)} {pick_verb(len(relevant_new), 'matches', 'match')} the planned titles. "
            f"Postings kept so far: {len(kept)}."
        )
    ]
    if repeated_ids:
        notes.append(
            f"Collapsed {count_of(len(repeated_ids), 'repeated ad')} so far (same employer and title, with the same "
            "text or location)."
        )
    if len(all_relevant) > len(kept):
        notes.append(
            f"Kept the {len(kept)} most recent of {len(all_relevant)} relevant postings "
            f"(target: {plan['target_postings']})."
        )
    changes = {
        "postings": kept,
        "repeated_ad_ids": sorted(repeated_ids),
        "postings_trimmed": len(all_relevant) > len(kept),
    }
    return changes, notes


def market_size_note(market_size: int | None, main_title: str, location: str) -> str:
    if market_size is None:
        return f"Adzuna gave no market-wide count for '{main_title}', so demand is unknown."
    return (
        f"Adzuna lists {count_of(market_size, 'job')} matching '{main_title}' in {location or 'the whole country'} "
        "(market-wide count, separate from the postings we fetched)."
    )


def searched_area(plan: dict) -> str:
    """The area the postings cover, in words: the plan's location, which broadening may have widened."""
    country_name = ADZUNA_COUNTRIES.get(plan["country_code"], plan["country_code"])
    return plan["location"] or f"the whole of {country_name}"


def last_fetch_notes(state: dict) -> list[str]:
    """Notes about a widened area or too few postings, written only when no further fetch will follow."""
    route = route_after_fetch(state)  # the same rule the graph routes by
    notes = []
    if route in ("enough", "continue_with_few") and state["search_plan"]["location"] != state["location"]:
        notes.append(f"Data covers {state['data_area']}, not only {state['location']} (the search was widened).")
    if route == "continue_with_few":
        notes.append(
            f"Only {count_of(len(state['postings']), 'relevant posting')} after "
            f"{count_of(state.get('broaden_attempts', 0), 'broader search', 'broader searches')} "
            f"(we aim for at least {postings_needed(state)}); "
            "continuing with what we have, so treat the brief as directional."
        )
    return notes


async def fetch_postings(state: dict) -> dict:
    """Search Adzuna for the plan's titles and add the relevant postings to those already found."""
    plan = state["search_plan"]
    main_title = plan["title_variants"][0]
    use_cache = state["request"].get("use_cache", USE_CACHE)
    calls_used = state.get("adzuna_calls_used", 0)
    calls_left = max(0, MAX_ADZUNA_CALLS_PER_RUN - calls_used - HISTOGRAM_CALLS)

    search_calls, notes = await choose_searches(plan, calls_left)
    found = add_up_search_reports(await run_searches(search_calls, calls_left, use_cache))
    changes, merge_notes = merge_new_postings(state, found["postings"], plan)
    notes.append(
        f"Fetched {count_of(len(found['postings']), 'posting')} (Adzuna calls: {found['calls']}, "
        f"from cache: {found['cache_hits']}, retries: {found['retries']}); {merge_notes[0]}"
    )
    notes += merge_notes[1:]
    if found["cache_hits"]:
        notes.append(f"Used the 24-hour cache for {count_of(found['cache_hits'], 'Adzuna request')}.")
    # The brief names the main title beside this number, so another title's count never stands in for it.
    market_size = found["counts_by_title"].get(main_title.strip().casefold())
    notes.append(market_size_note(market_size, main_title, plan["location"]))
    notes += [f"Adzuna error: {error}" for error in found["errors"]]

    update = changes | {
        "market_size": market_size,
        "adzuna_calls_used": calls_used + found["calls"],
        "cache_hits": state.get("cache_hits", 0) + found["cache_hits"],
        "adzuna_retries": state.get("adzuna_retries", 0) + found["retries"],
        "fetch_errors": found["errors"],
        "data_area": searched_area(plan),
    }
    return update | {"notes": notes + last_fetch_notes(state | update)}


MIN_DAYS_FOR_RECENCY = 15  # a window of 14 days or less says nothing about how recent hiring is


def recency_note(state: dict) -> str | None:
    """Why the posting dates can't be read as a finding, or None if they can."""
    if state.get("postings_trimmed"):
        return "Not reported: only the most recent postings were kept, so their dates don't show the hiring pace."
    days = state["search_plan"].get("max_days_old")
    if days is not None and days < MIN_DAYS_FOR_RECENCY:
        return f"Not reported: the search covered only the last {days} days."
    return None


async def compute_market_stats(state: dict) -> dict:
    """All market numbers, in plain Python: pay, recency, top employers, and Adzuna's market-wide data.

    This runs once, after the last fetch, so the salary histogram is fetched here: it covers the same
    area as the final postings, even if the search was widened.
    Numbers from our fetched postings and Adzuna's market-wide numbers are kept in separate sections.
    """
    request = state["request"]
    country = state["search_plan"]["country_code"]
    saved = (state.get("preferences") or {}).get("currency")
    if request.get("currency"):
        currency, currency_source = request["currency"], "request"
    elif saved:
        currency, currency_source = saved, "saved preference"
    else:
        currency, currency_source = default_currency(country), "country default"
    local_currency = LOCAL_CURRENCY[country]
    exchange_rate = await get_rate(local_currency, currency)

    plan = state["search_plan"]
    main_title = plan["title_variants"][0]
    histogram_report: HistogramReport = {"histogram": None, "calls": 0, "cache_hits": 0, "retries": 0, "errors": []}
    if state.get("adzuna_calls_used", 0) < MAX_ADZUNA_CALLS_PER_RUN:
        use_cache = request.get("use_cache", USE_CACHE)
        histogram_report = await fetch_salary_histogram(main_title, plan["location"], country, use_cache)
    histogram = histogram_report["histogram"]

    postings = state["postings"]
    market_stats = {
        "currency": currency,
        "period": "annual",
        "local_currency": local_currency,
        "exchange_rate": exchange_rate,
        "fetched_postings": {
            "count": len(postings),
            "area": state.get("data_area"),
            "pay": None,  # filled in by merge_batch_results, after pay written in posting text is read
            "recency": compute_recency(postings) | {"note": recency_note(state)},
            "top_employers": top_employers(postings),
        },
        "adzuna_market": {
            "market_size": state.get("market_size"),
            "salary_histogram": convert_histogram(histogram, exchange_rate["rate"]),
        },
    }

    notes = [f"Currency: {currency} ({currency_source}), annual pay."]
    if exchange_rate["source"] != "same currency":
        notes.append(
            f"Exchange rate: 1 {local_currency} = {exchange_rate['rate']:.6g} {currency} "
            f"({exchange_rate['source']}, {exchange_rate['date']})."
        )
    if histogram:
        notes.append(
            f"Fetched Adzuna's market-wide salary histogram for '{main_title}' in {state.get('data_area')} (context "
            "only)."
        )
    notes.extend(f"Adzuna error: {error}" for error in histogram_report["errors"])
    return {
        "currency": currency,
        "currency_source": currency_source,
        "market_stats": market_stats,
        "salary_histogram": histogram,
        "adzuna_calls_used": state.get("adzuna_calls_used", 0) + histogram_report["calls"],
        "cache_hits": state.get("cache_hits", 0) + histogram_report["cache_hits"],
        "adzuna_retries": state.get("adzuna_retries", 0) + histogram_report["retries"],
        "notes": notes,
    }


BATCH_SIZE = 50


def send_batches(state: dict) -> list[Send]:
    """Fan-out: one Send per 50 postings, so analyse_batch runs on every batch in parallel."""
    postings = state["postings"]
    return [
        Send(
            "analyse_batch",
            {
                "batch_number": start // BATCH_SIZE + 1,
                "postings": [
                    {"id": p["id"], "title": p["title"], "description": p["description"]}
                    for p in postings[start : start + BATCH_SIZE]
                ],
            },
        )
        for start in range(0, len(postings), BATCH_SIZE)
    ]


async def analyse_postings(postings: list[dict]) -> dict[str, dict]:
    """One model call over some postings: posting id -> analysis, only for ids that were sent."""
    model = get_structured_model(BatchAnalysis, use_fast_model=ANALYSIS_USES_FAST_MODEL)
    result: BatchAnalysis = await model.ainvoke(
        [SystemMessage(prompts.ANALYSE_BATCH), HumanMessage(json.dumps(postings, ensure_ascii=False))]
    )
    sent_ids = {posting["id"] for posting in postings}
    return {entry.posting_id: entry.model_dump() for entry in result.postings if entry.posting_id in sent_ids}


async def analyse_batch(batch: dict) -> dict:
    """One batch (runs in parallel with the others): the model reads skills, work mode,
    seniority and any written pay from each posting. Postings the model leaves out are sent
    once more on their own; any still missing are counted. A failed batch is reported, not raised."""
    number = batch["batch_number"]
    try:
        analyses = await analyse_postings(batch["postings"])
        missing = [posting for posting in batch["postings"] if posting["id"] not in analyses]
        retried = len(missing)
        if missing:
            analyses.update(await analyse_postings(missing))
    except Exception as error:  # noqa: BLE001 - the run goes on without this batch and reports it
        return {
            "batch_results": [
                {"batch_number": number, "analyses": [], "error": str(error)[:300], "retried": 0, "missing": 0}
            ]
        }
    still_missing = sum(1 for posting in batch["postings"] if posting["id"] not in analyses)
    return {
        "batch_results": [
            {
                "batch_number": number,
                "analyses": list(analyses.values()),
                "error": None,
                "retried": retried,
                "missing": still_missing,
            }
        ]
    }


async def merge_batch_results(state: dict) -> dict:
    """Merge all batches (collected by the batch_results reducer) and compute, in Python:
    skill counts, work-mode and seniority shares, requested matches, and the pay stats
    (Adzuna pay plus pay written in the posting text, when its quote checks out)."""
    analyses: dict[str, dict] = {}
    notes: list[str] = []
    for batch in sorted(state.get("batch_results", []), key=lambda batch: batch["batch_number"]):
        if batch["error"]:
            notes.append(f"Batch {batch['batch_number']} could not be analysed and was skipped: {batch['error']}")
        for entry in batch["analyses"]:
            analyses.setdefault(entry["posting_id"], entry)

    postings = state["postings"]
    analysed = [analyses[p["id"]] for p in postings if p["id"] in analyses]
    work_modes = [entry["work_mode"] for entry in analysed]
    seniorities = [entry["seniority"] for entry in analysed]
    request = state["request"]

    skills_per_posting = [entry["skills"] for entry in analysed]
    display_for_key, skill_notes = await group_skill_names(skills_per_posting)
    notes.extend(skill_notes)

    pay, text_pay_accepted, text_pay_rejected = await compute_pay_with_posting_text(state, analyses)
    market_stats = dict(state["market_stats"])
    market_stats["fetched_postings"] = {**market_stats["fetched_postings"], "pay": pay}

    batches = state.get("batch_results", [])
    retried = sum(batch.get("retried", 0) for batch in batches)
    missing = sum(batch.get("missing", 0) for batch in batches)
    notes.append(
        f"Analysed {len(analysed)} of {count_of(len(postings), 'posting')} in "
        f"{count_of(len(batches), 'parallel batch', 'parallel batches')}"
        + (f"; {retried} left out by the model were sent again, {missing} still missing." if retried else ".")
    )
    notes.append(
        f"Pay: {pay['disclosed_postings']} of {count_of(pay['postings'], 'posting')} "
        f"{'discloses' if 1 in (pay['disclosed_postings'], pay['postings']) else 'disclose'} usable pay "
        f"({pay['disclosed_from_text']} of them from pay written in the posting text); "
        f"{pay['hourly_converted']} hourly and {pay['monthly_converted']} monthly figures converted to annual; "
        f"left out: {pay['excluded_predicted']} Adzuna estimates, {pay['excluded_missing']} with no salary, "
        f"{pay['excluded_implausible']} implausible."
    )
    if pay["duplicates_collapsed"]:
        notes.append(
            f"Pay: {count_of(pay['duplicates_collapsed'], 'repeated salary', 'repeated salaries')} (same employer, "
            "with the "
            f"same title or pay range) {pick_verb(pay['duplicates_collapsed'], 'was', 'were')} collapsed, leaving "
            f"{count_of(pay['disclosed'], 'salary', 'salaries')} for the band and spread."
        )
    if text_pay_accepted or text_pay_rejected:
        notes.append(
            f"Pay written in posting text: {text_pay_accepted} quote(s) accepted (found word for word in the posting), "
            f"{text_pay_rejected} rejected (not found in the posting, or unreadable)."
        )
    return {
        "market_stats": market_stats,
        "skill_counts": count_skills(skills_per_posting, display_for_key),
        "work_mode_shares": count_shares(work_modes),
        "seniority_shares": count_shares(seniorities),
        "requested_seniority_matches": requested_matches(seniorities, seniority_level(state.get("seniority"))),
        "requested_work_mode_matches": requested_matches(work_modes, request.get("work_mode")),
        "postings_analysed": len(analysed),
        "postings_with_skills": sum(1 for skills in skills_per_posting if skills),
        "notes": notes,
    }


async def group_skill_names(skills_per_posting: list[list[str]]) -> tuple[dict[str, str], list[str]]:
    """Decide one display name per skill: Python matching keys first, then the model groups
    synonyms, and Python checks its groups. Returns (matching key -> display name, notes)."""
    by_key = names_by_key(skills_per_posting)  # e.g. "nodejs" -> "Node.js"
    names = sorted(by_key.values())
    notes: list[str] = []
    if len(names) < 2:
        return by_key, notes
    try:
        model = get_structured_model(SkillGroups, use_fast_model=ANALYSIS_USES_FAST_MODEL)
        result: SkillGroups = await model.ainvoke(
            [SystemMessage(prompts.GROUP_SKILLS), HumanMessage(json.dumps(names, ensure_ascii=False))]
        )
    except Exception as error:  # noqa: BLE001 - grouping is optional; spelling matches still work
        notes.append(
            f"Skill grouping by the model failed, so only spelling-based matching was used: {str(error)[:200]}"
        )
        return by_key, notes
    display_for, problems = check_skill_groups(names, [group.model_dump() for group in result.groups])
    merges = [f"{name} → {display}" for name, display in sorted(display_for.items()) if name != display]
    notes.append(
        f"Skill names: {len(names)} distinct names; {len(merges)} merged as variants or synonyms"
        + (f": {', '.join(merges)}." if merges else ".")
    )
    if problems:
        notes.append(
            f"Skill grouping checks ({len(problems)}): "
            + "; ".join(problems[:8])
            + ("; ..." if len(problems) > 8 else "")
        )
    return {key: display_for[name] for key, name in by_key.items()}, notes


async def compute_pay_with_posting_text(state: dict, analyses: dict) -> tuple[dict, int, int]:
    """Pay stats over all postings. Adzuna's real pay comes first; for a posting without it,
    pay written in its text is used only if the quote is found word for word and Python can parse it.

    Returns (pay stats, quotes accepted, quotes rejected).
    """
    market_stats = state["market_stats"]
    currency = market_stats["currency"]
    local_currency = market_stats["local_currency"]
    rates = {local_currency: market_stats["exchange_rate"]["rate"]}
    salaries = []
    accepted = rejected = 0
    for posting in state["postings"]:
        stated = (analyses.get(posting["id"]) or {}).get("stated_pay")
        if has_advertised_pay(posting) or not stated:
            salaries.append(normalise_salary(posting, local_currency, rates[local_currency]))
            continue

        parsed = (
            parse_pay_quote(stated["pay_quote"]) if quote_appears_in_posting(stated["pay_quote"], posting) else None
        )
        quote_currency = (parsed or {}).get("currency") or stated.get("currency") or local_currency
        if not parsed or quote_currency not in PERIOD_CUTOFFS:
            rejected += 1
            salaries.append(normalise_salary(posting, local_currency, rates[local_currency]))
            continue
        if quote_currency not in rates:
            rates[quote_currency] = (await get_rate(quote_currency, currency))["rate"]
        period = parsed["period"] or (stated["period"] if stated["period"] != "unknown" else None)
        text_pay = {"salary_min": parsed["min"], "salary_max": parsed["max"], "salary_period": period}
        salary = normalise_salary(text_pay, quote_currency, rates[quote_currency])
        salary["source"] = "posting text"
        accepted += 1
        salaries.append(salary)
    for posting, salary in zip(state["postings"], salaries):  # one salary was added per posting, in order
        salary["employer"] = employer_key(posting.get("company", ""))
        salary["title"] = normalise_text(posting.get("title", ""))
    return compute_salary_stats(salaries), accepted, rejected


MIN_RELEVANT_POSTINGS = 30  # fewer than this after a fetch -> broaden the search
MAX_BROADEN_ATTEMPTS = 2


def postings_needed(state: dict) -> int:
    """How many postings count as enough: 30, or the plan's target when the user asked for fewer."""
    target = (state.get("search_plan") or {}).get("target_postings", MIN_RELEVANT_POSTINGS)
    return min(MIN_RELEVANT_POSTINGS, target)


def route_after_fetch(state: dict) -> str:
    """Enough-postings decision after each fetch.

    enough            -> at least postings_needed(), analyse them
    fail              -> 0 postings and Adzuna errors (broadening cannot fix an outage or a bad key),
                         or 0 postings with no attempts or calls left
    broaden           -> too few, with broadening attempts and Adzuna calls left
    continue_with_few -> too few but nothing left to try; analyse what we have
    """
    count = len(state.get("postings", []))
    if count >= postings_needed(state):
        return "enough"
    if count == 0 and state.get("fetch_errors"):
        return "fail"
    can_broaden = (
        state.get("broaden_attempts", 0) < MAX_BROADEN_ATTEMPTS
        and state.get("adzuna_calls_used", 0) < MAX_ADZUNA_CALLS_PER_RUN - HISTOGRAM_CALLS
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
    """Clarify decision: unclear -> ask, unsupported country -> error, clear -> plan.

    An unclear request is asked about first, because its country is only a guess (e.g. "Georgia");
    route_after_clarify checks the country once the answers are in.
    """
    if not state.get("request_is_clear"):
        return "ask_clarifying_questions"
    if not is_supported_country(state.get("country_code")):
        return "finish_with_error"
    return "plan_search"


def route_after_clarify(state: dict) -> str:
    """After the answers: the country may have changed, so check it again."""
    if not is_supported_country(state.get("country_code")):
        return "finish_with_error"
    return "plan_search"
