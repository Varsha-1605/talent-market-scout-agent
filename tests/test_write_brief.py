"""Writing the brief: checks on the model's draft, and the finished brief and its Markdown files."""

import time

import pytest
from conftest import TEXAS_PLAN, FakeBriefModel, brief_state, draft
from pydantic import ValidationError

from talent_scout import brief_nodes, nodes
from talent_scout.brief_facts import (
    allowed_numbers,
)
from talent_scout.brief_markdown import write_brief_markdown, write_questions_markdown
from talent_scout.brief_nodes import assemble_summary, data_area_note, draft_problems
from talent_scout.models import count_sentences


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


@pytest.mark.parametrize(
    "count, attempts, note",
    [
        (14, 2, "Only 14 postings found after 2 broader searches; treat findings as directional."),
        (1, 0, "Only 1 posting found; treat findings as directional."),
        (100, 2, None),
    ],
)
async def test_brief_says_when_there_were_too_few_postings(monkeypatch, count, attempts, note):
    monkeypatch.setattr(brief_nodes, "get_structured_model", lambda schema: FakeBriefModel())
    state = brief_state(disclosed=0)
    state |= {
        "postings": state["postings"][:count],
        "broaden_attempts": attempts,
        "request": {"location": "Bangalore", "use_cache": True},
        "location": "Bangalore",
        "currency": "INR",
        "currency_source": "country default",
        "run_started_at": 0.0,
        "outlook": {"label": "Competitive", "confidence": "High", "postings": count, "signals": [], "rule": "r"},
    }
    state["market_stats"]["exchange_rate"] = {"source": "same currency"}
    state["market_stats"]["fetched_postings"]["recency"] |= {"share_last_7_days": 0.0, "share_last_30_days": 0.0}
    brief = (await brief_nodes.write_brief(state))["brief"]
    assert brief["few_postings_note"] == note
    assert (f"> **Note:** {note}" in write_brief_markdown(brief)) == bool(note)


async def test_low_confidence_outlook_says_so(monkeypatch):
    monkeypatch.setattr(brief_nodes, "get_structured_model", lambda schema: FakeBriefModel())
    state = brief_state(disclosed=0)
    state |= {"postings": state["postings"][:8], "postings_analysed": 8}
    state["market_stats"]["adzuna_market"]["market_size"] = 20
    state["market_stats"]["fetched_postings"]["pay"]["pay_spread"] = None
    state |= await brief_nodes.decide_outlook(state)
    assert (state["outlook"]["label"], state["outlook"]["confidence"]) == ("Favourable", "Low")
    state |= {
        "request": {"location": "Bangalore"},
        "location": "Bangalore",
        "currency": "INR",
        "currency_source": "country default",
        "run_started_at": 0.0,
    }
    state["market_stats"]["exchange_rate"] = {"source": "same currency"}
    state["market_stats"]["fetched_postings"]["recency"] |= {"share_last_7_days": 0.0, "share_last_30_days": 0.0}
    brief = (await brief_nodes.write_brief(state))["brief"]
    reason = "Favourable (Low confidence): only 8 postings and 20 open jobs, so this is directional only."
    assert brief["outlook"]["reason"] == reason
    assert "*Confidence: Low · 8 postings analysed*" in write_brief_markdown(brief)


async def test_python_writes_the_reason_when_a_signal_is_unknown(monkeypatch):
    monkeypatch.setattr(brief_nodes, "get_structured_model", lambda schema: FakeBriefModel())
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


def test_a_draft_claiming_to_be_comprehensive_is_rejected():
    claim = draft("A comprehensive look at 40 jobs. Pay is shown by few.")
    assert "claims 'comprehensive'" in brief_nodes.draft_problems(claim, {40.0}, [])["summary"]


async def test_processing_time_leaves_out_the_pauses(monkeypatch):
    state = brief_state(disclosed=0)
    assert nodes.seconds_paused({"paused_at": time.time() - 40, "paused_seconds": 10}) == pytest.approx(50, abs=1)

    monkeypatch.setattr(brief_nodes, "get_structured_model", lambda schema: FakeBriefModel())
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
        "approved_plan": TEXAS_PLAN,
        "search_plan": TEXAS_PLAN | {"max_days_old": 60},
    }  # broadened after approval
    text = write_questions_markdown(state)
    assert "No clarifying questions were needed." in text
    assert "- Titles: Software Engineer, Software Developer, Systems Engineer" in text
    assert "- Date range: last 30 days" in text and "- Target: 500 postings" in text
