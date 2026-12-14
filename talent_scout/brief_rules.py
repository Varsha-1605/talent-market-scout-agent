from talent_scout.text_formatting import count_of

# The thresholds are judgement calls, not calibrated against hiring outcomes.
# Confidence tags: how many postings stand behind an insight.
HIGH_CONFIDENCE_MIN_POSTINGS = 50
MEDIUM_CONFIDENCE_MIN_POSTINGS = 15

# Consistency caps, applied after the count rule.
WIDE_PAY_SPREAD = 0.50  # also an outlook signal
MIN_SKILL_SHARE_FOR_HIGH = 0.20

# Outlook signals.
DEMAND_WINDOW_DAYS = 30  # the demand thresholds are set for open jobs posted in this many days
HIGH_DEMAND_MARKET_SIZE = 1000
LOW_DEMAND_MARKET_SIZE = 150
NARROW_PAY_SPREAD = 0.25
MIN_PAY_POSTINGS_FOR_SPREAD = 15  # with fewer disclosed salaries the spread is "unknown"
MIN_PAY_POSTINGS_FOR_BAND = 3  # with fewer, there is no percentile band: the advertised ranges are shown

CONFIDENCE_ORDER = ["Low", "Medium", "High"]


def confidence_for(posting_count: int) -> str:
    """Tag confidence by the number of postings.

    Args:
        posting_count: postings behind it.

    Returns:
        "High", "Medium" or "Low".
    """
    if posting_count >= HIGH_CONFIDENCE_MIN_POSTINGS:
        return "High"
    if posting_count >= MEDIUM_CONFIDENCE_MIN_POSTINGS:
        return "Medium"
    return "Low"


def cap_at_medium(confidence: str) -> str:
    """Lower High to Medium.

    Args:
        confidence: the tag.

    Returns:
        The capped tag.
    """
    return "Medium" if confidence == "High" else confidence


def lowest_confidence(confidences: list[str]) -> str:
    """Take the weakest of several tags.

    Args:
        confidences: the tags.

    Returns:
        The lowest tag.
    """
    return min(confidences, key=CONFIDENCE_ORDER.index)


def cap_pay_confidence(confidence: str, pay_spread: float | None) -> str:
    """Capped at Medium when the pay spread is wide."""
    if pay_spread is not None and pay_spread >= WIDE_PAY_SPREAD:
        return cap_at_medium(confidence)
    return confidence


def cap_skill_confidence(confidence: str, share: float) -> str:
    """Cap a skill's confidence when few postings ask for it.

    Args:
        confidence: the tag.
        share: share of postings asking for the skill.

    Returns:
        The capped tag.
    """
    if share < MIN_SKILL_SHARE_FOR_HIGH:
        return cap_at_medium(confidence)
    return confidence


def choose_salary_band(pay: dict | None) -> dict:
    """Build the salary band from disclosed pay.

    Args:
        pay: the pay statistics.

    Returns:
        The band, its confidence and a thin-data note.
    """
    # Only disclosed pay from fetched postings is used, never Adzuna's market-wide histogram.
    pay = pay or {}
    disclosed = pay.get("disclosed", 0)
    if not disclosed:
        return {
            "available": False,
            "disclosed": 0,
            "confidence": None,
            "note": "Not enough disclosed pay for a salary band.",
        }
    if disclosed < MIN_PAY_POSTINGS_FOR_BAND:
        return {
            "available": True,
            "low": None,
            "median": None,
            "high": None,
            "advertised_ranges": pay["advertised_ranges"],
            "disclosed": disclosed,
            "source": "fetched_postings",
            "confidence": "Low",
            "note": f"No salary band: only {count_of(disclosed, 'disclosed salary', 'disclosed salaries')} "
            f"(a band needs at least {MIN_PAY_POSTINGS_FOR_BAND}).",
        }
    band = {
        "available": True,
        "advertised_ranges": [],
        "low": pay["p25"],
        "median": pay["median"],
        "high": pay["p75"],
        "disclosed": disclosed,
        "source": "fetched_postings",
    }
    if disclosed < MIN_PAY_POSTINGS_FOR_SPREAD:
        band["confidence"] = "Low"
        band["note"] = (
            f"Salary band tagged Low: only {count_of(disclosed, 'disclosed salary', 'disclosed salaries')} "
            f"(fewer than {MIN_PAY_POSTINGS_FOR_SPREAD})."
        )
    else:
        band["confidence"] = cap_pay_confidence(confidence_for(disclosed), pay["pay_spread"])
        band["note"] = None
    return band


def demand_level(market_size: int | None) -> str:
    """Rate demand from the open-job count.

    Args:
        market_size: open jobs, or None.

    Returns:
        The demand level.
    """
    if market_size is None:
        return "unknown"
    if market_size >= HIGH_DEMAND_MARKET_SIZE:
        return "high"
    if market_size < LOW_DEMAND_MARKET_SIZE:
        return "low"
    return "medium"


def spread_level(pay_spread: float | None, disclosed: int) -> str:
    """Rate how widely pay varies.

    Args:
        pay_spread: middle 50% over the median.
        disclosed: disclosed salaries.

    Returns:
        The spread level.
    """
    if pay_spread is None or disclosed < MIN_PAY_POSTINGS_FOR_SPREAD:
        return "unknown"
    if pay_spread >= WIDE_PAY_SPREAD:
        return "wide"
    if pay_spread < NARROW_PAY_SPREAD:
        return "narrow"
    return "normal"


def decide_outlook(signals: dict) -> str:
    """Choose the outlook label.

    Args:
        signals: the level of demand and pay spread.

    Returns:
        "Hard to fill", "Favourable" or "Competitive".
    """
    if signals["demand"] == "high" and signals["pay_spread"] == "wide":
        return "Hard to fill"
    if signals["demand"] == "low" and signals["pay_spread"] != "wide":
        return "Favourable"
    return "Competitive"
