"""Which postings count: relevant titles, repeated ads and employer names."""

import pytest

from talent_scout.market_stats import top_employers
from talent_scout.postings import dedupe_postings, employer_key, is_relevant


def posting(id_, title, company="Acme", location="Bangalore"):
    return {"id": id_, "title": title, "company": company, "location": location}


def test_dedupe_by_id_and_by_title_company_location():
    postings = [
        posting("1", "Data Analyst"),
        posting("1", "Data Analyst (copy)"),  # same id
        posting("2", "Data  Analyst", company="ACME", location="bangalore"),  # same job, new id
        posting("3", "Data Analyst", company="Other Co"),
    ]
    assert [p["id"] for p in dedupe_postings(postings)] == ["1", "3"]


def test_is_relevant():
    variants = ["Data Analyst", "BI Analyst"]
    assert is_relevant("Senior Data Analyst - SQL", variants)
    assert is_relevant("BI Analyst (Power BI)", variants)
    assert not is_relevant("Data Engineer", variants)
    assert not is_relevant("Business Analyst", variants)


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
