"""Applying the user's edits to the search plan at the plan pause."""

from pydantic import ValidationError

from talent_scout.models import SearchPlan
from talent_scout.settings import is_supported_country

# Short names the user may type -> the SearchPlan field they change.
EDIT_KEYS = {
    "titles": "title_variants",
    "title_variants": "title_variants",
    "location": "location",
    "country": "country_code",
    "country_code": "country_code",
    "days": "max_days_old",
    "max_days_old": "max_days_old",
    "target": "target_postings",
    "target_postings": "target_postings",
}


def apply_plan_edits(plan: dict, edits: dict) -> tuple[dict, list[str], list[str]]:
    """Apply each edit on its own, keeping only the ones that pass SearchPlan's checks.

    Returns (new plan, accepted edits, rejected edits with the reason).
    """
    new_plan = dict(plan)
    accepted = []
    rejected = []
    for key, value in edits.items():
        field = EDIT_KEYS.get(str(key).strip().lower())
        if field is None:
            rejected.append(f"{key}: unknown field (use one of: titles, location, country, days, target)")
            continue
        if field == "title_variants" and isinstance(value, str):
            value = [title.strip() for title in value.split(";") if title.strip()]
        if field == "country_code":
            value = str(value).strip().lower()
            if not is_supported_country(value):
                rejected.append(f"{key}={value}: Adzuna does not cover this country")
                continue
        try:
            checked = SearchPlan.model_validate({**new_plan, field: value})
        except ValidationError as error:
            reason = error.errors()[0]["msg"]
            rejected.append(f"{key}={value}: {reason}")
            continue
        new_plan = checked.model_dump()
        accepted.append(f"{field}: {plan.get(field)} -> {new_plan[field]}")
    return new_plan, accepted, rejected
