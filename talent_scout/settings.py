"""Settings read once from environment variables (.env locally, real env vars on the server)."""

import os

from dotenv import load_dotenv

load_dotenv()

MAIN_MODEL_NAME = os.getenv("MAIN_MODEL_NAME", "gpt-4o")
FAST_MODEL_NAME = os.getenv("FAST_MODEL_NAME", "gpt-4o-mini")

# Batch analysis and skill grouping run on the main model (gpt-4o-mini missed postings and merged
# different skills). Set to True to run them on FAST_MODEL_NAME instead; the other model is the fallback.
ANALYSIS_USES_FAST_MODEL = False

ADZUNA_APP_ID = os.getenv("ADZUNA_APP_ID", "")
ADZUNA_APP_KEY = os.getenv("ADZUNA_APP_KEY", "")
ADZUNA_BASE_URL = "https://api.adzuna.com/v1/api/jobs"
MAX_ADZUNA_CALLS_PER_RUN = int(os.getenv("MAX_ADZUNA_CALLS_PER_RUN", "25"))
USE_CACHE = os.getenv("USE_CACHE", "true").strip().lower() in ("1", "true", "yes")

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()  # blank or whitespace: memory mode

# Daily limits on runs started from the web page, to protect the API budget.
MAX_RUNS_PER_IP_PER_DAY = int(os.getenv("MAX_RUNS_PER_IP_PER_DAY") or "5")
MAX_RUNS_PER_DAY = int(os.getenv("MAX_RUNS_PER_DAY") or "40")

# Countries the Adzuna jobs API covers: two-letter code -> name.
ADZUNA_COUNTRIES = {
    "at": "Austria",
    "au": "Australia",
    "be": "Belgium",
    "br": "Brazil",
    "ca": "Canada",
    "ch": "Switzerland",
    "de": "Germany",
    "es": "Spain",
    "fr": "France",
    "gb": "United Kingdom",
    "in": "India",
    "it": "Italy",
    "mx": "Mexico",
    "nl": "Netherlands",
    "nz": "New Zealand",
    "pl": "Poland",
    "sg": "Singapore",
    "us": "United States",
    "za": "South Africa",
}


def is_supported_country(country_code: str | None) -> bool:
    """True if Adzuna has job data for this two-letter country code."""
    return bool(country_code) and country_code.strip().lower() in ADZUNA_COUNTRIES


def supported_countries_text() -> str:
    """The supported countries as one readable line, for error messages."""
    by_name = sorted(ADZUNA_COUNTRIES.items(), key=lambda item: item[1])
    return ", ".join(f"{name} ({code})" for code, name in by_name)
