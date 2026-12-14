import re
from collections import Counter
from difflib import SequenceMatcher


def skill_key(name: str) -> str:
    """Matching key: lower case without punctuation, keeping "+" and "#"."""
    return re.sub(r"[^a-z0-9+#]", "", name.lower())


def names_by_key(skills_per_posting: list[list[str]]) -> dict[str, str]:
    """Pick the most common spelling of each skill.

    Args:
        skills_per_posting: each posting's skills.

    Returns:
        Display name per matching key.
    """
    spellings = Counter(
        " ".join(skill.split()) for skills in skills_per_posting for skill in skills if skill_key(skill)
    )
    best: dict[str, str] = {}
    for spelling, _ in spellings.most_common():
        best.setdefault(skill_key(spelling), spelling)
    return best


# Relations that mean "the same skill written differently". part_of and related mean a different skill.
SAME_SKILL_RELATIONS = {"spelling", "abbreviation", "full_name", "version"}
MIN_SPELLING_SIMILARITY = 0.75


def words_of(name: str) -> list[str]:
    """Words split on spaces and hyphens, so "PL/SQL" stays one."""
    return [skill_key(word) for word in re.split(r"[\s\-]+", name) if skill_key(word)]


def relation_holds(name: str, display: str, relation: str) -> bool:
    """Confirm the model's claimed relation from the names alone."""
    key, display_key = skill_key(name), skill_key(display)
    # "RESTful APIs" is "REST API", but "SQL" is not "PL/SQL".
    if relation == "spelling":
        similar = SequenceMatcher(None, key, display_key).ratio() >= MIN_SPELLING_SIMILARITY
        return similar and key[:3] == display_key[:3]
    # "CSS3" is "CSS", but "4G LTE" is not "5G NR".
    if relation == "version":
        return re.sub(r"[0-9]", "", key) == re.sub(r"[0-9]", "", display_key) != ""
    # Initials ("AWS") or whole words in order ("Azure" in "Microsoft Azure").
    if relation in ("full_name", "abbreviation"):
        short, long = sorted([name, display], key=lambda text: len(skill_key(text)))
        short_words, long_words = words_of(short), words_of(long)
        if skill_key(short) == "".join(word[0] for word in long_words):
            return True
        size = len(short_words)
        return any(long_words[start : start + size] == short_words for start in range(len(long_words) - size + 1))
    return False


def check_skill_groups(names: list[str], groups: list[dict]) -> tuple[dict[str, str], list[str]]:
    """Check the model's synonym groups.

    Args:
        names: the names it was given.
        groups: its groups.

    Returns:
        Display name per name, and the problems found.
    """
    # The model may not invent skills, and its relation label is only a hint: any relation that the
    # names confirm is enough to merge.
    known = set(names)
    valid_groups = []
    problems = []
    for group in groups:
        display = group["display_name"]
        if display not in known:
            problems.append(f"rejected group with invented name '{display}'")
            continue
        members = {display}
        for member in group["members"]:
            name = member["name"]
            if name not in known:
                problems.append(f"ignored unknown name '{name}'")
            elif member["relation"] not in SAME_SKILL_RELATIONS:
                problems.append(f"kept '{name}' apart from '{display}' ({member['relation']})")
            elif not any(relation_holds(name, display, relation) for relation in SAME_SKILL_RELATIONS):
                problems.append(f"kept '{name}' apart from '{display}' ({member['relation']} not confirmed)")
            else:
                members.add(name)
        valid_groups.append((display, members))

    times_grouped = Counter(member for _, members in valid_groups for member in members)
    display_for = {}
    for display, members in valid_groups:
        for member in members:
            if times_grouped[member] == 1:
                display_for[member] = display
    problems.extend(
        f"'{name}' was in two groups, so it stays separate" for name, count in times_grouped.items() if count > 1
    )
    for name in names:
        display_for.setdefault(name, name)  # left out of all groups, or in two groups
    return display_for, problems


MAX_SKILLS_LISTED = 15


def count_skills(
    skills_per_posting: list[list[str]], display_for_key: dict[str, str], limit: int = MAX_SKILLS_LISTED
) -> list[dict]:
    """Count the most requested skills, once per posting.

    Args:
        skills_per_posting: each posting's skills.
        display_for_key: display name per matching key.
        limit: how many skills.

    Returns:
        Skills with counts and shares.
    """
    counts: Counter[str] = Counter()
    for skills in skills_per_posting:
        in_this_posting = {display_for_key.get(skill_key(skill), skill.strip()) for skill in skills if skill_key(skill)}
        counts.update(in_this_posting)
    total = len(skills_per_posting)
    return [
        {"skill": skill, "postings": count, "share": count / total if total else 0.0}
        for skill, count in counts.most_common(limit)
    ]


def count_shares(values: list[str]) -> dict:
    """Count each value and its share.

    Args:
        values: one value per posting.

    Returns:
        Postings and share per value.
    """
    counts = Counter(values)
    total = len(values)
    return {
        value: {"postings": count, "share": count / total if total else 0.0} for value, count in counts.most_common()
    }


# Words in the user's seniority answer (e.g. "mid-level") -> the level the analysis uses.
SENIORITY_WORDS = {
    "entry": ("entry", "junior", "graduate", "fresher", "intern", "trainee"),
    "senior": ("senior", "lead", "principal"),
    "mid": ("mid", "intermediate", "experienced"),
}


def seniority_level(text: str | None) -> str | None:
    """Read a seniority level from free text.

    Args:
        text: e.g. "mid-level".

    Returns:
        "entry", "mid", "senior" or None.
    """
    if not text:
        return None
    lowered = text.lower()
    for level, words in SENIORITY_WORDS.items():
        if any(word in lowered for word in words):
            return level
    return None


def requested_matches(values: list[str], requested: str | None) -> dict | None:
    """Count postings matching what was asked for.

    Args:
        values: one value per posting.
        requested: the value asked for.

    Returns:
        The count and share, or None if nothing was asked.
    """
    if not requested:
        return None
    matching = sum(1 for value in values if value == requested)
    return {"requested": requested, "postings": matching, "share": matching / len(values) if values else 0.0}
