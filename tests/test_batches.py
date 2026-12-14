"""Step 6 unit tests: Send fan-out, skill merging, shares, requested matches, pay written in posting text."""

import json

import pytest

from talent_scout import nodes
from talent_scout.models import BatchAnalysis, PostingAnalysis
from talent_scout.nodes import compute_pay_with_posting_text, send_batches
from talent_scout.salary import parse_pay_quote, quote_appears_in_posting
from talent_scout.skills import (
    check_skill_groups,
    count_shares,
    count_skills,
    names_by_key,
    relation_holds,
    requested_matches,
    seniority_level,
    skill_key,
)


def make_postings(count: int) -> list[dict]:
    return [{"id": str(n), "title": "Data Analyst", "description": "SQL"} for n in range(count)]


def test_send_batches_makes_one_send_per_50_postings():
    sends = send_batches({"postings": make_postings(230)})
    assert len(sends) == 5
    assert [len(send.arg["postings"]) for send in sends] == [50, 50, 50, 50, 30]
    assert all(send.node == "analyse_batch" for send in sends)
    assert len(send_batches({"postings": make_postings(30)})) == 1


SKILLS_PER_POSTING = [["Postgres", "postgresql", "PostgreSQL", "SQL"], ["PostgreSQL", "Node JS"], ["Python", "node.js"]]


# A fixed SkillGroups result, as the model would return it (no model call in these tests).
def members(*pairs: tuple[str, str]) -> list[dict]:
    return [{"name": name, "relation": relation} for name, relation in pairs]


FIXED_GROUPS = [{"display_name": "PostgreSQL", "members": members(("Postgres", "spelling"))}]


@pytest.mark.parametrize(
    "name, display, relation",
    [
        ("RESTful APIs", "REST API", "spelling"),
        ("React.js", "React", "spelling"),
        ("CSS3", "CSS", "version"),
        ("OAuth 2.0", "OAuth", "version"),
        ("Amazon Web Services", "AWS", "abbreviation"),
        ("Microsoft Azure", "Azure", "full_name"),
        ("Apache Kafka", "Kafka", "full_name"),
    ],
)
def test_real_variants_are_confirmed(name, display, relation):
    assert relation_holds(name, display, relation)


@pytest.mark.parametrize(
    "name, display, relation",
    [
        ("SQL", "PL/SQL", "spelling"),  # wrong merges the models made in live runs
        ("SQL", "PL/SQL", "full_name"),
        ("4G LTE", "5G NR", "version"),
        ("VB.NET", ".NET", "version"),
        ("Java", "JavaScript", "abbreviation"),
        ("C", "C#", "spelling"),
        ("React", "JavaScript", "full_name"),
    ],
)
def test_wrong_merges_are_not_confirmed(name, display, relation):
    assert not relation_holds(name, display, relation)


def display_names_for(groups: list[dict]) -> tuple[dict, list[str]]:
    by_key = names_by_key(SKILLS_PER_POSTING)
    display_for, problems = check_skill_groups(sorted(by_key.values()), groups)
    return {key: display_for[name] for key, name in by_key.items()}, problems


def test_skill_key_merges_spelling_but_keeps_cpp_and_csharp_apart():
    assert skill_key("Node.js") == skill_key("node js") == skill_key("NodeJS") == "nodejs"
    assert skill_key("C++") != skill_key("C#")
    assert skill_key("postgresql") == skill_key("PostgreSQL")


def test_variants_in_one_posting_count_once():
    display_for_key, problems = display_names_for(FIXED_GROUPS)
    skills = count_skills(SKILLS_PER_POSTING, display_for_key)
    assert problems == []
    assert skills[0] == {"skill": "PostgreSQL", "postings": 2, "share": pytest.approx(2 / 3)}
    node = [skill for skill in skills if skill["skill"] in ("Node JS", "node.js")]
    assert len(node) == 1 and node[0]["postings"] == 2  # merged by Python's matching key


def test_invented_display_name_is_rejected():
    groups = [{"display_name": "Postgres DB", "members": members(("Postgres", "spelling"), ("PostgreSQL", "spelling"))}]
    display_for_key, problems = display_names_for(groups)
    skills = count_skills(SKILLS_PER_POSTING, display_for_key)
    assert any("invented" in problem for problem in problems)
    assert "Postgres DB" not in [skill["skill"] for skill in skills]


def test_unmapped_name_stays_separate():
    display_for_key, _ = display_names_for(FIXED_GROUPS)
    skills = {skill["skill"]: skill["postings"] for skill in count_skills(SKILLS_PER_POSTING, display_for_key)}
    assert skills["SQL"] == 1 and skills["Python"] == 1  # never merged into PostgreSQL


def test_part_of_or_related_member_is_not_merged():
    groups = [{"display_name": "SQL", "members": members(("PostgreSQL", "part_of"), ("Python", "related"))}]
    display_for_key, problems = display_names_for(groups)
    assert display_for_key[skill_key("PostgreSQL")] == "PostgreSQL"
    assert display_for_key[skill_key("Python")] == "Python"
    assert len([problem for problem in problems if "kept" in problem]) == 2


def test_mislabelled_relation_still_merges_when_another_holds():
    names = ["Azure", "Microsoft Azure"]
    groups = [{"display_name": "Azure", "members": members(("Microsoft Azure", "spelling"))}]  # really a full name
    display_for, problems = check_skill_groups(names, groups)
    assert display_for["Microsoft Azure"] == "Azure" and problems == []


def test_name_in_two_groups_stays_separate():
    names = ["Postgres", "Postgres SQL", "PostgreSQL"]
    groups = [  # both claims pass relation_holds, but "Postgres" is placed twice
        {"display_name": "PostgreSQL", "members": members(("Postgres", "spelling"))},
        {"display_name": "Postgres SQL", "members": members(("Postgres", "full_name"))},
    ]
    display_for, problems = check_skill_groups(names, groups)
    assert display_for["Postgres"] == "Postgres"  # stays its own skill
    assert any("two groups" in problem for problem in problems)


def test_count_shares_includes_unknown():
    shares = count_shares(["remote", "unknown", "remote", "on-site", "unknown", "unknown"])
    assert shares["unknown"] == {"postings": 3, "share": 0.5}
    assert shares["remote"] == {"postings": 2, "share": pytest.approx(1 / 3)}
    assert shares["on-site"]["postings"] == 1


def test_requested_matches():
    values = ["mid", "senior", "mid", "unknown"]
    assert requested_matches(values, "mid") == {"requested": "mid", "postings": 2, "share": 0.5}
    assert requested_matches(values, None) is None


def test_seniority_level_reads_free_text():
    assert seniority_level("mid-level") == "mid"
    assert seniority_level("Senior") == "senior"
    assert seniority_level("junior") == "entry"
    assert seniority_level(None) is None


def test_parse_6_to_10_lpa():
    assert parse_pay_quote("6-10 LPA") == {"min": 600_000, "max": 1_000_000, "period": "year", "currency": "INR"}


def test_parse_other_pay_formats():
    assert parse_pay_quote("₹50,000 per month") == {"min": 50_000, "max": 50_000, "period": "month", "currency": "INR"}
    assert parse_pay_quote("$80k-$100k") == {"min": 80_000, "max": 100_000, "period": None, "currency": "USD"}
    assert parse_pay_quote("$45/hr") == {"min": 45, "max": 45, "period": "hour", "currency": "USD"}
    assert parse_pay_quote("1.2 crore")["min"] == 12_000_000
    assert parse_pay_quote("3+ years, 8 LPA")["min"] == 800_000  # years of experience are not pay
    assert parse_pay_quote("competitive salary") is None


def test_quote_must_appear_in_the_posting():
    posting = {"title": "Data Analyst", "description": "Great team. CTC  6-10 LPA for the right person."}
    assert quote_appears_in_posting("CTC 6-10 LPA", posting)
    assert quote_appears_in_posting("ctc 6-10 lpa", posting)
    assert not quote_appears_in_posting("CTC 8-12 LPA", posting)


def pay_state(postings: list[dict]) -> dict:
    return {
        "postings": postings,
        "market_stats": {"currency": "INR", "local_currency": "INR", "exchange_rate": {"rate": 1.0}},
    }


def stated(quote: str) -> dict:
    return {"stated_pay": {"min": None, "max": None, "period": "unknown", "currency": None, "pay_quote": quote}}


async def test_text_pay_accepted_when_quote_is_found():
    postings = [{"id": "1", "title": "Data Analyst", "description": "Salary: CTC 6-10 LPA.", "salary_min": None}]
    pay, accepted, rejected = await compute_pay_with_posting_text(pay_state(postings), {"1": stated("CTC 6-10 LPA")})
    assert (accepted, rejected) == (1, 0)
    assert pay["disclosed"] == 1 and pay["disclosed_from_text"] == 1
    assert pay["median"] == 800_000  # midpoint of ₹6 lakh and ₹10 lakh a year


async def test_text_pay_rejected_when_quote_is_not_in_posting():
    postings = [{"id": "1", "title": "Data Analyst", "description": "Competitive pay.", "salary_min": None}]
    pay, accepted, rejected = await compute_pay_with_posting_text(pay_state(postings), {"1": stated("CTC 6-10 LPA")})
    assert (accepted, rejected) == (0, 1)
    assert pay["disclosed"] == 0


async def test_text_pay_ignored_when_adzuna_has_real_pay():
    postings = [
        {
            "id": "1",
            "title": "Data Analyst",
            "description": "CTC 6-10 LPA",
            "salary_min": 1_200_000,
            "salary_max": 1_200_000,
            "salary_is_predicted": False,
        }
    ]
    pay, accepted, rejected = await compute_pay_with_posting_text(pay_state(postings), {"1": stated("CTC 6-10 LPA")})
    assert (accepted, rejected) == (0, 0)
    assert pay["median"] == 1_200_000 and pay["disclosed_from_text"] == 0


class FailingModel:
    async def ainvoke(self, messages):
        raise RuntimeError("model unavailable")


class OneAnswerModel:
    async def ainvoke(self, messages):
        return BatchAnalysis(
            postings=[
                PostingAnalysis(posting_id="0", skills=["SQL"], work_mode="remote", seniority="mid", stated_pay=None)
            ]
        )


async def test_failed_batch_is_skipped_and_noted(monkeypatch):
    postings = make_postings(2)
    batches = [send.arg for send in send_batches({"postings": postings})]
    monkeypatch.setattr(nodes, "get_structured_model", lambda *args, **kwargs: FailingModel())
    failed = await nodes.analyse_batch(batches[0])
    assert failed["batch_results"][0]["error"] == "model unavailable"

    second_batch = {"batch_number": 2, "postings": [{"id": "0", "title": "Data Analyst", "description": "SQL"}]}
    monkeypatch.setattr(nodes, "get_structured_model", lambda *args, **kwargs: OneAnswerModel())
    worked = await nodes.analyse_batch(second_batch)

    state = {
        "postings": postings,
        "request": {},
        "batch_results": failed["batch_results"] + worked["batch_results"],
        "market_stats": {
            "currency": "INR",
            "local_currency": "INR",
            "exchange_rate": {"rate": 1.0},
            "fetched_postings": {},
        },
    }
    merged = await nodes.merge_batch_results(state)
    assert any("Batch 1 could not be analysed" in note for note in merged["notes"])
    assert merged["skill_counts"] == [{"skill": "SQL", "postings": 1, "share": 1.0}]


class ForgetfulModel:
    """Answers only for the first posting it is sent each time (or for none, if never_answers)."""

    def __init__(self, never_answers: bool = False):
        self.calls = 0
        self.never_answers = never_answers

    async def ainvoke(self, messages):
        self.calls += 1
        sent = json.loads(messages[1].content)
        answered = [] if self.never_answers else [sent[0]]
        return BatchAnalysis(
            postings=[
                PostingAnalysis(
                    posting_id=p["id"], skills=["SQL"], work_mode="unknown", seniority="unknown", stated_pay=None
                )
                for p in answered
            ]
        )


async def test_missing_postings_are_retried_once(monkeypatch):
    batch = send_batches({"postings": make_postings(2)})[0].arg
    model = ForgetfulModel()
    monkeypatch.setattr(nodes, "get_structured_model", lambda *args, **kwargs: model)
    result = (await nodes.analyse_batch(batch))["batch_results"][0]
    assert model.calls == 2  # the first call missed posting "1"; the retry sent only that one
    assert (result["retried"], result["missing"], len(result["analyses"])) == (1, 0, 2)


async def test_postings_still_missing_are_counted(monkeypatch):
    batch = send_batches({"postings": make_postings(3)})[0].arg
    model = ForgetfulModel(never_answers=True)
    monkeypatch.setattr(nodes, "get_structured_model", lambda *args, **kwargs: model)
    result = (await nodes.analyse_batch(batch))["batch_results"][0]
    assert model.calls == 2  # retried once, not more
    assert (result["retried"], result["missing"]) == (3, 3)


async def test_text_pay_replaces_an_adzuna_estimate():
    postings = [
        {
            "id": "1",
            "title": "Data Analyst",
            "description": "CTC 6-10 LPA",
            "salary_min": 2_000_000,
            "salary_max": 2_000_000,
            "salary_is_predicted": True,
        }
    ]
    pay, accepted, _ = await compute_pay_with_posting_text(pay_state(postings), {"1": stated("CTC 6-10 LPA")})
    assert accepted == 1 and pay["median"] == 800_000
