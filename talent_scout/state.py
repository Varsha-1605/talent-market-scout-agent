"""The graph state: every field the nodes read or write.

Values are plain dicts and lists (not Pydantic objects) so the checkpointer
can save them as JSON. Fields with a reducer (operator.add) collect entries
from every node instead of being overwritten.
"""

import operator
from typing import Annotated, TypedDict


class AgentState(TypedDict, total=False):
    # Input
    request: dict  # HiringRequest as a dict: role, location, seniority, work_mode, currency, use_cache
    user_id: str  # whose saved preferences to load
    preferences: dict  # saved currency, default location, seniority

    # Clarify decision
    request_is_clear: bool  # result of check_request; drives route_after_check
    clarifying_questions: list[str]  # questions shown at pause 1
    clarifying_answers: list[str]  # the user's answers from the resume

    # The request once resolved
    role: str
    location: str
    country_code: str  # two-letter code Adzuna uses, e.g. "in", "us"
    seniority: str | None

    # Plan
    search_plan: dict  # SearchPlan as a dict (after the user's edits)
    plan_edits: list[str]  # edits the user made at pause 2, e.g. "max_days_old: 30 -> 60"

    # Fetch
    adzuna_calls_used: int
    postings: list[dict]  # cleaned postings
    market_size: int | None  # Adzuna's total count of matching jobs (market-wide, not what we fetched)

    # Collected along the way (each node adds to these)
    assumptions: Annotated[list[str], operator.add]
    notes: Annotated[list[str], operator.add]

    # Failure
    error: str | None  # clear message when the run cannot finish
