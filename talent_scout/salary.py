"""Turning each posting's salary into one annual figure in the brief's currency, or excluding it with a reason."""

import re

# The currency Adzuna reports salaries in, per country.
LOCAL_CURRENCY = {
    "in": "INR",
    "us": "USD",
    "gb": "GBP",
    "au": "AUD",
    "br": "BRL",
    "ca": "CAD",
    "ch": "CHF",
    "mx": "MXN",
    "nz": "NZD",
    "pl": "PLN",
    "sg": "SGD",
    "za": "ZAR",
    "at": "EUR",
    "be": "EUR",
    "de": "EUR",
    "es": "EUR",
    "fr": "EUR",
    "it": "EUR",
    "nl": "EUR",
}

HOURS_PER_YEAR = 2080  # 40 hours x 52 weeks
MONTHS_PER_YEAR = 12

# How to read a salary figure in local currency: (hourly if below, monthly if below, implausible if above).
# Anything between the monthly cut-off and the top is taken as annual.
# Example, INR: 800 -> hourly; 60,000 -> monthly; 9,00,000 -> annual; 20 crore -> implausible.
PERIOD_CUTOFFS = {
    "USD": (300, 10_000, 1_000_000),
    "GBP": (250, 8_000, 800_000),
    "EUR": (250, 9_000, 900_000),
    "CHF": (300, 12_000, 1_000_000),
    "AUD": (400, 15_000, 1_500_000),
    "CAD": (400, 15_000, 1_500_000),
    "NZD": (400, 15_000, 1_500_000),
    "SGD": (400, 15_000, 1_500_000),
    "INR": (2_000, 100_000, 100_000_000),
    "BRL": (1_000, 40_000, 5_000_000),
    "MXN": (3_000, 150_000, 20_000_000),
    "PLN": (1_000, 40_000, 4_000_000),
    "ZAR": (3_000, 150_000, 20_000_000),
}


PERIOD_FACTORS = {"year": 1, "month": MONTHS_PER_YEAR, "hour": HOURS_PER_YEAR}

# Words in a pay quote that give its unit, period or currency.
UNIT_MULTIPLIERS = {
    "k": 1_000,
    "l": 100_000,
    "lakh": 100_000,
    "lakhs": 100_000,
    "lac": 100_000,
    "lacs": 100_000,
    "lpa": 100_000,
    "cr": 10_000_000,
    "crore": 10_000_000,
    "crores": 10_000_000,
    "m": 1_000_000,
    "mn": 1_000_000,
    "million": 1_000_000,
}
PERIOD_WORDS = {
    "year": ("lpa", "per annum", "p.a", "annum", "annual", "a year", "per year", "/year", "/yr", "yearly", "ctc"),
    "month": ("per month", "a month", "/month", "/mo", "monthly", " pm", "p.m"),
    "hour": ("per hour", "an hour", "/hour", "/hr", "hourly", " ph", "p/h"),
}
# Signs and words that name a currency, checked in this order. A word counts only on its own: "rs" must
# not be found inside "hours" or "dollars", nor "lac" inside "placement".
CURRENCY_PATTERNS = {
    "INR": re.compile(r"₹|(?<![a-z])(rs|inr|lpa|lakhs?|lacs?|crores?)(?![a-z])"),
    "USD": re.compile(r"\$|(?<![a-z])(usd|us dollars?)(?![a-z])"),
    "GBP": re.compile(r"£|(?<![a-z])gbp(?![a-z])"),
    "EUR": re.compile(r"€|(?<![a-z])eur(?![a-z])"),
}
# Numbers in a pay quote that are not pay: "3+ years", "40 hours", "10%", "401k" (the US retirement plan).
NOT_PAY_AFTER_NUMBER = re.compile(r"\s*\+?\s*((years?|yrs?|hours|hrs)\b|%)")
RETIREMENT_PLAN = re.compile(r"(?<![$£€₹\d,.])401\s*\(?k\b\)?")
NUMBER_WITH_UNIT = re.compile(
    r"(\d[\d,]*(?:\.\d+)?)\s*(lakhs?|lacs?|lpa|crores?|cr|million|mn|k|l|m)?\b", re.IGNORECASE
)
# A number below this with no unit of its own takes the unit written for the other end of the range.
SHORT_NUMBER_LIMIT = 1_000


def parse_pay_quote(quote: str) -> dict | None:
    """Read min, max, period and currency from pay text such as "CTC 6-10 LPA" or "$45/hr".

    A unit belongs to its own number, except that a short number shares the other end's unit
    ("6-10 LPA" -> 6 lakh to 10 lakh; "$120,000 plus 50k" leaves 120,000 as it is).
    Returns None if the text holds no number.
    """
    text = RETIREMENT_PLAN.sub(" ", quote.lower())
    matches = [
        (float(match.group(1).replace(",", "")), match.group(2) or "")
        for match in NUMBER_WITH_UNIT.finditer(text)
        if not NOT_PAY_AFTER_NUMBER.match(text, match.end())
    ][:2]
    if not matches:
        return None
    shared_unit = next((unit for _, unit in reversed(matches) if unit), "")
    amounts = []
    for number, unit in matches:
        if not unit and number < SHORT_NUMBER_LIMIT:
            unit = shared_unit
        amounts.append(number * UNIT_MULTIPLIERS.get(unit, 1))

    period = next((name for name, words in PERIOD_WORDS.items() if any(word in text for word in words)), None)
    currency = next((code for code, pattern in CURRENCY_PATTERNS.items() if pattern.search(text)), None)
    return {"min": min(amounts), "max": max(amounts), "period": period, "currency": currency}


def quote_appears_in_posting(quote: str, posting: dict) -> bool:
    """True if the quote is found word for word in the posting's title or description (case and spacing ignored)."""

    def flatten(text: str) -> str:
        return " ".join(text.lower().split())

    wanted = flatten(quote)
    return bool(wanted) and (
        wanted in flatten(posting.get("title", "")) or wanted in flatten(posting.get("description", ""))
    )


def default_currency(country_code: str) -> str:
    """India -> INR; every other country -> USD."""
    return "INR" if country_code == "in" else "USD"


def normalise_salary(posting: dict, local_currency: str, rate: float) -> dict:
    """One posting's pay as an annual amount in the brief's currency.

    `posting` has salary_min, salary_max and, when the period is known (pay from the posting text),
    salary_period ("year", "month" or "hour"). Without a period, the cut-offs decide.
    Returns {"annual": float | None, "status": ...}; a usable salary also has "low" and "high", the
    advertised range in the same units ("annual" is its midpoint). Status is one of:
    annual, hourly_converted, monthly_converted (used in pay stats), or
    predicted, missing, implausible (left out of pay stats).
    """
    if posting.get("salary_is_predicted"):
        return {"annual": None, "status": "predicted"}  # Adzuna's estimate, not disclosed by the employer

    low, high = posting.get("salary_min"), posting.get("salary_max")
    amounts = [float(value) for value in (low, high) if value]
    if not amounts:
        return {"annual": None, "status": "missing"}
    midpoint = sum(amounts) / len(amounts)

    hourly_below, monthly_below, implausible_above = PERIOD_CUTOFFS[local_currency]
    period = posting.get("salary_period")
    if period not in PERIOD_FACTORS:
        if midpoint < hourly_below:
            period = "hour"
        elif midpoint < monthly_below:
            period = "month"
        else:
            period = "year"
    annual_local = midpoint * PERIOD_FACTORS[period]
    if annual_local < 1 or annual_local > implausible_above:
        return {"annual": None, "status": "implausible"}
    status = {"year": "annual", "month": "monthly_converted", "hour": "hourly_converted"}[period]
    to_annual = PERIOD_FACTORS[period] * rate
    return {
        "annual": annual_local * rate,
        "low": min(amounts) * to_annual,
        "high": max(amounts) * to_annual,
        "status": status,
    }
