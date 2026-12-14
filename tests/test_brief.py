"""Step 8 unit tests: confidence, caps, salary band, outlook, BriefDraft limits, number check, formatting."""

import pytest
from pydantic import ValidationError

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
from talent_scout.brief_nodes import assemble_summary, data_area_note, draft_problems
from talent_scout.market_stats import top_employers
from talent_scout.models import ActionPointDraft, BriefDraft, InsightDraft, count_sentences
from talent_scout.scoring import (
    cap_pay_confidence,
    cap_skill_confidence,
    choose_salary_band,
    confidence_for,
    decide_outlook,
    spread_level,
)


@pytest.mark.parametrize("count, expected", [(14, "Low"), (15, "Medium"), (49, "Medium"), (50, "High")])
def test_confidence_for(count, expected):
    assert confidence_for(count) == expected


def test_caps():
    assert cap_pay_confidence(confidence_for(60), pay_spread=0.6) == "Medium"  # wide spread
    assert cap_pay_confidence(confidence_for(60), pay_spread=0.3) == "High"
    assert cap_skill_confidence(confidence_for(60), share=0.15) == "Medium"
    assert cap_skill_confidence(confidence_for(60), share=0.25) == "High"


@pytest.mark.parametrize(
    "demand, spread, label",
    [
        ("high", "wide", "Hard to fill"),
        ("high", "normal", "Competitive"),
        ("low", "narrow", "Favourable"),
        ("low", "unknown", "Favourable"),  # unknown spread is "not wide"
        ("low", "wide", "Competitive"),
        ("medium", "wide", "Competitive"),
        ("high", "unknown", "Competitive"),  # unknown spread is never "wide"
    ],
)
def test_decide_outlook(demand, spread, label):
    assert decide_outlook({"demand": demand, "pay_spread": spread}) == label


def test_spread_is_unknown_with_few_disclosed_salaries():
    assert spread_level(0.9, disclosed=14) == "unknown"
    assert spread_level(0.9, disclosed=15) == "wide"
    assert spread_level(0.2, disclosed=40) == "narrow"


def pay(disclosed: int, spread: float = 0.3) -> dict:
    advertised = [{"low": 80_000, "high": 110_000}] * disclosed if disclosed < 3 else []
    return {
        "disclosed": disclosed,
        "disclosed_postings": disclosed,
        "duplicates_collapsed": 0,
        "p25": 80_000,
        "median": 100_000,
        "p75": 110_000,
        "pay_spread": spread,
        "advertised_ranges": advertised,
    }


def test_salary_band_rules():
    normal = choose_salary_band(pay(20))
    assert normal["available"] and normal["confidence"] == "Medium" and normal["note"] is None
    assert normal["source"] == "fetched_postings" and normal["low"] == 80_000
    thin = choose_salary_band(pay(8))
    assert thin["confidence"] == "Low" and "only 8 disclosed salaries" in thin["note"]
    none = choose_salary_band(pay(0))
    assert not none["available"] and none["note"] == "Not enough disclosed pay for a salary band."
    assert choose_salary_band(pay(60, spread=0.6))["confidence"] == "Medium"  # capped by the wide spread


def draft(summary: str, reason: str = "Demand is high and the pay spread is normal.") -> BriefDraft:
    return BriefDraft(
        summary=summary,
        insights=[InsightDraft(fact_ids=[1], text="A.")] * 3,
        action_points=[ActionPointDraft(fact_ids=[1], text="Show pay in the ad.")],
        outlook_reason=reason,
    )


def test_model_summary_must_be_exactly_two_sentences():
    draft("One. Two.")
    draft("St. Louis has 40 open jobs. The U.S. median is $95,000.")
    for wrong in ("One.", "One. Two. Three."):
        with pytest.raises(ValidationError):
            draft(wrong)


def test_outlook_reason_is_one_line():
    with pytest.raises(ValidationError):
        draft("One. Two.", reason="First sentence. Second sentence.")
    with pytest.raises(ValidationError):
        draft("One. Two.", reason="Demand is high\nand pay is steady.")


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
    text = "Across the market there are 1,234 open jobs; the top 5 skills include SQL (7%), and 2–3 offers pay ₹12.8 lakh to ₹17.5 lakh."
    assert check_numbers_in_text(text, allowed) == []


def test_made_up_number_fails():
    allowed = allowed_numbers(FACTS)
    assert check_numbers_in_text("Offer ₹18 lakh to win candidates.", allowed) == ["18"]
    assert check_numbers_in_text("About 1,300 jobs are open.", allowed) == ["1,300"]


def brief_state(
    disclosed: int, with_skills: int = 40, seniority: str | None = None, levels: dict | None = None
) -> dict:
    postings = [{"title": "Data Analyst"}] * 60 + [{"title": "BI Analyst"}] * 30 + [{"title": "Analyst"}] * 10
    levels = levels or {"unknown": 100}
    return {
        "role": "data analyst",
        "seniority": seniority,
        "data_area": "Bangalore",
        "postings": postings,
        "search_plan": {"title_variants": ["BI Analyst", "Data Analyst"], "max_days_old": 30},
        "postings_analysed": 100,
        "postings_with_skills": with_skills,
        "skill_counts": [
            {"skill": name, "postings": n, "share": n / 100}
            for name, n in [("SQL", 30), ("Python", 20), ("Excel", 9), ("SAS", 1)]
        ],
        "work_mode_shares": {"unknown": {"postings": 96}, "on-site": {"postings": 4}},
        "seniority_shares": {value: {"postings": n} for value, n in levels.items()},
        "market_stats": {
            "currency": "INR",
            "fetched_postings": {
                "count": 100,
                "recency": {"median_age_days": None},
                "pay": {
                    **pay(disclosed),
                    "postings": 100,
                    "disclosure_share": disclosed / 100,
                    "disclosed_from_text": 0,
                    "excluded_predicted": 0,
                },
                "top_employers": [],
            },
            "adzuna_market": {
                "market_size": 198,
                "salary_histogram": {"buckets": [{"from": 1, "jobs": 5}], "total_jobs": 5},
            },
        },
    }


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


def test_summary_assembly():
    requested = {
        "text": "Only 13 of the 212 postings that state a level (6%) are mid-level, the level you asked for.",
        "requested": True,
    }
    not_requested = {"text": "Of the 24 postings that state a level, 21 (88%) are senior.", "requested": False}
    model = "There are 4,092 open jobs in Texas. The median disclosed pay is $135,000."
    assert assemble_summary(model, requested) == model + " " + requested["text"]
    assert count_sentences(assemble_summary(model, requested)) == 3
    assert assemble_summary(model, not_requested) == model  # the summary adds seniority only when it was requested
    assert assemble_summary(model, None) == model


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


def test_outlook_reason_must_cite_actual_values():
    reason_ok = draft(
        "One. Two.",
        reason="4,092 open jobs is high demand, but the pay spread of 45% is below the 50% that counts as wide.",
    )
    allowed = allowed_numbers(["4,092 jobs 45% 50% 1,000"])
    assert "outlook_reason" not in draft_problems(reason_ok, allowed, ["4,092", "45%"])
    restated = draft("One. Two.", reason="The market is competitive due to high demand and a normal pay spread.")
    assert draft_problems(restated, allowed, ["4,092", "45%"])["outlook_reason"] == [
        "does not cite 4,092",
        "does not cite 45%",
    ]


def test_data_area_note_only_when_the_search_was_widened():
    widened = {"request": {"location": "Shimla"}, "location": "Shimla", "data_area": "Himachal Pradesh"}
    assert data_area_note(widened) == (
        "There were too few postings in Shimla, so the search was widened: the data covers Himachal Pradesh."
    )
    assert data_area_note({"request": {"location": "Texas"}, "location": "Texas", "data_area": "Texas"}) is None


def test_small_fixes():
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
