import asyncio
import json
import math
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from talent_scout import prompts
from talent_scout.fetching.postings import (
    dedupe_postings,
    is_relevant,
)
from talent_scout.fetching.tools import (
    MAX_PAGES_PER_SEARCH,
    RESULTS_PER_PAGE,
    search_jobs,
)
from talent_scout.llm import get_chat_model, get_structured_model
from talent_scout.models import (
    SearchPlan,
)
from talent_scout.settings import (
    ADZUNA_COUNTRIES,
    MAX_ADZUNA_CALLS_PER_RUN,
    USE_CACHE,
)
from talent_scout.text_formatting import count_of, pick_verb


def default_search_calls(plan: dict) -> list[dict]:
    """Used only if the model makes no search_jobs call."""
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
    """Each call with its share of the Adzuna calls left."""
    shared = []
    for call in search_calls:
        wanted = max(1, min(int(call["args"].get("pages", 1)), MAX_PAGES_PER_SEARCH))
        share = min(wanted, calls_left)
        calls_left -= share
        shared.append((call["args"], share))
    return shared


def keep_most_recent(postings: list[dict], limit: int) -> list[dict]:
    """The newest postings, newest first."""
    return sorted(postings, key=lambda posting: posting.get("created") or "", reverse=True)[:limit]


# search_jobs argument -> the plan field it must match. The model only chooses the title and the pages.
ARGUMENTS_FIXED_BY_THE_PLAN = {"where": "location", "country": "country_code", "max_days_old": "max_days_old"}


def keep_searches_to_the_plan(search_calls: list[dict], plan: dict) -> tuple[list[dict], list[str]]:
    """Force each call's location, country and days to the plan's; note changes."""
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
    """The model's search calls, or the default ones, kept within the plan."""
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
    """Run the searches in parallel."""
    searches = [
        search_jobs.ainvoke({**args, "use_cache": use_cache, "max_calls": share})
        for args, share in share_out_budget(search_calls, calls_left)
    ]
    return await asyncio.gather(*searches, return_exceptions=True)


def add_up_search_reports(reports: list[dict | BaseException]) -> dict:
    """One total over all search reports."""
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
    """Add new relevant postings without repeats, up to the target."""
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
    """The plan's location in words; broadening may have widened it."""
    country_name = ADZUNA_COUNTRIES.get(plan["country_code"], plan["country_code"])
    return plan["location"] or f"the whole of {country_name}"


def last_fetch_notes(state: dict) -> list[str]:
    """Notes written only when no further fetch will follow."""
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
    """Search Adzuna and keep the relevant postings.

    Args:
        state: the graph state.

    Returns:
        The state fields that change.
    """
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


MIN_RELEVANT_POSTINGS = 30  # fewer than this after a fetch -> broaden the search
MAX_BROADEN_ATTEMPTS = 2


def postings_needed(state: dict) -> int:
    """Say how many postings count as enough.

    Args:
        state: the graph state.

    Returns:
        The number.
    """
    target = (state.get("search_plan") or {}).get("target_postings", MIN_RELEVANT_POSTINGS)
    return min(MIN_RELEVANT_POSTINGS, target)


def route_after_fetch(state: dict) -> str:
    """Decide what follows a fetch.

    Args:
        state: the graph state.

    Returns:
        "enough", "broaden", "continue_with_few" or "fail".
    """
    count = len(state.get("postings", []))
    if count >= postings_needed(state):
        return "enough"
    # Broadening cannot fix an outage or a bad key.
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
    """Ask the model to widen the search plan.

    Args:
        state: the graph state.

    Returns:
        The state fields that change.
    """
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
