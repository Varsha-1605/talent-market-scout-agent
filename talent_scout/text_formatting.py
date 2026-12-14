def count_of(count: int, noun: str, plural: str | None = None) -> str:
    """Write a count with its noun.

    Args:
        count: the number.
        noun: singular form.
        plural: if not noun + "s".

    Returns:
        E.g. "1,234 postings".
    """
    return f"{count:,} {noun if count == 1 else plural or noun + 's'}"


def pick_verb(count: int, singular: str, plural: str) -> str:
    """Pick the verb that agrees with a count.

    Args:
        count: the number.
        singular: e.g. "shows".
        plural: e.g. "show".

    Returns:
        One of the two.
    """
    return singular if count == 1 else plural


def singular_basis(basis: str) -> str:
    """Make a count's label singular.

    Args:
        basis: e.g. "postings that disclose pay".

    Returns:
        E.g. "posting that discloses pay".
    """
    return (
        basis.replace("postings that disclose", "posting that discloses")
        .replace("postings that state", "posting that states")
        .replace("postings", "posting")
        .replace("salaries", "salary")
        .replace("jobs", "job")
    )
