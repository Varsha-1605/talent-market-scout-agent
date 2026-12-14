import json

from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.types import Send

from talent_scout import prompts
from talent_scout.exchange_rates import get_rate
from talent_scout.fetching.postings import employer_key, has_advertised_pay, normalise_text
from talent_scout.fetching.tools import (
    HistogramReport,
    fetch_salary_histogram,
)
from talent_scout.llm import get_structured_model
from talent_scout.market_stats import compute_recency, compute_salary_stats, convert_histogram, top_employers
from talent_scout.models import (
    BatchAnalysis,
    SkillGroups,
)
from talent_scout.salary import (
    LOCAL_CURRENCY,
    PERIOD_CUTOFFS,
    default_currency,
    normalise_salary,
    parse_pay_quote,
    quote_appears_in_posting,
)
from talent_scout.settings import (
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
from talent_scout.wording import count_of, pick_verb

MIN_DAYS_FOR_RECENCY = 15  # a window of 14 days or less says nothing about how recent hiring is


def recency_note(state: dict) -> str | None:
    """Why posting dates say nothing about hiring pace, or None."""
    if state.get("postings_trimmed"):
        return "Not reported: only the most recent postings were kept, so their dates don't show the hiring pace."
    days = state["search_plan"].get("max_days_old")
    if days is not None and days < MIN_DAYS_FOR_RECENCY:
        return f"Not reported: the search covered only the last {days} days."
    return None


async def compute_market_stats(state: dict) -> dict:
    """Compute pay, recency, employers and market-wide figures.

    Args:
        state: the graph state.

    Returns:
        The state fields that change.
    """
    # Runs once, after the last fetch, so the histogram covers the same area as the final postings.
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
    """Split the postings into parallel batches.

    Args:
        state: the graph state.

    Returns:
        One Send per batch.
    """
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
    """One model call; returns analyses by posting id."""
    model = get_structured_model(BatchAnalysis, use_fast_model=ANALYSIS_USES_FAST_MODEL)
    result: BatchAnalysis = await model.ainvoke(
        [SystemMessage(prompts.ANALYSE_BATCH), HumanMessage(json.dumps(postings, ensure_ascii=False))]
    )
    sent_ids = {posting["id"] for posting in postings}
    return {entry.posting_id: entry.model_dump() for entry in result.postings if entry.posting_id in sent_ids}


async def analyse_batch(batch: dict) -> dict:
    """Read skills, work mode, seniority and pay from one batch.

    Args:
        batch: the batch number and its postings.

    Returns:
        The batch's results; a failure is reported in them.
    """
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
    """Combine the batches into skill, share and pay statistics.

    Args:
        state: the graph state.

    Returns:
        The state fields that change.
    """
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
    """Choose one display name per skill, checking the model's synonym groups."""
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
    """Pay statistics, adding pay quoted in the ad where Adzuna gives none."""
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


async def finish_with_error(state: dict) -> dict:
    """End the run with a clear message.

    Args:
        state: the graph state.

    Returns:
        The state fields that change.
    """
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
