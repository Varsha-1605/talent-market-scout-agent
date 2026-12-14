import re

from talent_scout.analysis.skills import seniority_level
from talent_scout.brief_rules import (
    DEMAND_WINDOW_DAYS,
    HIGH_DEMAND_MARKET_SIZE,
    LOW_DEMAND_MARKET_SIZE,
    MEDIUM_CONFIDENCE_MIN_POSTINGS,
    MIN_PAY_POSTINGS_FOR_SPREAD,
    NARROW_PAY_SPREAD,
    WIDE_PAY_SPREAD,
    cap_skill_confidence,
    choose_salary_band,
    confidence_for,
    demand_level,
    spread_level,
)
from talent_scout.fetching.postings import is_relevant
from talent_scout.text_formatting import count_of, pick_verb

CURRENCY_SIGNS = {"USD": "$", "GBP": "£", "EUR": "€"}
MAX_SKILL_FACTS = 8
MIN_POSTINGS_FOR_SKILL_FACT = 2
MAX_LEAD_SKILLS = 5
MIN_LEAD_SKILLS = 3
MIN_POSTINGS_FOR_RECOMMENDATION = MEDIUM_CONFIDENCE_MIN_POSTINGS  # 15
SMALL_NUMBER_LIMIT = 10  # counting numbers 0-10 ("top 5", "2–3") are always allowed
SENIORITY_ORDER = ["entry", "mid", "senior"]

FETCHED = "fetched_postings"
MARKET = "adzuna_market"


def format_money(amount: float, currency: str) -> str:
    """Write an amount the way the brief prints it.

    Args:
        amount: the figure.
        currency: "INR" or "USD".

    Returns:
        Lakh for INR, else thousands, e.g. "$95,000".
    """
    if currency == "INR":
        lakh = round(amount / 100_000, 1)
        return f"₹{lakh:g} lakh"
    rounded = round(amount, -3)
    sign = CURRENCY_SIGNS.get(currency)
    return f"{sign}{rounded:,.0f}" if sign else f"{currency} {rounded:,.0f}"


def format_range(low: float, high: float, currency: str) -> str:
    """A money range, or one value when both ends print the same."""
    low_text, high_text = format_money(low, currency), format_money(high, currency)
    if low_text == high_text:
        return low_text
    if currency == "INR":
        return f"{low_text.removesuffix(' lakh')}–{high_text.removeprefix('₹')}"
    return f"{low_text}–{high_text}"


def advertised_pay_sentence(ranges: list[dict], currency: str) -> str:
    """Describe each posting's own pay range.

    Args:
        ranges: low and high of each posting.
        currency: "INR" or "USD".

    Returns:
        One sentence.
    """
    listed = " and ".join(format_range(entry["low"], entry["high"], currency) for entry in ranges)
    return f"{count_of(len(ranges), 'posting')} {pick_verb(len(ranges), 'discloses', 'disclose')} pay: {listed} a year."


def format_percent(share: float) -> str:
    """Write a share as a whole percentage.

    Args:
        share: between 0 and 1.

    Returns:
        E.g. "42%".
    """
    return f"{round(share * 100)}%"


def format_count(count: int) -> str:
    """Write a count with commas.

    Args:
        count: the number.

    Returns:
        E.g. "1,234".
    """
    return f"{count:,}"


def display_role(role: str) -> str:
    """Capitalise a role typed in lower case.

    Args:
        role: the role as written.

    Returns:
        The role for headings.
    """
    return role if any(char.isupper() for char in role) else role.title()


def stated_counts(shares: dict | None) -> dict[str, int]:
    """Postings per stated work mode or seniority, without "unknown"."""
    return {value: entry["postings"] for value, entry in (shares or {}).items() if value != "unknown"}


def add_fact(
    facts: list[dict], topic: str, statement: str, postings: int, basis: str, confidence: str, source: str
) -> None:
    facts.append(
        {
            "id": len(facts) + 1,
            "topic": topic,
            "statement": statement,
            "postings": postings,
            "basis": basis,
            "confidence": confidence,
            "source": source,
        }
    )


def build_facts(state: dict) -> list[dict]:
    """List the numbered facts the model may use.

    Args:
        state: the graph state.

    Returns:
        The facts.
    """
    stats = state["market_stats"]
    fetched = stats["fetched_postings"]
    currency = stats["currency"]
    count = fetched["count"]
    analysed = state.get("postings_analysed", count)
    plan = state["search_plan"]
    main_title = plan["title_variants"][0]
    days = plan["max_days_old"]
    area = state["data_area"]
    facts: list[dict] = []
    # Facts are market findings only: how we ran the search ("we analysed N postings") is not one.

    market_size = stats["adzuna_market"].get("market_size")
    if market_size is not None:
        add_fact(
            facts,
            "demand",
            f"Adzuna lists {count_of(market_size, 'open job')} matching '{main_title}' in {area}, posted in the last "
            f"{days} days (market-wide count).",
            market_size,
            "open jobs on Adzuna",
            confidence_for(market_size),
            MARKET,
        )

    recency = fetched["recency"]
    if not recency.get("note") and recency["median_age_days"] is not None:
        add_fact(
            facts,
            "recency",
            f"Within the searched {days}-day window, {format_percent(recency['share_last_7_days'])} of the analysed "
            "postings "
            f"({format_count(recency['posted_last_7_days'])}) "
            f"{pick_verb(recency['posted_last_7_days'], 'was', 'were')} "
            f"posted in the last 7 days; the median posting is {count_of(round(recency['median_age_days']), 'day')} "
            "old.",
            count,
            "postings",
            confidence_for(count),
            FETCHED,
        )

    pay = fetched["pay"]
    band = choose_salary_band(pay)
    if band["available"]:
        if band["advertised_ranges"]:
            statement = advertised_pay_sentence(band["advertised_ranges"], currency)
        else:
            money = {key: format_money(band[key], currency) for key in ("low", "median", "high")}
            statement = (
                f"Disclosed annual pay: median {money['median']}; the middle 50% earn {money['low']} to "
                f"{money['high']} ({count_of(band['disclosed'], 'salary', 'salaries')}, each employer's repeats "
                "counted once)."
            )
            if band["disclosed"] >= MIN_PAY_POSTINGS_FOR_SPREAD:
                statement += f" The pay spread is {format_percent(pay['pay_spread'])} of the median."
        add_fact(
            facts,
            "pay",
            statement,
            band["disclosed"],
            "salaries (each employer's repeats counted once)",
            band["confidence"],
            FETCHED,
        )

    add_fact(
        facts,
        "pay_disclosure",
        f"{format_count(pay['disclosed_postings'])} of {count_of(pay['postings'], 'competing posting')} "
        f"({format_percent(pay['disclosure_share'])}) "
        f"{'shows' if 1 in (pay['disclosed_postings'], pay['postings']) else 'show'} pay.",
        count,
        "postings",
        confidence_for(count),
        FETCHED,
    )

    skill_facts = [s for s in state.get("skill_counts", []) if s["postings"] >= MIN_POSTINGS_FOR_SKILL_FACT]
    for skill in skill_facts[:MAX_SKILL_FACTS]:
        add_fact(
            facts,
            "skills",
            f"{skill['skill']} is asked for in {format_count(skill['postings'])} of {count_of(analysed, 'posting')} "
            f"({format_percent(skill['share'])}).",
            skill["postings"],
            f"postings asking for {skill['skill']}",
            cap_skill_confidence(confidence_for(skill["postings"]), skill["share"]),
            FETCHED,
        )

    # Seniority is not a fact for the model: Python writes it from a template (seniority_sentence).
    stated = stated_counts(state.get("work_mode_shares"))
    stated_total = sum(stated.values())
    if stated_total >= MEDIUM_CONFIDENCE_MIN_POSTINGS:  # fewer: data_limits() says so
        parts = ", ".join(
            f"{value} {format_percent(n / stated_total)}"
            for value, n in sorted(stated.items(), key=lambda item: -item[1])
        )
        add_fact(
            facts,
            "work_mode",
            f"Of the {format_count(stated_total)} postings that state a work mode: {parts}.",
            stated_total,
            "postings that state a work mode",
            confidence_for(stated_total),
            FETCHED,
        )

    match = state.get("requested_work_mode_matches")
    if match:
        stated_total = sum(stated_counts(state.get("work_mode_shares")).values())
        add_fact(
            facts,
            "requested_work_mode",
            f"{format_count(match['postings'])} of {count_of(analysed, 'posting')} "
            f"{'is' if 1 in (match['postings'], analysed) else 'are'} {match['requested']}, as requested.",
            stated_total,
            "postings that state a work mode",
            confidence_for(stated_total),
            FETCHED,
        )

    # Top employers are not a fact for the model: the employers table in the brief covers them.

    histogram = stats["adzuna_market"].get("salary_histogram")
    if histogram and histogram["total_jobs"]:
        buckets = histogram["buckets"]
        biggest = max(range(len(buckets)), key=lambda i: buckets[i]["jobs"])
        add_fact(
            facts,
            "market_pay",
            f"Adzuna's salary histogram covers {count_of(histogram['total_jobs'], 'job')} (not limited to the searched "
            "dates), including Adzuna's own estimates; the largest group "
            f"({count_of(buckets[biggest]['jobs'], 'job')}) is in the "
            f"{histogram_bracket(buckets, biggest, currency)} bracket. Context only, not the recommended band.",
            histogram["total_jobs"],
            "jobs in Adzuna's salary histogram",
            confidence_for(histogram["total_jobs"]),
            MARKET,
        )
    return facts


HISTOGRAM_NOTE = (
    "Adzuna's salary histogram can't be filtered by date and counts its own set of jobs, so its total "
    "differs from the open-job count."
)


def histogram_bracket(buckets: list[dict], index: int, currency: str) -> str:
    """Put one salary histogram bracket into words.

    Args:
        buckets: the histogram brackets, lowest first.
        index: which bracket.
        currency: "INR" or "USD".

    Returns:
        E.g. "$100,000 to $120,000".
    """
    low = buckets[index]["from"]
    if index + 1 == len(buckets):
        return f"{format_money(low, currency)} and above"
    high = format_money(buckets[index + 1]["from"], currency)
    return f"up to {high}" if low <= 0 else f"{format_money(low, currency)} to {high}"


def seniority_sentence(state: dict) -> dict | None:
    """Write the seniority finding from a fixed template.

    Args:
        state: the graph state.

    Returns:
        The sentence with its count and confidence, or None.
    """
    stated = stated_counts(state.get("seniority_shares"))
    total = sum(stated.values())
    requested = seniority_level(state.get("seniority"))
    if requested:
        if not total:
            text = (
                f"No posting states a level, so we can't tell how many are {requested}-level, the level you asked for."
            )
        elif not stated.get(requested):
            text = (
                f"None of the {count_of(total, 'posting')} that {pick_verb(total, 'states', 'state')} a level "
                f"{pick_verb(total, 'is', 'are')} {requested}-level, the level you asked for."
            )
        else:
            matching = stated[requested]
            share = matching / total
            text = (
                f"{'Only ' if share < 0.5 else ''}{format_count(matching)} of the {count_of(total, 'posting')} "
                f"that {pick_verb(total, 'states', 'state')} a level ({format_percent(share)}) "
                f"{'is' if 1 in (matching, total) else 'are'} {requested}-level, the level you asked for."
            )
    elif total >= MEDIUM_CONFIDENCE_MIN_POSTINGS:
        level, n = max(stated.items(), key=lambda item: item[1])
        text = (
            f"Of the {format_count(total)} postings that state a level, {format_count(n)} "
            f"({format_percent(n / total)}) are {level}."
        )
    else:
        return None
    return {"text": text, "postings": total, "confidence": confidence_for(total), "requested": bool(requested)}


def recommend_job_title(state: dict) -> dict:
    """Pick the planned title most postings use.

    Args:
        state: the graph state.

    Returns:
        The job title recommendation.
    """
    postings = state["postings"]
    # Titles added later by broadening were not approved, so they are not recommended.
    # The main title (the first) wins a tie.
    variants = (state.get("approved_plan") or state["search_plan"])["title_variants"]
    main_title = variants[0]
    counts = {variant: sum(1 for p in postings if is_relevant(p["title"], [variant])) for variant in variants}
    title, used = max(counts.items(), key=lambda item: item[1])
    if used < MIN_POSTINGS_FOR_RECOMMENDATION:
        return {
            "available": False,
            "title": None,
            "postings": used,
            "out_of": len(postings),
            "confidence": None,
            "note": f"No title in the approved plan is used by {MIN_POSTINGS_FOR_RECOMMENDATION} or more postings.",
        }
    return {
        "available": True,
        "title": title,
        "postings": used,
        "out_of": len(postings),
        "confidence": confidence_for(used),
        "note": f"This count partly reflects the search plan: more pages were fetched for the main title, {main_title}."
        if title == main_title
        else None,
    }


def seniority_caveat(state: dict) -> str | None:
    """Says which way the band is likely off when most postings are another level."""
    requested = seniority_level(state.get("seniority"))
    stated = stated_counts(state.get("seniority_shares"))
    total = sum(stated.values())
    if not requested or total < MEDIUM_CONFIDENCE_MIN_POSTINGS:
        return None
    dominant, n = max(stated.items(), key=lambda item: item[1])
    if dominant == requested or n / total <= 0.5:
        return None
    direction = "above" if SENIORITY_ORDER.index(dominant) > SENIORITY_ORDER.index(requested) else "below"
    return (
        f"Most postings that state a level are {dominant}-level ({format_percent(n / total)} of "
        f"{format_count(total)}), so this band likely sits {direction} {requested}-level pay."
    )


def recommend_salary_band(state: dict) -> dict:
    """Recommend a salary band from disclosed pay.

    Args:
        state: the graph state.

    Returns:
        The salary band recommendation.
    """
    band = choose_salary_band(state["market_stats"]["fetched_postings"]["pay"])
    currency = state["market_stats"]["currency"]
    if not band["available"]:
        return {
            "status": "none",
            "display": "Not enough disclosed pay for a salary band.",
            "low": None,
            "median": None,
            "high": None,
            "currency": currency,
            "disclosed": 0,
            "advertised_ranges": [],
            "confidence": None,
            "note": band["note"],
            "caveat": None,
        }
    if band["advertised_ranges"]:
        status = "advertised"
        display = advertised_pay_sentence(band["advertised_ranges"], currency)
    else:
        status = "indicative" if band["confidence"] == "Low" else "recommended"
        display = (
            f"{format_money(band['low'], currency)} – {format_money(band['high'], currency)} a year "
            f"(middle 50%; median {format_money(band['median'], currency)}), from "
            f"{count_of(band['disclosed'], 'disclosed salary', 'disclosed salaries')} (each employer's repeats counted "
            "once)."
        )
    return {
        "status": status,
        "display": display,
        "low": band["low"],
        "median": band["median"],
        "high": band["high"],
        "currency": currency,
        "advertised_ranges": band["advertised_ranges"],
        "disclosed": band["disclosed"],
        "confidence": band["confidence"],
        "note": band["note"],
        "caveat": None if status == "advertised" else seniority_caveat(state),
    }


def recommend_lead_skills(state: dict) -> dict:
    """Pick the skills to lead the job description with.

    Args:
        state: the graph state.

    Returns:
        The lead skills recommendation.
    """
    naming = state.get("postings_with_skills", 0)
    analysed = state.get("postings_analysed", len(state["postings"]))
    skills = [s for s in state.get("skill_counts", []) if s["postings"] >= MIN_POSTINGS_FOR_SKILL_FACT][
        :MAX_LEAD_SKILLS
    ]
    if naming < MIN_POSTINGS_FOR_RECOMMENDATION or len(skills) < MIN_LEAD_SKILLS:
        # Not a recommendation, but the top mentions are still shown as directional.
        return {
            "available": False,
            "skills": [{"skill": s["skill"], "postings": s["postings"]} for s in skills],
            "postings_naming_skills": naming,
            "out_of": analysed,
            "confidence": "Low",
            "note": f"Directional only: {format_count(naming)} of {count_of(analysed, 'posting')} "
            f"{'names' if 1 in (naming, analysed) else 'name'} a concrete "
            f"skill, fewer than the {MIN_POSTINGS_FOR_RECOMMENDATION} needed for a recommendation.",
        }
    confidence = cap_skill_confidence(confidence_for(naming), skills[0]["share"])
    return {
        "available": True,
        "skills": [{"skill": s["skill"], "postings": s["postings"]} for s in skills],
        "postings_naming_skills": naming,
        "out_of": analysed,
        "confidence": confidence,
        "note": None,
    }


def data_limits(state: dict) -> list[str]:
    """Say what the data cannot tell.

    Args:
        state: the graph state.

    Returns:
        Plain sentences.
    """
    analysed = state.get("postings_analysed", len(state["postings"]))
    work_modes = sum(stated_counts(state.get("work_mode_shares")).values())
    levels = sum(stated_counts(state.get("seniority_shares")).values())
    pay = state["market_stats"]["fetched_postings"]["pay"]
    with_skills = state.get("postings_with_skills", 0)
    limits = [
        (
            "Adzuna gives only the first 500 characters or so of each ad, so skills, work mode and seniority are "
            f"under-counted: {format_count(with_skills)} of {count_of(analysed, 'posting')} "
            f"{'names' if 1 in (with_skills, analysed) else 'name'} a concrete skill, {format_count(work_modes)} "
            f"{pick_verb(work_modes, 'states', 'state')} a work mode and {format_count(levels)} "
            f"{pick_verb(levels, 'states', 'state')} a seniority level."
        ),
    ]
    if work_modes < MEDIUM_CONFIDENCE_MIN_POSTINGS:
        limits.append("Too few postings state a work mode to report work-mode shares.")
    if levels < MEDIUM_CONFIDENCE_MIN_POSTINGS:
        limits.append("Too few postings state a seniority level to report seniority shares.")
    if pay["excluded_predicted"]:
        limits.append(
            f"{count_of(pay['excluded_predicted'], 'posting')} {pick_verb(pay['excluded_predicted'], 'shows', 'show')} "
            f"only Adzuna's salary estimate; {pick_verb(pay['excluded_predicted'], 'it is', 'these are')} left out of "
            "all pay figures."
        )
    days = state["search_plan"]["max_days_old"]
    if days != DEMAND_WINDOW_DAYS:
        limits.append(
            f"Demand level is set for a {DEMAND_WINDOW_DAYS}-day window; this run used {count_of(days, 'day')}."
        )
    limits.append("Adzuna counts job postings (demand), not available candidates (supply).")
    return limits


def outlook_signals(state: dict) -> tuple[dict, list[dict]]:
    """Measure the outlook's signals.

    Args:
        state: the graph state.

    Returns:
        The level of each signal, and a readable list of them.
    """
    stats = state["market_stats"]
    market_size = stats["adzuna_market"].get("market_size")
    pay = stats["fetched_postings"]["pay"]
    demand = demand_level(market_size)
    spread = spread_level(pay["pay_spread"], pay["disclosed"])
    if spread == "unknown":
        disclosed = pay["disclosed"]
        spread_value = f"unknown: only {count_of(disclosed, 'disclosed salary', 'disclosed salaries')}"
    else:
        spread_value = (
            f"{format_percent(pay['pay_spread'])} of the median, from {format_count(pay['disclosed'])} disclosed "
            "salaries"
        )
    signals = [
        {
            "name": f"Demand (open jobs on Adzuna, last {state['search_plan']['max_days_old']} days)",
            "value": count_of(market_size, "job") if market_size is not None else "unknown",
            "level": demand,
            "thresholds": (
                f"high at {format_count(HIGH_DEMAND_MARKET_SIZE)} or more; low below "
                f"{format_count(LOW_DEMAND_MARKET_SIZE)}"
            ),
            "source": MARKET,
        },
        {
            "name": "Pay spread (middle 50% ÷ median)",
            "value": spread_value,
            "level": spread,
            "thresholds": (
                f"wide at {format_percent(WIDE_PAY_SPREAD)} or more; "
                f"narrow below {format_percent(NARROW_PAY_SPREAD)}; "
                f"needs {MIN_PAY_POSTINGS_FOR_SPREAD} disclosed salaries"
            ),
            "source": FETCHED,
        },
    ]
    return {"demand": demand, "pay_spread": spread}, signals


def required_outlook_values(state: dict) -> list[str]:
    """List the values the outlook reason must cite.

    Args:
        state: the graph state.

    Returns:
        The values as text.
    """
    stats = state["market_stats"]
    pay = stats["fetched_postings"]["pay"]
    values = []
    if stats["adzuna_market"].get("market_size") is not None:
        values.append(format_count(stats["adzuna_market"]["market_size"]))
    if spread_level(pay["pay_spread"], pay["disclosed"]) == "unknown":
        values.append(format_count(pay["disclosed"]))
    else:
        values.append(format_percent(pay["pay_spread"]))
    return values


def fallback_outlook_reason(state: dict, label: str) -> str:
    """Write the outlook reason when the model's fails its checks.

    Args:
        state: the graph state.
        label: the outlook label.

    Returns:
        One sentence.
    """
    stats = state["market_stats"]
    pay = stats["fetched_postings"]["pay"]
    size = stats["adzuna_market"].get("market_size")
    demand = f"{count_of(size, 'open job')} is {demand_level(size)} demand" if size is not None else "demand is unknown"
    if spread_level(pay["pay_spread"], pay["disclosed"]) == "unknown":
        spread = (
            "the pay spread is unknown with only "
            f"{count_of(pay['disclosed'], 'disclosed salary', 'disclosed salaries')}"
        )
    else:
        spread = (
            f"the pay spread is {format_percent(pay['pay_spread'])} "
            f"({spread_level(pay['pay_spread'], pay['disclosed'])})"
        )
    return f"{label}: {demand}, and {spread}."


NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def numbers_in(text: str) -> list[str]:
    return [token.rstrip(",") for token in NUMBER.findall(text)]


def number_value(token: str) -> float:
    return float(token.replace(",", ""))


def allowed_numbers(texts: list[str]) -> set[float]:
    """Collect every number the model may repeat.

    Args:
        texts: the facts and signals.

    Returns:
        The numbers.
    """
    return {number_value(token) for text in texts for token in numbers_in(text)}


def check_numbers_in_text(text: str, allowed: set[float]) -> list[str]:
    """Find numbers that are not in the facts.

    Args:
        text: the model's text.
        allowed: numbers from the facts.

    Returns:
        The unknown numbers; 0 to 10 always pass.
    """
    return [
        token
        for token in numbers_in(text)
        if number_value(token) not in allowed and number_value(token) > SMALL_NUMBER_LIMIT
    ]
