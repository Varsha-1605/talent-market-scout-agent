"""Skill names: Python matching keys, checking the LLM's synonym groups, counting each skill once per posting;
plus work-mode and seniority shares."""

import re
from collections import Counter
from difflib import SequenceMatcher


def skill_key(name: str) -> str:
    """Matching key for a skill name: lower case, without spaces and punctuation.

    "Node.js", "nodejs" and "Node JS" share the key "nodejs". "+" and "#" are kept,
    so "C++" and "C#" stay different.
    """
    return re.sub(r"[^a-z0-9+#]", "", name.lower())


def names_by_key(skills_per_posting: list[list[str]]) -> dict[str, str]:
    """One display name per matching key: the spelling used most often in this run."""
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
    """Whole words of a name, split on spaces and hyphens only ("PL/SQL" stays one word)."""
    return [skill_key(word) for word in re.split(r"[\s\-]+", name) if skill_key(word)]


def relation_holds(name: str, display: str, relation: str) -> bool:
    """Check, from the names alone, that the model's claimed relation is true.

    - spelling: the matching keys are nearly the same and start with the same 3 characters
      ("RESTful APIs" / "REST API"; not "SQL" / "PL/SQL")
    - version: the matching keys are the same once digits are removed ("CSS3" / "CSS"; not "4G LTE" / "5G NR")
    - full_name, abbreviation: the shorter name is the initials of the longer one ("AWS" / "Amazon Web Services"),
      or its words appear, in order, as whole words in the longer one ("Azure" / "Microsoft Azure")
    """
    key, display_key = skill_key(name), skill_key(display)
    if relation == "spelling":
        similar = SequenceMatcher(None, key, display_key).ratio() >= MIN_SPELLING_SIMILARITY
        return similar and key[:3] == display_key[:3]
    if relation == "version":
        return re.sub(r"[0-9]", "", key) == re.sub(r"[0-9]", "", display_key) != ""
    if relation in ("full_name", "abbreviation"):
        short, long = sorted([name, display], key=lambda text: len(skill_key(text)))
        short_words, long_words = words_of(short), words_of(long)
        if skill_key(short) == "".join(word[0] for word in long_words):
            return True
        size = len(short_words)
        return any(long_words[start : start + size] == short_words for start in range(len(long_words) - size + 1))
    return False


def check_skill_groups(names: list[str], groups: list[dict]) -> tuple[dict[str, str], list[str]]:
    """Check the LLM's synonym groups against the names it was given.

    Returns (name -> display name, problems). Rules:
    - a group whose display name is not one of the given names is rejected (the LLM may not invent skills);
    - a member that is not one of the given names is ignored;
    - a member whose relation is part_of or related is a different skill, so it is not merged;
    - a member is merged only if a same-skill relation can be confirmed from the names (relation_holds);
      the model's label is a hint, so "Microsoft Azure" labelled spelling still merges as a full name;
    - a name the LLM put in two or more groups is unreliable, so it stays its own skill;
    - every name left out of all groups stays its own skill.
    """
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
    """Most-requested skills. Each skill counts once per posting, however often or however it is spelled there.

    Share = postings asking for the skill / postings analysed.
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
    """Count and share of each value, e.g. work modes: {"remote": {"postings": 3, "share": 0.3}, ...}."""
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
    """Map free text such as "mid-level" or "Senior" to entry, mid or senior; None if it is not recognisable."""
    if not text:
        return None
    lowered = text.lower()
    for level, words in SENIORITY_WORDS.items():
        if any(word in lowered for word in words):
            return level
    return None


def requested_matches(values: list[str], requested: str | None) -> dict | None:
    """How many analysed postings match what the request asked for (e.g. seniority "mid"); None if nothing asked."""
    if not requested:
        return None
    matching = sum(1 for value in values if value == requested)
    return {"requested": requested, "postings": matching, "share": matching / len(values) if values else 0.0}
