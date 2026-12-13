"""Turning each posting's salary into one annual figure in the brief's currency, or excluding it with a reason."""

# The currency Adzuna reports salaries in, per country.
LOCAL_CURRENCY = {
    "in": "INR", "us": "USD", "gb": "GBP", "au": "AUD", "br": "BRL", "ca": "CAD", "ch": "CHF", "mx": "MXN",
    "nz": "NZD", "pl": "PLN", "sg": "SGD", "za": "ZAR",
    "at": "EUR", "be": "EUR", "de": "EUR", "es": "EUR", "fr": "EUR", "it": "EUR", "nl": "EUR",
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


def default_currency(country_code: str) -> str:
    """India -> INR; every other country -> USD."""
    return "INR" if country_code == "in" else "USD"


def normalise_salary(posting: dict, local_currency: str, rate: float) -> dict:
    """One posting's pay as an annual amount in the brief's currency.

    Returns {"annual": float | None, "status": ...}. Status is one of:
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
    if midpoint < 1 or midpoint > implausible_above:
        return {"annual": None, "status": "implausible"}
    if midpoint < hourly_below:
        return {"annual": midpoint * HOURS_PER_YEAR * rate, "status": "hourly_converted"}
    if midpoint < monthly_below:
        return {"annual": midpoint * MONTHS_PER_YEAR * rate, "status": "monthly_converted"}
    return {"annual": midpoint * rate, "status": "annual"}
