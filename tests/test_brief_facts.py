"""What the brief says with a number: facts, recommendations, data limits and the number check."""

import re

import pytest
from conftest import TEXAS_PLAN, brief_state

from talent_scout import nodes
from talent_scout.brief_facts import (
    allowed_numbers,
    build_facts,
    check_numbers_in_text,
    data_limits,
    display_role,
    format_count,
    format_money,
    format_percent,
    histogram_bracket,
    recommend_job_title,
    recommend_lead_skills,
    recommend_salary_band,
    seniority_sentence,
)
from talent_scout.brief_markdown import recommendations_markdown
from talent_scout.market_stats import compute_salary_stats, top_employers
from talent_scout.salary import normalise_salary
from talent_scout.wording import count_of, singular_basis


def test_formatting():
    assert format_money(1_250_000, "INR") == "₹12.5 lakh"
    assert format_money(1_500_000, "INR") == "₹15 lakh"
    assert format_money(94_600, "USD") == "$95,000"
    assert format_percent(0.4234) == "42%"
    assert format_count(1234) == "1,234"


FACTS = [
    "Disclosed annual pay: median ₹15 lakh; the middle 50% earn ₹12.8 lakh to ₹17.5 lakh (7 postings disclose pay).",
    "Adzuna lists 1,234 open jobs matching 'Data Analyst' in Bangalore (market-wide count).",
    "SQL is asked for in 7 of 102 postings (7%).",
]


def test_draft_with_only_fact_numbers_passes():
    allowed = allowed_numbers(FACTS)
    text = (
        "Across the market there are 1,234 open jobs; the top 5 skills include SQL (7%), and 2–3 offers pay ₹12.8 "
        "lakh to ₹17.5 lakh."
    )
    assert check_numbers_in_text(text, allowed) == []


def test_made_up_number_fails():
    allowed = allowed_numbers(FACTS)
    assert check_numbers_in_text("Offer ₹18 lakh to win candidates.", allowed) == ["18"]
    assert check_numbers_in_text("About 1,300 jobs are open.", allowed) == ["1,300"]


def test_pay_fact_uses_the_disclosed_count_and_never_the_histogram():
    facts = build_facts(brief_state(disclosed=20))
    pay_fact = next(fact for fact in facts if fact["topic"] == "pay")
    assert pay_fact["postings"] == 20 and pay_fact["confidence"] == "Medium"
    assert pay_fact["source"] == "fetched_postings"
    histogram_fact = next(fact for fact in facts if fact["topic"] == "market_pay")
    assert histogram_fact["source"] == "adzuna_market" and "not the recommended band" in histogram_fact["statement"]


def test_no_pay_fact_without_disclosed_pay():
    assert not [fact for fact in build_facts(brief_state(disclosed=0)) if fact["topic"] == "pay"]


def test_thin_work_mode_is_a_data_limit_not_a_fact():
    state = brief_state(disclosed=20)
    assert not [fact for fact in build_facts(state) if fact["topic"] == "work_mode"]  # only 4 state one
    limits = data_limits(state)
    assert "40 of 100 postings name a concrete skill, 4 state a work mode" in limits[0]
    assert "Too few postings state a work mode to report work-mode shares." in limits
    assert not [fact for fact in build_facts(state) if "name a concrete skill" in fact["statement"]]


def test_job_title_is_the_variant_most_postings_use():
    title = recommend_job_title(brief_state(disclosed=20))
    assert (title["title"], title["postings"], title["out_of"]) == ("Data Analyst", 60, 100)
    assert title["confidence"] == "High"


def test_salary_band_status_and_seniority_caveat():
    assert recommend_salary_band(brief_state(disclosed=20))["status"] == "recommended"
    thin = recommend_salary_band(brief_state(disclosed=7))
    assert thin["status"] == "indicative" and thin["confidence"] == "Low"
    assert recommend_salary_band(brief_state(disclosed=0))["status"] == "none"
    senior_heavy = brief_state(disclosed=20, seniority="mid-level", levels={"senior": 40, "mid": 5, "unknown": 55})
    assert recommend_salary_band(senior_heavy)["caveat"] == (
        "Most postings that state a level are senior-level (89% of 45), so this band likely sits above mid-level pay."
    )
    mid_heavy = brief_state(disclosed=20, seniority="mid-level", levels={"senior": 5, "mid": 40, "unknown": 55})
    assert recommend_salary_band(mid_heavy)["caveat"] is None


def test_seniority_template_when_requested():
    state = brief_state(
        disclosed=20, seniority="mid-level", levels={"senior": 184, "entry": 15, "mid": 13, "unknown": 288}
    )
    sentence = seniority_sentence(state)
    assert (
        sentence["text"]
        == "Only 13 of the 212 postings that state a level (6%) are mid-level, the level you asked for."
    )
    assert (sentence["postings"], sentence["confidence"], sentence["requested"]) == (212, "High", True)


def test_seniority_template_when_nothing_matches():
    state = brief_state(disclosed=20, seniority="mid-level", levels={"senior": 12, "entry": 2, "unknown": 86})
    sentence = seniority_sentence(state)
    assert sentence["text"] == "None of the 14 postings that state a level are mid-level, the level you asked for."
    assert (sentence["postings"], sentence["confidence"]) == (14, "Low")


def test_seniority_template_when_not_requested():
    sentence = seniority_sentence(brief_state(disclosed=20, levels={"senior": 21, "mid": 3, "unknown": 78}))
    assert sentence["text"] == "Of the 24 postings that state a level, 21 (88%) are senior."
    assert sentence["confidence"] == "Medium" and not sentence["requested"]
    assert "scarc" not in sentence["text"]
    assert seniority_sentence(brief_state(disclosed=20, levels={"senior": 10, "unknown": 90})) is None  # fewer than 15


def test_no_seniority_facts_go_to_the_model():
    state = brief_state(disclosed=20, seniority="mid-level", levels={"senior": 40, "mid": 5, "unknown": 55})
    state["requested_seniority_matches"] = {"requested": "mid", "postings": 5, "share": 0.05}
    assert not [fact for fact in build_facts(state) if "level" in fact["statement"] or "senior" in fact["topic"]]


def test_lead_skills_need_15_postings_naming_skills():
    skills = recommend_lead_skills(brief_state(disclosed=20))
    assert [s["skill"] for s in skills["skills"]] == ["SQL", "Python", "Excel"]  # SAS has 1 posting
    assert skills["confidence"] == "Medium"  # 40 postings name a skill: Medium by count
    thin = recommend_lead_skills(brief_state(disclosed=20, with_skills=14))
    assert not thin["available"] and thin["confidence"] == "Low"
    assert [s["skill"] for s in thin["skills"]] == ["SQL", "Python", "Excel"]  # still shown, as directional
    assert thin["note"].startswith("Directional only: 14 of 100 postings name a concrete skill")


def test_job_title_notes_the_search_plan():
    state = brief_state(disclosed=20)
    state["search_plan"]["title_variants"] = ["Data Analyst", "BI Analyst"]  # the main title is also the most used
    assert "more pages were fetched for the main title, Data Analyst" in recommend_job_title(state)["note"]


def test_no_employers_fact_for_the_model():
    assert not [fact for fact in build_facts(brief_state(disclosed=20)) if fact["topic"] == "employers"]


def test_role_case_employer_variants_and_histogram_brackets():
    assert display_role("software engineer") == "Software Engineer"
    assert display_role("BI Analyst") == "BI Analyst"
    employers = top_employers(
        [{"company": "Oracle"}] * 3 + [{"company": "Oracle Corporation"}] * 2 + [{"company": "IBM"}]
    )
    assert employers[0] == {"company": "Oracle", "postings": 5}
    buckets = [{"from": 0, "jobs": 5}, {"from": 1_000_000, "jobs": 9}, {"from": 2_000_000, "jobs": 1}]
    assert histogram_bracket(buckets, 0, "INR") == "up to ₹10 lakh"
    assert histogram_bracket(buckets, 1, "INR") == "₹10 lakh to ₹20 lakh"
    assert histogram_bracket(buckets, 2, "INR") == "₹20 lakh and above"


@pytest.mark.parametrize(
    "titles, recommended, has_note",
    [
        (["Software Engineer"] * 20 + ["Systems Engineer"] * 60, "Systems Engineer", False),  # approved, so it counts
        (["Software Engineer"] * 20 + ["Software Developer"] * 30, "Software Developer", False),
        (["Software Engineer"] * 20 + ["Software Developer"] * 20, "Software Engineer", True),  # a tie
    ],
)
def test_recommended_title_and_its_note(titles, recommended, has_note):
    state = {"postings": [{"title": title} for title in titles], "search_plan": TEXAS_PLAN}
    title = recommend_job_title(state)
    assert title["title"] == recommended
    assert bool(title["note"]) == has_note


def test_a_title_added_by_broadening_is_not_recommended():
    state = {
        "postings": [{"title": "Programmer Analyst"}] * 40 + [{"title": "Software Engineer"}] * 20,
        "search_plan": TEXAS_PLAN | {"title_variants": ["Software Engineer", "Programmer Analyst"]},
        "approved_plan": TEXAS_PLAN | {"title_variants": ["Software Engineer"]},
    }
    assert recommend_job_title(state)["title"] == "Software Engineer"


@pytest.mark.parametrize("days, noted", [(30, False), (15, True), (60, True)])
def test_data_limits_say_when_the_window_is_not_30_days(days, noted):
    state = brief_state(disclosed=20)
    state["search_plan"]["max_days_old"] = days
    note = f"Demand level is set for a 30-day window; this run used {days} days."
    assert (note in data_limits(state)) == noted


def test_no_fact_about_how_the_search_was_run():
    assert not [fact for fact in build_facts(brief_state(disclosed=20)) if "We analysed" in fact["statement"]]


@pytest.mark.parametrize(
    "trimmed, days, reported", [(False, 30, True), (True, 30, False), (False, 14, False), (False, 15, True)]
)
def test_recency_is_only_a_finding_for_an_untrimmed_long_window(trimmed, days, reported):
    state = brief_state(disclosed=20)
    state["search_plan"]["max_days_old"] = days
    note = nodes.recency_note(state | {"postings_trimmed": trimmed})
    state["market_stats"]["fetched_postings"]["recency"] = {
        "median_age_days": 2.0,
        "share_last_7_days": 0.6,
        "posted_last_7_days": 60,
        "note": note,
    }
    facts = [fact["statement"] for fact in build_facts(state) if fact["topic"] == "recency"]
    assert bool(facts) == reported
    if reported:
        assert facts[0].startswith(f"Within the searched {days}-day window, 60%")


@pytest.mark.parametrize(
    "salaries, sentence",
    [
        ([(1_800_000, 2_600_000)], "1 posting discloses pay: ₹18–26 lakh a year."),
        ([(2_200_000, None)], "1 posting discloses pay: ₹22 lakh a year."),
        ([(1_800_000, 2_600_000), (1_200_000, 1_200_000)], "2 postings disclose pay: ₹18–26 lakh and ₹12 lakh a year."),
    ],
)
def test_one_or_two_disclosing_postings_show_their_own_pay(salaries, sentence):
    postings = [{"salary_min": low, "salary_max": high} for low, high in salaries]
    state = brief_state(disclosed=0)
    pay = compute_salary_stats([normalise_salary(posting, "INR", 1.0) for posting in postings])
    state["market_stats"]["fetched_postings"]["pay"] = pay

    band = recommend_salary_band(state)
    assert (band["status"], band["confidence"], band["median"]) == ("advertised", "Low", None)
    assert next(fact for fact in build_facts(state) if fact["topic"] == "pay")["statement"] == sentence
    markdown = "\n".join(
        recommendations_markdown(
            {
                "job_title": recommend_job_title(state),
                "salary_band": band,
                "lead_skills": recommend_lead_skills(state),
                "action_points": [],
            }
        )
    )
    assert sentence in markdown and "middle 50%" not in markdown
    assert band["display"] == sentence  # the web page shows this text


def test_singular_wording():
    assert (count_of(1, "job"), count_of(1234, "posting")) == ("1 job", "1,234 postings")
    assert singular_basis("postings that disclose pay") == "posting that discloses pay"
    state = brief_state(disclosed=1)
    state |= {"postings_analysed": 1, "postings_with_skills": 1, "skill_counts": [], "work_mode_shares": {}}
    state["market_stats"]["fetched_postings"] |= {"count": 1}
    state["market_stats"]["fetched_postings"]["pay"] |= {"postings": 1, "excluded_predicted": 1}
    state["market_stats"]["adzuna_market"] = {
        "market_size": 1,
        "salary_histogram": {"buckets": [{"from": 1, "jobs": 1}], "total_jobs": 1},
    }
    text = " ".join([fact["statement"] for fact in build_facts(state)] + data_limits(state))
    assert not re.search(r"(?<![\d,.])1 (\w+ )?(jobs|postings|days)\b", text), text
