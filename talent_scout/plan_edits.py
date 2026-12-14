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


def describe_plan_changes(before: dict, after: dict) -> list[str]:
    """Put the user's plan edits into plain words.

    Args:
        before: the plan before.
        after: the plan after.

    Returns:
        One line per change.
    """
    changes = []
    old_titles, new_titles = before["title_variants"], after["title_variants"]
    changes += [f"Removed title: {title}" for title in old_titles if title not in new_titles]
    changes += [f"Added title: {title}" for title in new_titles if title not in old_titles]
    if not changes and old_titles != new_titles:
        changes.append(f"Main title: {new_titles[0]}")
    if before["location"] != after["location"]:
        changes.append(f"Location: {before['location'] or 'whole country'} → {after['location'] or 'whole country'}")
    if before["country_code"] != after["country_code"]:
        changes.append(f"Country: {before['country_code']} → {after['country_code']}")
    if before["max_days_old"] != after["max_days_old"]:
        changes.append(f"Date range: {before['max_days_old']} → {after['max_days_old']} days")
    if before["target_postings"] != after["target_postings"]:
        changes.append(f"Target: {before['target_postings']} → {after['target_postings']}")
    return changes


def apply_plan_edits(plan: dict, edits: dict) -> tuple[dict, list[str], list[str]]:
    """Apply the edits that pass the plan's checks.

    Args:
        plan: the search plan.
        edits: field names and new values.

    Returns:
        The new plan, the accepted edits and the rejected ones.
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
