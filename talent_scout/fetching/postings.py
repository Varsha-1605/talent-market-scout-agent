import re

# Words that do not make a title more specific; ignored when matching titles.
FILLER_WORDS = {"and", "or", "of", "the", "a", "an", "in", "for", "to", "with", "at", "&", "-", "/"}


def clean_posting(raw: dict) -> dict:
    """Keep the fields the agent uses.

    Args:
        raw: one Adzuna result.

    Returns:
        The posting.
    """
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
    }


def title_words(text: str) -> set[str]:
    """A title's words, without punctuation and filler."""
    words = re.findall(r"[a-z0-9+#]+", text.lower())
    return {word for word in words if word not in FILLER_WORDS}


def is_relevant(title: str, title_variants: list[str]) -> bool:
    """Check a title contains every word of a planned title.

    Args:
        title: the posting title.
        title_variants: the planned titles.

    Returns:
        True if it matches one.
    """
    words = title_words(title)
    return any(title_words(variant) <= words for variant in title_variants if title_words(variant))


def normalise_text(text: str) -> str:
    """Prepare text for comparing.

    Args:
        text: any text.

    Returns:
        Lower case, without punctuation or extra spaces.
    """
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


COMPANY_SUFFIXES = {
    "inc",
    "incorporated",
    "corp",
    "corporation",
    "co",
    "company",
    "llc",
    "ltd",
    "limited",
    "plc",
    "lp",
    "llp",
    "pvt",
    "private",
}


def employer_key(name: str) -> str:
    """Make employer names comparable.

    Args:
        name: the employer name.

    Returns:
        The name without case, punctuation or legal suffixes.
    """
    words = re.findall(r"[a-z0-9&]+", name.casefold().replace(".", ""))  # "L.L.C." reads as "llc"
    while len(words) > 1 and words[-1] in COMPANY_SUFFIXES:
        words.pop()
    return " ".join(words)


def has_advertised_pay(posting: dict) -> bool:
    """Check the salary is the employer's own, not an estimate.

    Args:
        posting: the posting.

    Returns:
        True if it is.
    """
    return bool(posting.get("salary_min") or posting.get("salary_max")) and not posting.get("salary_is_predicted")


def dedupe_postings(postings: list[dict], repeated_ids: set[str] | None = None) -> list[dict]:
    """Remove repeated ads.

    Args:
        postings: the postings.
        repeated_ids: collects the ids of repeats, if given.

    Returns:
        The unique postings.
    """
    # The title must match as well as the text: Adzuna gives only the start, often the employer's
    # introduction.
    seen_ids = set()
    seen_jobs = set()
    seen_texts = set()
    unique = []
    for posting in sorted(postings, key=lambda p: not has_advertised_pay(p)):  # a stable sort
        if posting["id"] in seen_ids:
            continue
        seen_ids.add(posting["id"])
        employer = employer_key(posting["company"])
        title = normalise_text(posting["title"])
        job_key = (title, employer, normalise_text(posting["location"]))
        text = normalise_text(posting.get("description", ""))
        text_key = (employer, title, text) if employer and text else None
        if job_key in seen_jobs or text_key in seen_texts:
            if repeated_ids is not None:
                repeated_ids.add(posting["id"])
            continue
        seen_jobs.add(job_key)
        if text_key:
            seen_texts.add(text_key)
        unique.append(posting)
    return unique
