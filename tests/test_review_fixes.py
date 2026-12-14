"""Unit tests for the fixes from the web-page review of real briefs."""

import time

import pytest
from test_brief import brief_state, draft
from test_fixes import FakeModel

from talent_scout import brief_nodes, nodes
from talent_scout.brief_facts import build_facts, data_limits, recommend_job_title
from talent_scout.brief_markdown import write_brief_markdown, write_questions_markdown
from talent_scout.market_stats import compute_salary_stats, top_employers
from talent_scout.plan_edits import describe_plan_changes
from talent_scout.postings import dedupe_postings, employer_key

PLAN = {
    "title_variants": ["Software Engineer", "Software Developer", "Systems Engineer"],
    "location": "Texas",
    "country_code": "us",
    "max_days_old": 30,
    "target_postings": 500,
}


@pytest.mark.parametrize(
    "titles, recommended, has_note",
    [
        (["Software Engineer"] * 20 + ["Systems Engineer"] * 60, "Systems Engineer", False),  # approved, so it counts
        (["Software Engineer"] * 20 + ["Software Developer"] * 30, "Software Developer", False),
        (["Software Engineer"] * 20 + ["Software Developer"] * 20, "Software Engineer", True),  # a tie
    ],
)
def test_recommended_title_and_its_note(titles, recommended, has_note):
    state = {"postings": [{"title": title} for title in titles], "search_plan": PLAN}
    title = recommend_job_title(state)
    assert title["title"] == recommended
    assert bool(title["note"]) == has_note


def test_a_title_added_by_broadening_is_not_recommended():
    state = {
        "postings": [{"title": "Programmer Analyst"}] * 40 + [{"title": "Software Engineer"}] * 20,
        "search_plan": PLAN | {"title_variants": ["Software Engineer", "Programmer Analyst"]},
        "approved_plan": PLAN | {"title_variants": ["Software Engineer"]},
    }
    assert recommend_job_title(state)["title"] == "Software Engineer"


@pytest.mark.parametrize(
    "name",
    [
        "Acme",
        "ACME Inc.",
        "Acme, Ltd",
        "acme LLC",
        "Acme Corporation",
        "Acme Pvt. Ltd.",
        "Acme Private Limited",
        "Acme L.L.C.",
    ],
)
def test_company_names_are_normalised(name):
    assert employer_key(name) == "acme"


def test_company_name_variants_dedupe_and_count_as_one_employer():
    posting = {"title": "Software Engineer", "location": "Austin"}
    postings = [posting | {"id": "1", "company": "ATTAINX"}, posting | {"id": "2", "company": "Attainx Inc."}]
    assert len(dedupe_postings(postings)) == 1
    assert top_employers(postings) == [{"company": "ATTAINX", "postings": 2}]


def test_one_employers_identical_text_counts_once():
    def ad(number, company, title, location, text, pay=None):
        return {
            "id": str(number),
            "company": company,
            "title": title,
            "location": location,
            "description": text,
            "salary_min": pay,
            "salary_max": pay,
            "salary_is_predicted": False,
        }

    postings = [
        ad(1, "Elastic", "Software Engineer", "Austin", "We build search."),
        ad(2, "Elastic Inc.", "software engineer", "Dallas", "We build  SEARCH", pay=100_000),  # the same ad
        ad(3, "Elastic", "Software Engineer", "Houston", "Another team."),
        ad(4, "Oracle", "Software Engineer", "Austin", "We build search."),  # another employer
        ad(5, "", "Software Engineer", "Austin", "No name."),
        ad(6, "", "Software Engineer", "Dallas", "No name."),  # no employer: texts are not compared
        ad(7, "Elastic", "Storage Engineer", "Dallas", "We build search."),  # same employer and text, another title
    ]
    repeated = set()
    kept = dedupe_postings(postings + postings, repeated)
    assert sorted(p["id"] for p in kept) == ["2", "3", "4", "5", "6", "7"]  # the copy that shows pay is kept
    assert repeated == {"1"}


def salary(annual, employer, title, high=None):
    return {
        "status": "annual",
        "annual": annual,
        "low": annual,
        "high": high or annual,
        "employer": employer,
        "title": title,
    }


def test_pay_counts_one_salary_per_employer_and_title():
    repeated = [salary(170_000 + n, "attainx", "software engineer") for n in range(10)]  # different amounts
    others = [
        salary(100_000, "acme", "software engineer"),
        salary(120_000, "attainx", "data engineer"),
        salary(140_000, "", "software engineer"),
        salary(140_000, "", "software engineer"),
    ]  # no employer name
    stats = compute_salary_stats(repeated + others + [{"status": "missing", "annual": None}])
    assert (stats["disclosed"], stats["disclosed_postings"], stats["duplicates_collapsed"]) == (5, 14, 9)
    assert stats["median"] == 140_000
    assert stats["disclosure_share"] == pytest.approx(14 / 15)


def test_pay_counts_one_salary_per_employer_and_pay_range():
    same_range = [salary(170_000, "attainx", f"programmer {n}", high=180_000) for n in range(5)]
    others = [
        salary(170_000, "attainx", "lead programmer", high=200_000),  # another range
        salary(170_000, "acme", "programmer", high=180_000),  # another employer
        salary(170_000, "", "programmer", high=180_000),
        salary(170_000, "", "tester", high=180_000),
    ]
    stats = compute_salary_stats(same_range + others)
    assert (stats["disclosed"], stats["duplicates_collapsed"]) == (5, 4)


@pytest.mark.parametrize("days, noted", [(30, False), (15, True), (60, True)])
def test_data_limits_say_when_the_window_is_not_30_days(days, noted):
    state = brief_state(disclosed=20)
    state["search_plan"]["max_days_old"] = days
    note = f"Demand level is set for a 30-day window; this run used {days} days."
    assert (note in data_limits(state)) == noted


async def test_unknown_signal_caps_the_outlook_at_medium():
    state = brief_state(disclosed=4)
    outlook = (await brief_nodes.decide_outlook(state))["outlook"]
    assert outlook["confidence"] == "Medium"  # 100 postings analysed would be High
    assert outlook["confidence_note"] == "Missing signal: pay spread, so confidence is at most Medium."


async def test_python_writes_the_reason_when_a_signal_is_unknown(monkeypatch):
    monkeypatch.setattr(brief_nodes, "get_structured_model", lambda schema: FakeModel())
    state = brief_state(disclosed=4)
    state["market_stats"]["exchange_rate"] = {"source": "same currency"}
    state["market_stats"]["fetched_postings"]["recency"] = {"median_age_days": None, "note": "Not reported: test."}
    state["market_stats"]["adzuna_market"]["salary_histogram"] = None
    state |= {
        "request": {"location": "Bangalore"},
        "location": "Bangalore",
        "currency": "INR",
        "currency_source": "country default",
        "run_started_at": time.time(),
    }
    state |= await brief_nodes.decide_outlook(state)
    outlook = (await brief_nodes.write_brief(state))["brief"]["outlook"]
    assert outlook["reason"] == (
        "Competitive: 198 open jobs is medium demand, and the pay spread is unknown with only 4 disclosed salaries."
    )


def test_no_fact_about_how_the_search_was_run():
    assert not [fact for fact in build_facts(brief_state(disclosed=20)) if "We analysed" in fact["statement"]]


def test_a_draft_claiming_to_be_comprehensive_is_rejected():
    claim = draft("A comprehensive look at 40 jobs. Pay is shown by few.")
    assert "claims 'comprehensive'" in brief_nodes.draft_problems(claim, {40.0}, [])["summary"]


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


async def test_processing_time_leaves_out_the_pauses(monkeypatch):
    state = brief_state(disclosed=0)
    assert nodes.seconds_paused({"paused_at": time.time() - 40, "paused_seconds": 10}) == pytest.approx(50, abs=1)

    monkeypatch.setattr(brief_nodes, "get_structured_model", lambda schema: FakeModel())
    state["market_stats"]["exchange_rate"] = {"source": "same currency"}
    state["market_stats"]["fetched_postings"]["recency"] = {"median_age_days": None, "note": "Not reported: test."}
    state["market_stats"]["adzuna_market"]["salary_histogram"] = {
        "buckets": [{"from": 0, "jobs": 3}, {"from": 1_000_000, "jobs": 2}],
        "total_jobs": 5,
    }
    state |= {
        "request": {"location": "Bangalore"},
        "location": "Bangalore",
        "currency": "INR",
        "currency_source": "country default",
        "run_started_at": time.time() - 100,
        "paused_seconds": 70,
        "plan_edits": ["max_days_old: 30 -> 15"],
        "plan_changes": ["Date range: 30 → 15 days", "Target: 500 → 50"],
    }
    state |= await brief_nodes.decide_outlook(state)
    brief = (await brief_nodes.write_brief(state))["brief"]
    assert brief["processing_time_seconds"] == pytest.approx(30, abs=2)
    assert brief["run_time_seconds"] == pytest.approx(100, abs=2)
    assert not [note for note in brief["run_notes"] if "Total run time" in note]

    markdown = write_brief_markdown(brief)
    assert "**Processing time:** 30 seconds" in markdown and "100 seconds" not in markdown
    assert "**Plan edits:** Date range: 30 → 15 days · Target: 500 → 50" in markdown
    assert brief["method"]["plan_edits_raw"] == ["max_days_old: 30 -> 15"]
    assert "posted in the last 30 days: 198" in markdown  # the count says what it covers
    assert "**Salary histogram: 5 jobs.**" in markdown and "can't be filtered by date" in markdown
    assert brief["market_wide"]["salary_histogram"]["buckets"][0]["label"] == "up to ₹10 lakh"
    assert "- Recency: Not reported: test." in markdown


def test_questions_file_shows_the_plan_as_approved():
    state = {
        "request": {"role": "Engineer", "location": "Texas"},
        "approved_plan": PLAN,
        "search_plan": PLAN | {"max_days_old": 60},
    }  # broadened after approval
    text = write_questions_markdown(state)
    assert "No clarifying questions were needed." in text
    assert "- Titles: Software Engineer, Software Developer, Systems Engineer" in text
    assert "- Date range: last 30 days" in text and "- Target: 500 postings" in text


def test_plan_edits_in_plain_words():
    edited = PLAN | {
        "title_variants": ["Software Engineer", "Software Developer"],
        "max_days_old": 15,
        "target_postings": 50,
    }
    assert " · ".join(describe_plan_changes(PLAN, edited)) == (
        "Removed title: Systems Engineer · Date range: 30 → 15 days · Target: 500 → 50"
    )
    assert describe_plan_changes(PLAN, PLAN) == []
    assert describe_plan_changes(PLAN, PLAN | {"location": ""}) == ["Location: Texas → whole country"]
