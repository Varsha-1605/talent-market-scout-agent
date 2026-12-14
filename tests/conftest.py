"""Test data shared by more than one test file."""

from talent_scout.models import ActionPointDraft, BriefDraft, InsightDraft

TEXAS_PLAN = {
    "title_variants": ["Software Engineer", "Software Developer", "Systems Engineer"],
    "location": "Texas",
    "country_code": "us",
    "max_days_old": 30,
    "target_postings": 500,
}


def pay_stats(disclosed: int, spread: float = 0.3) -> dict:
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


def draft(summary: str, reason: str = "Demand is high and the pay spread is normal.") -> BriefDraft:
    return BriefDraft(
        summary=summary,
        insights=[InsightDraft(fact_ids=[1], text="A.")] * 3,
        action_points=[ActionPointDraft(fact_ids=[1], text="Show pay in the ad.")],
        outlook_reason=reason,
    )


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
                    **pay_stats(disclosed),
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


class FakeBriefModel:
    """Stands in for the model that writes the brief."""

    async def ainvoke(self, messages):
        return draft("There are 198 open jobs. Pay is shown by few.")
