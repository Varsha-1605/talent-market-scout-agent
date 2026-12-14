"""Singular and plural wording for templated text: "1 posting", "1,234 postings"."""


def count_of(count: int, noun: str, plural: str | None = None) -> str:
    """The count with its noun. The plural is noun + "s" unless given ("salary", "salaries")."""
    return f"{count:,} {noun if count == 1 else plural or noun + 's'}"


def pick_verb(count: int, singular: str, plural: str) -> str:
    """The verb that agrees with the count: pick_verb(1, "shows", "show") -> "shows"."""
    return singular if count == 1 else plural


def singular_basis(basis: str) -> str:
    """A count's label for a count of 1: "postings that disclose pay" -> "posting that discloses pay"."""
    return (
        basis.replace("postings that disclose", "posting that discloses")
        .replace("postings that state", "posting that states")
        .replace("postings", "posting")
        .replace("salaries", "salary")
        .replace("jobs", "job")
    )
