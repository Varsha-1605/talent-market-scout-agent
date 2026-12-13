"""Turning raw Adzuna results into small, clean posting dicts."""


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
