from talent_scout.analysis.market_stats import MAX_EMPLOYERS_LISTED
from talent_scout.analysis.skills import MAX_SKILLS_LISTED
from talent_scout.brief.facts import advertised_pay_sentence, format_count, format_money, format_percent
from talent_scout.brief_rules import MIN_PAY_POSTINGS_FOR_SPREAD
from talent_scout.text_formatting import count_of, singular_basis

SOURCE_LABELS = {"fetched_postings": "postings we analysed", "adzuna_market": "Adzuna market-wide data"}


def confidence_line(entry: dict, with_source: bool = True) -> str:
    """The italic line under an insight or action point."""
    basis = singular_basis(entry["basis"]) if entry["postings"] == 1 else entry["basis"]
    text = f"*Confidence: {entry['confidence']} · {format_count(entry['postings'])} {basis}"
    if with_source:
        text += f" · Source: {' + '.join(SOURCE_LABELS[source] for source in entry['sources'])}"
    return text + "*"


def recommendations_markdown(recommendations: dict) -> list[str]:
    lines = ["## Recommendations", ""]

    title = recommendations["job_title"]
    lines += ["### Job title", ""]
    if title["available"]:
        lines.append(
            f"Use **{title['title']}**: the title {format_count(title['postings'])} of the "
            f"{format_count(title['out_of'])} postings we analysed use. *Confidence: {title['confidence']}*"
        )
        if title["note"]:
            lines += ["", f"*{title['note']}*"]
    else:
        lines.append(title["note"])

    band = recommendations["salary_band"]
    currency = band["currency"]
    heading = {
        "recommended": "Recommended salary band",
        "indicative": "Indicative salary band",
        "advertised": "Advertised pay (too few postings for a salary band)",
        "none": "Salary band",
    }
    lines += ["", f"### {heading[band['status']]}", ""]
    if band["status"] == "none":
        lines.append("Not enough disclosed pay for a salary band.")
    elif band["status"] == "advertised":
        lines.append(
            f"{advertised_pay_sentence(band['advertised_ranges'], currency)} *Confidence: {band['confidence']}*"
        )
    else:
        lines.append(
            f"**{format_money(band['low'], currency)} – {format_money(band['high'], currency)}** a year "
            f"(middle 50%; median {format_money(band['median'], currency)}), from "
            f"{count_of(band['disclosed'], 'disclosed salary', 'disclosed salaries')} (each employer's repeats counted "
            "once). "
            f"*Confidence: {band['confidence']}*"
        )
        if band["status"] == "indicative":
            lines += [
                "",
                (
                    f"> Indicative only, not a recommendation: only "
                    f"{count_of(band['disclosed'], 'disclosed salary', 'disclosed salaries')}, and a recommended "
                    f"band needs {MIN_PAY_POSTINGS_FOR_SPREAD}."
                ),
            ]
        if band["caveat"]:
            lines += ["", f"> {band['caveat']}"]

    skills = recommendations["lead_skills"]
    lines += ["", "### Skills to lead the job description with", ""]
    if skills["available"]:
        lines += [
            f"{n}. {s['skill']} ({count_of(s['postings'], 'posting')})" for n, s in enumerate(skills["skills"], start=1)
        ]
        lines += [
            "",
            (
                f"*Confidence: {skills['confidence']} · based on the {format_count(skills['postings_naming_skills'])} "
                f"of {count_of(skills['out_of'], 'posting')} that "
                f"{'names' if 1 in (skills['postings_naming_skills'], skills['out_of']) else 'name'} a concrete skill*"
            ),
        ]
    elif skills["skills"]:
        mentions = ", ".join(f"{s['skill']} ({count_of(s['postings'], 'posting')})" for s in skills["skills"])
        lines.append(f"Most mentioned: {mentions}. *{skills['note']}*")
    else:
        lines.append(skills["note"])

    if recommendations["action_points"]:
        lines += ["", "### For your job ad", ""]
        for point in recommendations["action_points"]:
            lines.append(f"- {point['text']}  \n  {confidence_line(point, with_source=False)}")
    return lines


# brief.md is for the client, so the technical run log stays in brief.json (run_notes).
def write_brief_markdown(brief: dict) -> str:
    """Write the brief as Markdown.

    Args:
        brief: the finished brief.

    Returns:
        The Markdown.
    """
    currency = brief["currency"]
    fetched = brief["fetched_postings"]
    market = brief["market_wide"]
    lines = [
        f"# Talent market brief: {brief['role']}, {brief['requested_location']}",
        "",
        (
            f"**Data covers:** {brief['data_area']} · **Postings analysed:** {format_count(fetched['count'])} · "
            f"**Pay:** annual, in {currency} · **Generated:** {brief['generated_at']}"
        ),
    ]
    if brief["few_postings_note"]:
        lines += ["", f"> **Note:** {brief['few_postings_note']}"]
    if brief["data_area_note"]:
        lines += ["", f"> **Note:** {brief['data_area_note']}"]

    lines += ["", "## Summary", "", brief["summary"]]

    outlook = brief["outlook"]
    lines += [
        "",
        f"## Hiring outlook: {outlook['label']}",
        "",
        outlook["reason"],
        "",
        f"*Confidence: {outlook['confidence']} · {count_of(outlook['postings'], 'posting')} analysed*"
        + (f" · {outlook['confidence_note']}" if outlook.get("confidence_note") else ""),
        "",
        "| Signal | Value | Level | Thresholds | Source |",
        "|---|---|---|---|---|",
    ]
    lines += [
        f"| {s['name']} | {s['value']} | {s['level']} | {s['thresholds']} | {SOURCE_LABELS[s['source']]} |"
        for s in outlook["signals"]
    ]
    lines += ["", f"*Rule: {outlook['rule']}*", ""]

    lines += recommendations_markdown(brief["recommendations"])

    lines += ["", "## Key insights", ""]
    lines += [f"- {insight['text']}  \n  {confidence_line(insight)}" for insight in brief["insights"]]

    lines += [
        "",
        "## Market-wide context (Adzuna)",
        "",
        (
            "*Adzuna's own counts and salary data for the whole market, including its salary estimates. "
            "Context only: the salary figures above come from the postings we analysed.*"
        ),
        "",
    ]
    if market.get("market_size") is not None:
        lines.append(
            f"- Open jobs matching the main title in {brief['data_area']}, posted in the last {market['window_days']} "
            f"days: {format_count(market['market_size'])}"
        )
    histogram = market.get("salary_histogram")
    if histogram:
        lines += ["", f"**Salary histogram: {count_of(histogram['total_jobs'], 'job')}.** {histogram['note']}"]
        lines += ["", "| Salary | Jobs |", "|---|---|"]
        lines += [f"| {bucket['label']} | {format_count(bucket['jobs'])} |" for bucket in histogram["buckets"]]

    lines += ["", "## Detail from the postings we analysed", ""]
    recency = fetched["recency"]
    if recency.get("note"):
        lines.append(f"- Recency: {recency['note']}")
    else:
        lines.append(
            f"- Within the searched {brief['method']['days']}-day window: "
            f"{format_percent(recency['share_last_7_days'])} posted in the last 7 days"
        )
    pay = fetched["pay"]
    lines.append(
        f"- Show pay: {format_count(pay['disclosed_postings'])} of {format_count(pay['postings'])} "
        f"({format_percent(pay['disclosure_share'])})"
    )
    for label, shares in (("Work mode", fetched.get("work_mode")), ("Seniority", fetched.get("seniority"))):
        if shares:
            parts = ", ".join(f"{value} {format_count(entry['postings'])}" for value, entry in shares.items())
            lines.append(f"- {label} (postings): {parts}")
    if fetched.get("skills"):
        lines += ["", "| Skill | Postings | Share |", "|---|---|---|"]
        lines += [
            f"| {skill['skill']} | {format_count(skill['postings'])} | {format_percent(skill['share'])} |"
            for skill in fetched["skills"][:MAX_SKILLS_LISTED]
        ]
    if fetched.get("top_employers"):
        lines += ["", "| Employer | Postings |", "|---|---|"]
        lines += [
            f"| {e['company']} | {format_count(e['postings'])} |"
            for e in fetched["top_employers"][:MAX_EMPLOYERS_LISTED]
        ]

    lines += ["", "## Data limits", ""]
    lines += [f"- {limit}" for limit in brief["data_limits"]]

    rate = brief["exchange_rate"]
    if rate["source"] != "same currency":  # only shown when a conversion happened
        lines += [
            "",
            "## Exchange rate",
            "",
            f"1 {rate['from']} = {rate['rate']:.6g} {rate['to']} (source: {rate['source']}, rate date {rate['date']})",
        ]

    lines += ["", "## How this brief was made", ""]
    lines += method_markdown(brief["method"], brief["currency_source"], currency)
    return "\n".join(lines) + "\n"


def method_markdown(method: dict, currency_source: str, currency: str) -> list[str]:
    lines = []
    if method["questions_and_answers"]:
        lines.append(
            "- **Your answers:** "
            + "; ".join(f"{qa['question']} *{qa['answer']}*" for qa in method["questions_and_answers"])
        )
    else:
        lines.append("- **Questions:** none needed; the request was clear.")
    if method["assumptions"]:
        lines.append("- **Assumptions:** " + " ".join(method["assumptions"]))
    lines.append(f"- **Plan edits:** {' · '.join(method['plan_edits']) if method['plan_edits'] else 'none'}")
    lines.append(
        f"- **Searched:** {', '.join(method['titles_searched'])} in {method['area_covered']}, "
        f"postings from the last {method['days']} days"
        + (
            f" (the search was widened {method['broadening_attempts']} time(s))"
            if method["broadening_attempts"]
            else ""
        )
    )
    lines.append(
        f"- **Postings analysed:** {format_count(method['postings_analysed'])}, after removing duplicates and "
        "off-title postings; "
        f"{count_of(method['repeated_ads_collapsed'], 'repeated ad')} from the same employer collapsed"
    )
    sources = method["pay_sources"]
    lines.append(
        f"- **Pay sources:** {format_count(sources['adzuna_salary_fields'])} from the ads' salary fields, "
        f"{format_count(sources['ad_text'])} written in the ad text (each quote checked word for word); "
        f"{format_count(sources['adzuna_estimates_left_out'])} Adzuna estimates left out; "
        f"{format_count(sources['duplicates_collapsed'])} repeated salaries (same employer, with the same title or pay "
        "range) counted once. "
        f"Pay is shown in {currency} ({currency_source})."
    )
    cache = (
        "cache on: Adzuna responses up to 24 hours old may be reused"
        if method["cache_used"]
        else "fresh Adzuna data, no cache"
    )
    lines.append(
        f"- **Processing time:** {method['processing_time_seconds']} seconds, not counting your answers and approval "
        f"({cache})"
    )
    lines.append("- The full technical log is in brief.json.")
    return lines


def write_questions_markdown(state: dict) -> str:
    """Write one run's questions and approved plan as Markdown.

    Args:
        state: the graph state.

    Returns:
        The Markdown.
    """
    lines = [f"# Questions and answers: {state['request']['role']}, {state['request']['location']}", ""]
    questions = state.get("clarifying_questions") or []
    if not questions:
        lines.append("No clarifying questions were needed.")
    for question, answer in zip(questions, state.get("clarifying_answers") or []):
        lines += [f"**Q:** {question}  ", f"**A:** {answer or '(no answer)'}", ""]
    lines += ["", "## Assumptions", ""]
    lines += [f"- {assumption}" for assumption in state.get("assumptions", [])] or ["- none"]
    lines += ["", "## Plan edits", ""]
    lines += [f"- {change}" for change in state.get("plan_changes") or []] or ["- none"]
    plan = state.get("approved_plan") or state["search_plan"]
    lines += [
        "",
        "## Plan as approved",
        "",
        f"- Titles: {', '.join(plan['title_variants'])}",
        f"- Location: {plan['location'] or 'whole country'} (country code: {plan['country_code']})",
        f"- Date range: last {plan['max_days_old']} days",
        f"- Target: {format_count(plan['target_postings'])} postings",
    ]
    return "\n".join(lines) + "\n"
