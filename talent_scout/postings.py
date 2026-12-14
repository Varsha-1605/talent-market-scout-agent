"""Turning raw Adzuna results into clean postings: cleaning, de-duplication, relevance."""

import re

# Words that do not make a title more specific; ignored when matching titles.
FILLER_WORDS = {"and", "or", "of", "the", "a", "an", "in", "for", "to", "with", "at", "&", "-", "/"}


def clean_posting(raw: dict) -> dict:
    """Keep only the fields the agent uses, with safe defaults for missing ones."""
    return {
        "id": str(raw.get("id", "")),
        "title": (raw.get("title") or "").strip(),
        "company": ((raw.get("company") or {}).get("display_name") or "").strip(),
        "location": ((raw.get("location") or {}).get("display_name") or "").strip(),
        "description": (raw.get("description") or "").strip(),
        "created": raw.get("created", ""),
        "salary_min": raw.get("salary_min"),
        "salary_max": raw.get("salary_max"),
        "salary_is_predicted": str(raw.get("salary_is_predicted", "0")) == "1",
        "contract_time": raw.get("contract_time"),
        "url": raw.get("redirect_url", ""),
    }


def title_words(text: str) -> set[str]:
    """Lower-case words of a title, without punctuation and filler words."""
    words = re.findall(r"[a-z0-9+#]+", text.lower())
    return {word for word in words if word not in FILLER_WORDS}


def is_relevant(title: str, title_variants: list[str]) -> bool:
    """True if the posting title contains every word of at least one planned title variant.

    e.g. "Senior Data Analyst - SQL" matches "Data Analyst"; "Data Engineer" does not.
    """
    words = title_words(title)
    return any(title_words(variant) <= words for variant in title_variants if title_words(variant))


def normalise_text(text: str) -> str:
    """Lower-case text with punctuation and extra spaces removed, for comparing postings."""
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


COMPANY_SUFFIXES = {"inc", "incorporated", "corp", "corporation", "co", "company", "llc", "ltd", "limited", "plc",
                    "lp", "llp", "pvt", "private"}


def employer_key(name: str) -> str:
    """Compare employer names without case, punctuation or legal suffixes: "ACME Pvt. Ltd." = "Acme"."""
    words = re.findall(r"[a-z0-9&]+", name.casefold().replace(".", ""))  # "L.L.C." reads as "llc"
    while len(words) > 1 and words[-1] in COMPANY_SUFFIXES:
        words.pop()
    return " ".join(words)


def dedupe_postings(postings: list[dict]) -> list[dict]:
    """Remove duplicates: first by Adzuna id, then by the same title + company + location.

    The second check catches the same job posted twice under different ids. The first copy is kept.
    """
    seen_ids = set()
    seen_jobs = set()
    unique = []
    for posting in postings:
        job_key = (normalise_text(posting["title"]), employer_key(posting["company"]), normalise_text(posting["location"]))
        if posting["id"] in seen_ids or job_key in seen_jobs:
            continue
        seen_ids.add(posting["id"])
        seen_jobs.add(job_key)
        unique.append(posting)
    return unique
