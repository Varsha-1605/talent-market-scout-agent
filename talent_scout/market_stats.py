"""Market numbers computed in plain Python from the postings (never by the LLM)."""

import statistics
from collections import Counter
from datetime import UTC, datetime
from typing import Any

from talent_scout.brief_rules import MIN_PAY_POSTINGS_FOR_BAND
from talent_scout.postings import employer_key

USED_STATUSES = ("annual", "hourly_converted", "monthly_converted")


def keep_one_salary_per_key(salaries: list[dict], key_of) -> list[dict]:
    """One salary for each key, taking the middle one where they differ. A salary whose key is None is kept."""
    groups: dict[object, list[dict]] = {}
    for number, salary in enumerate(salaries):
        key = key_of(salary)
        groups.setdefault(number if key is None else key, []).append(salary)
    return [sorted(group, key=lambda s: s["annual"])[(len(group) - 1) // 2] for group in groups.values()]


def collapse_repeats(salaries: list[dict]) -> list[dict]:
    """So one employer's repeated ads can't dominate: one salary per employer and title, then one per
    employer and pay range (the same pay on differently titled ads)."""

    def title_key(salary):
        return (salary["employer"], salary["title"]) if salary.get("employer") else None

    def range_key(salary):
        return (salary["employer"], salary["low"], salary["high"]) if salary.get("employer") else None

    return keep_one_salary_per_key(keep_one_salary_per_key(salaries, title_key), range_key)


def compute_salary_stats(salaries: list[dict]) -> dict:
    """Pay statistics from normalised salaries (one per posting, see salary.normalise_salary).

    Median and middle 50% (25th-75th percentile) use only disclosed, usable pay, with one employer's repeats
    counted once (see collapse_repeats):
    "disclosed" counts those salaries, "disclosed_postings" the postings that show pay.
    """
    statuses = Counter(salary["status"] for salary in salaries)
    with_pay = [salary for salary in salaries if salary["status"] in USED_STATUSES]
    used = collapse_repeats(with_pay)
    amounts = sorted(salary["annual"] for salary in used)
    stats: dict[str, Any] = {
        "postings": len(salaries),
        "disclosed": len(amounts),
        "disclosed_postings": len(with_pay),
        "duplicates_collapsed": len(with_pay) - len(used),
        "disclosed_from_text": sum(
            1 for salary in salaries if salary["status"] in USED_STATUSES and salary.get("source") == "posting text"
        ),
        "disclosure_share": len(with_pay) / len(salaries) if salaries else 0.0,
        "median": None,
        "p25": None,
        "p75": None,
        "pay_spread": None,  # (p75 - p25) / median
        # With too few for a band, each posting's own range is shown instead.
        "advertised_ranges": [{"low": s["low"], "high": s["high"]} for s in used]
        if len(used) < MIN_PAY_POSTINGS_FOR_BAND
        else [],
        "hourly_converted": statuses["hourly_converted"],
        "monthly_converted": statuses["monthly_converted"],
        "excluded_predicted": statuses["predicted"],
        "excluded_missing": statuses["missing"],
        "excluded_implausible": statuses["implausible"],
    }
    if not amounts:
        return stats
    stats["median"] = statistics.median(amounts)
    if len(amounts) >= 2:
        stats["p25"], _, stats["p75"] = statistics.quantiles(amounts, n=4, method="inclusive")
    else:
        stats["p25"] = stats["p75"] = amounts[0]
    stats["pay_spread"] = (stats["p75"] - stats["p25"]) / stats["median"] if stats["median"] else None
    return stats


def posting_age_days(created: str, now: datetime) -> float | None:
    """Days since Adzuna's created date (ISO text), or None if it is missing or unreadable."""
    try:
        posted = datetime.fromisoformat(created)
    except (TypeError, ValueError):
        return None
    return max((now - posted).total_seconds() / 86400, 0.0)


def compute_recency(postings: list[dict], now: datetime | None = None) -> dict:
    """How recent the postings are: counts and shares in the last 7 and 30 days, and the median age."""
    now = now or datetime.now(UTC)
    ages = [
        age for age in (posting_age_days(posting.get("created", ""), now) for posting in postings) if age is not None
    ]
    last_7 = sum(1 for age in ages if age <= 7)
    last_30 = sum(1 for age in ages if age <= 30)
    total = len(postings)
    return {
        "postings_with_date": len(ages),
        "posted_last_7_days": last_7,
        "share_last_7_days": last_7 / total if total else 0.0,
        "posted_last_30_days": last_30,
        "share_last_30_days": last_30 / total if total else 0.0,
        "median_age_days": statistics.median(ages) if ages else None,
    }


MAX_EMPLOYERS_LISTED = 10


def top_employers(postings: list[dict], limit: int = MAX_EMPLOYERS_LISTED) -> list[dict]:
    """Employers with the most postings. Name variants are counted together and shown in their
    most common spelling; blank names are skipped."""
    counts: Counter[str] = Counter()
    spellings: Counter[str] = Counter()
    for posting in postings:
        name = posting.get("company", "").strip()
        if not name:
            continue
        counts[employer_key(name)] += 1
        spellings[name] += 1
    display_name: dict[str, str] = {}
    for name, _ in spellings.most_common():
        display_name.setdefault(employer_key(name), name)
    return [{"company": display_name[key], "postings": count} for key, count in counts.most_common(limit)]


def convert_histogram(histogram: dict | None, rate: float) -> dict | None:
    """Adzuna's market-wide histogram {bucket lower bound: job count} in the brief's currency, lowest first."""
    if not histogram:
        return None
    buckets = sorted((float(lower), int(jobs)) for lower, jobs in histogram.items())
    return {
        "buckets": [{"from": lower * rate, "jobs": jobs} for lower, jobs in buckets],
        "total_jobs": sum(jobs for _, jobs in buckets),
    }
