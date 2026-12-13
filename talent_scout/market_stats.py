"""Market numbers computed in plain Python from the postings (never by the LLM)."""

import re
import statistics
from collections import Counter
from datetime import datetime, timezone

from talent_scout.scoring import MIN_PAY_POSTINGS_FOR_BAND

USED_STATUSES = ("annual", "hourly_converted", "monthly_converted")


def compute_salary_stats(salaries: list[dict]) -> dict:
    """Pay statistics from normalised salaries (one per posting, see salary.normalise_salary).

    Median and middle 50% (25th-75th percentile) use only disclosed, usable pay.
    """
    statuses = Counter(salary["status"] for salary in salaries)
    used = [salary for salary in salaries if salary["status"] in USED_STATUSES]
    amounts = sorted(salary["annual"] for salary in used)
    stats = {
        "postings": len(salaries),
        "disclosed": len(amounts),
        "disclosed_from_text": sum(
            1 for salary in salaries if salary["status"] in USED_STATUSES and salary.get("source") == "posting text"
        ),
        "disclosure_share": len(amounts) / len(salaries) if salaries else 0.0,
        "median": None,
        "p25": None,
        "p75": None,
        "pay_spread": None,  # (p75 - p25) / median
        # With too few for a band, each posting's own range is shown instead.
        "advertised_ranges": [{"low": s["low"], "high": s["high"]} for s in used] if len(used) < MIN_PAY_POSTINGS_FOR_BAND else [],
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
        posted = datetime.fromisoformat(created.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None
    return max((now - posted).total_seconds() / 86400, 0.0)


def compute_recency(postings: list[dict], now: datetime | None = None) -> dict:
    """How recent the postings are: counts and shares in the last 7 and 30 days, and the median age."""
    now = now or datetime.now(timezone.utc)
    ages = [age for age in (posting_age_days(posting.get("created", ""), now) for posting in postings) if age is not None]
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


COMPANY_SUFFIXES = {"inc", "incorporated", "corp", "corporation", "co", "company", "llc", "ltd", "limited", "plc", "lp", "llp"}


def employer_key(name: str) -> str:
    """Compare employer names without case, punctuation or legal suffixes: "Oracle Corporation" = "Oracle"."""
    words = re.findall(r"[a-z0-9&]+", name.casefold())
    while len(words) > 1 and words[-1] in COMPANY_SUFFIXES:
        words.pop()
    return " ".join(words)


def top_employers(postings: list[dict], limit: int = 10) -> list[dict]:
    """Employers with the most postings. Name variants are counted together and shown in their
    most common spelling; blank names are skipped."""
    counts = Counter()
    spellings = Counter()
    for posting in postings:
        name = posting.get("company", "").strip()
        if not name:
            continue
        counts[employer_key(name)] += 1
        spellings[name] += 1
    display_name = {}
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
