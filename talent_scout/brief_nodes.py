"""The last two nodes: decide_outlook (Python rule) and write_brief (facts -> draft -> checks -> assembly)."""

import re
import time
from datetime import UTC, datetime
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from talent_scout import brief_rules, prompts
from talent_scout.brief_facts import (
    HISTOGRAM_NOTE,
    MIN_POSTINGS_FOR_RECOMMENDATION,
    allowed_numbers,
    build_facts,
    check_numbers_in_text,
    data_limits,
    display_role,
    fallback_outlook_reason,
    histogram_bracket,
    outlook_signals,
    recommend_job_title,
    recommend_lead_skills,
    recommend_salary_band,
    required_outlook_values,
    seniority_sentence,
)
from talent_scout.brief_rules import cap_at_medium, confidence_for, lowest_confidence
from talent_scout.llm import get_structured_model
from talent_scout.models import BriefDraft, MarketBrief
from talent_scout.nodes import postings_needed
from talent_scout.wording import count_of, singular_basis

OUTLOOK_RULE = (
    "Hard to fill = high demand and a wide pay spread; Favourable = low demand and a pay spread that is not wide; "
    "Competitive = everything else."
)
# A request detail the client named must appear in the insights; Python adds it if the model leaves it out.
# (Seniority never goes to the model: Python writes it from a template, see seniority_sentence.)
MUST_COVER_TOPICS = ("requested_work_mode",)
# Insights on these use the fact's exact sentence, so its qualification can't be dropped or embellished.
VERBATIM_TOPICS = ("requested_work_mode", "recency")
# Claims our data can't support (short extracts, one job site); a draft using them is asked again.
OVERCLAIM = re.compile(r"\b(comprehensive|exhaustive)\b", re.IGNORECASE)
SIGNAL_NAMES = {"demand": "demand", "pay_spread": "pay spread"}
# Added by Python to any insight using Adzuna's market-wide salary data that doesn't already say so.
MARKET_PAY_CAVEAT = "Adzuna's market-wide salary data includes its own salary estimates."


async def decide_outlook(state: dict) -> dict:
    """Exactly one hiring outlook, decided by the fixed rule in brief_rules.decide_outlook (the model only explains it).

    Its confidence follows the number of postings analysed, with the same thresholds as the insights,
    and is at most Medium when a signal is unknown.
    """
    levels, signals = outlook_signals(state)
    label = brief_rules.decide_outlook(levels)
    analysed = state.get("postings_analysed", len(state["postings"]))
    confidence = confidence_for(analysed)
    confidence_note = None
    missing = [SIGNAL_NAMES[name] for name, level in levels.items() if level == "unknown"]
    if missing:
        confidence = cap_at_medium(confidence)
        confidence_note = f"Missing signal: {' and '.join(missing)}, so confidence is at most Medium."
    return {
        "outlook": {
            "label": label,
            "confidence": confidence,
            "confidence_note": confidence_note,
            "postings": analysed,
            "signals": signals,
            "rule": OUTLOOK_RULE,
        },
        "notes": [
            f"Outlook: {label}, {confidence} confidence (demand {levels['demand']}, pay spread {levels['pay_spread']})."
        ],
    }


def low_confidence_reason(state: dict) -> str:
    """The reason for a Low-confidence outlook, written by Python so that it always says so."""
    outlook = state["outlook"]
    evidence = f"only {count_of(outlook['postings'], 'posting')}"
    market_size = state["market_stats"]["adzuna_market"].get("market_size")
    if market_size is not None:
        evidence += f" and {count_of(market_size, 'open job')}"
    return f"{outlook['label']} (Low confidence): {evidence}, so this is directional only."


def brief_prompt_input(state: dict, facts: list[dict], recommendations: dict) -> str:
    lines = [
        f"Role: {display_role(state['role'])}",
        f"Requested location: {state['request']['location']}",
        f"Data covers: {state['data_area']}",
        "",
        "Facts (use only these numbers):",
    ]
    lines += [
        f"[{fact['id']}] ({fact['topic']}; {fact['source']}; confidence {fact['confidence']}; "
        f"{fact['postings']} {fact['basis']}) {fact['statement']}"
        for fact in facts
    ]
    outlook = state["outlook"]
    lines += ["", f"Outlook label (already decided): {outlook['label']}", f"Rule: {outlook['rule']}", "Signals:"]
    lines += [
        f"- {signal['name']}: {signal['value']} -> {signal['level']} (thresholds: {signal['thresholds']}; "
        f"{signal['source']})"
        for signal in outlook["signals"]
    ]
    band = recommendations["salary_band"]
    lines += [
        "",
        "Already in the brief as structured recommendations (do not repeat them as action points):",
        f"- job title: {recommendations['job_title']['title'] or 'none'}",
        f"- salary band: {band['status']}",
        f"- lead skills: {', '.join(s['skill'] for s in recommendations['lead_skills']['skills']) or 'none'}",
    ]
    return "\n".join(lines)


def draft_problems(draft: BriefDraft, allowed: set[float], required: list[str]) -> dict[str, list[str]]:
    """Per part of the draft: numbers not in the facts; for the outlook reason, also actual values it fails to cite."""
    parts = {"summary": draft.summary, "outlook_reason": draft.outlook_reason}
    parts.update({f"insight {n}": insight.text for n, insight in enumerate(draft.insights, start=1)})
    parts.update({f"action point {n}": point.text for n, point in enumerate(draft.action_points, start=1)})
    problems = {name: check_numbers_in_text(text, allowed) for name, text in parts.items()}
    for name, text in parts.items():
        problems[name] += [f"claims '{word}'" for word in OVERCLAIM.findall(text)]
    missing = [value for value in required if value not in draft.outlook_reason]
    problems["outlook_reason"] += [f"does not cite {value}" for value in missing]
    return {name: bad for name, bad in problems.items() if bad}


def assemble_summary(model_summary: str, seniority: dict | None) -> str:
    """The model's 2 sentences on demand and pay, plus Python's seniority sentence when a seniority was requested."""
    if seniority and seniority["requested"]:
        return f"{model_summary.strip()} {seniority['text']}"
    return model_summary.strip()


def fallback_summary(facts: list[dict]) -> str:
    """Python's own 2 sentences (demand, then pay), used if the model's summary fails the checks."""
    by_topic = {fact["topic"]: fact["statement"] for fact in facts}
    return f"{by_topic.get('demand', 'Adzuna gave no market-wide count of open jobs.')} {by_topic['pay_disclosure']}"


def seniority_insight(seniority: dict) -> dict:
    return {
        "text": seniority["text"],
        "confidence": seniority["confidence"],
        "postings": seniority["postings"],
        "basis": "postings that state a level",
        "sources": ["fetched_postings"],
        "fact_ids": [],
    }


def cited_facts(fact_ids: list[int], facts_by_id: dict) -> list[dict]:
    return [facts_by_id[fact_id] for fact_id in fact_ids if fact_id in facts_by_id]


def add_evidence(text: str, used: list[dict]) -> dict:
    """Text plus the confidence (lowest of its facts), count and basis (its main, first-cited fact), and sources."""
    return {
        "text": text,
        "confidence": lowest_confidence([fact["confidence"] for fact in used]),
        "postings": used[0]["postings"],
        "basis": singular_basis(used[0]["basis"]) if used[0]["postings"] == 1 else used[0]["basis"],
        "sources": sorted({fact["source"] for fact in used}),
        "fact_ids": [fact["id"] for fact in used],
    }


async def draft_and_check(
    state: dict, facts: list[dict], recommendations: dict
) -> tuple[BriefDraft, dict[str, list[str]], list[str]]:
    """Ask the model for the draft and check its numbers; ask once more if the check fails.

    Returns (draft, problems still left per part of the draft, notes).
    """
    outlook = state["outlook"]
    allowed = allowed_numbers(
        [fact["statement"] for fact in facts] + [f"{s['value']} {s['thresholds']}" for s in outlook["signals"]]
    )
    required = required_outlook_values(state)

    def problems_in(draft: BriefDraft) -> dict[str, list[str]]:
        problems = draft_problems(draft, allowed, required)
        if python_writes_reason(outlook):  # the model's reason is not used, so it is not checked
            problems.pop("outlook_reason", None)
        return problems

    model = get_structured_model(BriefDraft)
    messages = [
        SystemMessage(prompts.WRITE_BRIEF),
        HumanMessage(brief_prompt_input(state, facts, recommendations)),
    ]
    draft: BriefDraft = await model.ainvoke(messages)
    problems = problems_in(draft)
    if not problems:
        return draft, problems, []
    listed = "; ".join(f"{part}: {', '.join(bad)}" for part, bad in problems.items())
    messages += [
        AIMessage(draft.model_dump_json()),
        HumanMessage(
            f"Problems: {listed}. Rewrite the brief using only numbers copied exactly from the facts and signals, "
            "and make the outlook reason cite the signals' actual values. Do not calculate new numbers."
        ),
    ]
    draft = await model.ainvoke(messages)
    note = f"Number check failed on the first draft ({listed}); the model was asked once more."
    return draft, problems_in(draft), [note]


def python_writes_reason(outlook: dict) -> bool:
    """True when confidence is Low or a signal is unknown: the model can't compare an unknown value
    with a threshold."""
    return outlook["confidence"] == "Low" or bool(outlook.get("confidence_note"))


def keep_action_points(
    draft: BriefDraft, facts_by_id: dict, problems: dict[str, list[str]]
) -> tuple[list[dict], list[str]]:
    """The action points that pass the number check and rest on enough postings, plus a note per one dropped."""
    action_points, notes = [], []
    for number, point in enumerate(draft.action_points, start=1):
        used = cited_facts(point.fact_ids, facts_by_id)
        if f"action point {number}" in problems:
            notes.append(f"Dropped an action point with numbers not in the facts: {point.text}")
        elif not used:
            notes.append(f"Dropped an action point that cited no known fact: {point.text}")
        elif min(fact["postings"] for fact in used) < MIN_POSTINGS_FOR_RECOMMENDATION:
            notes.append(
                f"Dropped an action point resting on fewer than {MIN_POSTINGS_FOR_RECOMMENDATION} postings: "
                f"{point.text}"
            )
        else:
            entry = add_evidence(point.text, used)
            entry.pop("sources")
            action_points.append(entry)
    return action_points, notes


def keep_insights(
    draft: BriefDraft, facts_by_id: dict, problems: dict[str, list[str]], used_by_action_points: set[int]
) -> tuple[list[dict], list[str]]:
    """The insights that pass the checks, each with its evidence, plus a note per one dropped."""
    insights, notes = [], []
    for number, insight in enumerate(draft.insights, start=1):
        used = cited_facts(insight.fact_ids, facts_by_id)
        if f"insight {number}" in problems:
            bad = ", ".join(problems[f"insight {number}"])
            notes.append(f"Dropped an insight with numbers not in the facts ({bad}): {insight.text}")
        elif not used:
            notes.append(f"Dropped an insight that cited no known fact: {insight.text}")
        elif used[0]["id"] in used_by_action_points:
            notes.append(f"Dropped an insight that repeats an action point's fact: {insight.text}")
        elif used[0]["topic"] in VERBATIM_TOPICS:
            # the fact's exact sentence, never a paraphrase
            insights.append(add_evidence(used[0]["statement"], [used[0]]))
        else:
            text = insight.text
            if any(fact["topic"] == "market_pay" for fact in used) and "estimate" not in text.lower():
                text += " " + MARKET_PAY_CAVEAT
            insights.append(add_evidence(text, used))
    return insights, notes


def add_missing_topics(insights: list[dict], facts: list[dict], used_by_action_points: set[int]) -> list[str]:
    """Add an insight for each must-cover fact the draft left out. Returns a note per one added."""
    covered = {fact_id for insight in insights for fact_id in insight["fact_ids"]} | used_by_action_points
    notes = []
    for fact in facts:
        if fact["topic"] in MUST_COVER_TOPICS and fact["id"] not in covered:
            insights.append(add_evidence(fact["statement"], [fact]))
            subject = fact["topic"].split("_", 1)[1].replace("_", " ")
            notes.append(f"Added the requested-{subject} fact as an insight (the draft left it out).")
    return notes


def choose_outlook_reason(state: dict, draft: BriefDraft, problems: dict[str, list[str]]) -> tuple[str, list[str]]:
    """The model's reason, or Python's when confidence is Low, a signal is unknown or the checks failed."""
    outlook = state["outlook"]
    if outlook["confidence"] == "Low":
        return low_confidence_reason(state), []
    if python_writes_reason(outlook):
        return fallback_outlook_reason(state, outlook["label"]), []
    if "outlook_reason" in problems:
        note = "The outlook reason failed the checks twice, so Python wrote it from the signal values."
        return fallback_outlook_reason(state, outlook["label"]), [note]
    return draft.outlook_reason, []


async def write_brief(state: dict) -> dict:
    """Facts (Python) -> draft (model) -> number check, one re-ask -> drop what still fails -> assemble (Python)."""
    facts = build_facts(state)
    facts_by_id = {fact["id"]: fact for fact in facts}
    recommendations: dict[str, Any] = {
        "job_title": recommend_job_title(state),
        "salary_band": recommend_salary_band(state),
        "lead_skills": recommend_lead_skills(state),
    }
    draft, problems, notes = await draft_and_check(state, facts, recommendations)

    action_points, action_notes = keep_action_points(draft, facts_by_id, problems)
    recommendations["action_points"] = action_points
    used_by_action_points = {fact_id for point in action_points for fact_id in point["fact_ids"]}
    insights, insight_notes = keep_insights(draft, facts_by_id, problems, used_by_action_points)
    notes += action_notes + insight_notes + add_missing_topics(insights, facts, used_by_action_points)
    seniority = seniority_sentence(state)
    if seniority:
        insights.append(seniority_insight(seniority))

    model_summary = draft.summary
    if "summary" in problems:
        model_summary = fallback_summary(facts)
        notes.append("The summary had numbers not in the facts, so it was replaced by the demand and pay facts.")
    reason, reason_notes = choose_outlook_reason(state, draft, problems)
    notes += reason_notes
    if not problems:
        notes.append("Number check passed: every number in the brief comes from the facts.")
    band_note = recommendations["salary_band"]["note"]
    if band_note:
        notes.append(band_note)

    text = {"summary": assemble_summary(model_summary, seniority), "reason": reason}
    return assemble_brief(state, facts, recommendations, insights, text, notes)


def assemble_brief(
    state: dict, facts: list[dict], recommendations: dict, insights: list[dict], text: dict, notes: list[str]
) -> dict:
    """Put the checked parts and Python's own numbers into the finished brief."""
    run_time = time.time() - state["run_started_at"]
    processing_time = run_time - state.get("paused_seconds", 0.0)
    notes.append(f"Processing time: {processing_time:.0f} seconds (waiting at the pauses is not counted).")
    brief = MarketBrief.model_validate(
        {
            "role": display_role(state["role"]),
            "requested_location": state["request"]["location"],
            "data_area": state["data_area"],
            "data_area_note": data_area_note(state),
            "few_postings_note": few_postings_note(state),
            "generated_at": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
            "currency": state["currency"],
            "currency_source": state["currency_source"],
            "summary": text["summary"],
            "outlook": {**state["outlook"], "reason": text["reason"]},
            "recommendations": recommendations,
            "insights": insights,
            "fetched_postings": {
                **state["market_stats"]["fetched_postings"],
                "skills": state.get("skill_counts", []),
                "work_mode": state.get("work_mode_shares"),
                "seniority": state.get("seniority_shares"),
            },
            "market_wide": describe_market_wide(state),
            "exchange_rate": state["market_stats"]["exchange_rate"],
            "data_limits": data_limits(state),
            "method": describe_method(state, processing_time),
            "facts": facts,
            "run_notes": build_run_log(state, notes),
            "run_time_seconds": round(run_time, 1),
            "processing_time_seconds": round(processing_time, 1),
        }
    )
    return {"brief": brief.model_dump(), "notes": notes}


def describe_market_wide(state: dict) -> dict:
    """Adzuna's numbers with what each covers, and the histogram's brackets in words (for the page)."""
    market: dict[str, Any] = dict(state["market_stats"]["adzuna_market"])
    market["window_days"] = state["search_plan"]["max_days_old"]
    histogram = market.get("salary_histogram")
    if histogram:
        buckets = histogram["buckets"]
        labelled = [
            bucket | {"label": histogram_bracket(buckets, i, state["currency"])} for i, bucket in enumerate(buckets)
        ]
        market["salary_histogram"] = histogram | {"buckets": labelled, "note": HISTOGRAM_NOTE}
    return market


def few_postings_note(state: dict) -> str | None:
    """Plain words when the run went on with fewer postings than it needs."""
    count = len(state["postings"])
    if count >= postings_needed(state):
        return None
    attempts = state.get("broaden_attempts", 0)
    found = f"Only {count_of(count, 'posting')} found"
    if attempts:
        found += f" after {count_of(attempts, 'broader search', 'broader searches')}"
    return f"{found}; treat findings as directional."


def data_area_note(state: dict) -> str | None:
    """Plain words when the data covers a wider area than the user asked for."""
    asked = state["request"]["location"]
    if state["data_area"].casefold() in (asked.casefold(), state.get("location", "").casefold()):
        return None
    return f"There were too few postings in {asked}, so the search was widened: the data covers {state['data_area']}."


def describe_method(state: dict, processing_time: float) -> dict:
    """The client-facing "How this brief was made": short and in plain words."""
    pay = state["market_stats"]["fetched_postings"]["pay"]
    plan = state["search_plan"]
    return {
        "questions_and_answers": [
            {"question": question, "answer": answer or "(no answer)"}
            for question, answer in zip(state.get("clarifying_questions") or [], state.get("clarifying_answers") or [])
        ],
        "assumptions": state.get("assumptions", []),
        "plan_edits": state.get("plan_changes") or [],
        "plan_edits_raw": state.get("plan_edits") or [],
        "titles_searched": plan["title_variants"],
        "days": plan["max_days_old"],
        "area_covered": state["data_area"],
        "broadening_attempts": state.get("broaden_attempts", 0),
        "postings_analysed": state.get("postings_analysed", len(state["postings"])),
        "repeated_ads_collapsed": len(state.get("repeated_ad_ids") or []),
        "pay_sources": {
            "adzuna_salary_fields": pay["disclosed_postings"] - pay["disclosed_from_text"],
            "ad_text": pay["disclosed_from_text"],
            "adzuna_estimates_left_out": pay["excluded_predicted"],
            "duplicates_collapsed": pay["duplicates_collapsed"],
        },
        "cache_used": bool(state["request"].get("use_cache", True)),
        "processing_time_seconds": round(processing_time),
    }


def build_run_log(state: dict, brief_notes: list[str]) -> list[str]:
    """The full technical log (brief.json only): every node's notes, Adzuna calls, retries, cache and checks."""
    lines = []
    for question, answer in zip(state.get("clarifying_questions") or [], state.get("clarifying_answers") or []):
        lines.append(f"Asked: {question} Answer: {answer or '(no answer)'}")
    lines.append(f"Plan edits: {'; '.join(state['plan_edits']) if state.get('plan_edits') else 'none'}.")
    lines += [f"Assumption: {assumption}" for assumption in state.get("assumptions", [])]
    cache = "on (24-hour disk cache)" if state["request"].get("use_cache", True) else "off"
    lines.append(
        f"Adzuna: {state.get('adzuna_calls_used', 0)} calls, {state.get('cache_hits', 0)} responses from the cache "
        f"(cache {cache}), {state.get('adzuna_retries', 0)} retries."
    )
    lines.append(f"Broadening attempts: {state.get('broaden_attempts', 0)}.")
    lines += state.get("notes", [])
    lines += brief_notes
    return lines
