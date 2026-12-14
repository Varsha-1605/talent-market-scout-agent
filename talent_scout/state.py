import operator
from typing import Annotated, TypedDict


# Values are plain dicts and lists so the checkpointer can save them as JSON.
# Fields with operator.add collect entries from every node, including parallel batches.
class AgentState(TypedDict, total=False):
    request: dict
    user_id: str
    preferences: dict

    request_is_clear: bool
    clarifying_questions: list[str]
    clarifying_answers: list[str]

    role: str
    location: str
    country_code: str
    seniority: str | None

    search_plan: dict
    plan_edits: list[str]
    approved_plan: dict
    plan_changes: list[str]

    broaden_attempts: int
    adzuna_calls_used: int
    cache_hits: int
    adzuna_retries: int
    fetch_errors: list[str]
    postings: list[dict]
    repeated_ad_ids: list[str]
    postings_trimmed: bool
    data_area: str
    market_size: int | None
    salary_histogram: dict | None

    currency: str
    currency_source: str
    market_stats: dict

    batch_results: Annotated[list[dict], operator.add]
    skill_counts: list[dict]
    work_mode_shares: dict
    seniority_shares: dict
    requested_seniority_matches: dict | None
    requested_work_mode_matches: dict | None
    postings_analysed: int
    postings_with_skills: int

    paused_at: float
    paused_seconds: float

    run_started_at: float
    outlook: dict
    brief: dict

    assumptions: Annotated[list[str], operator.add]
    notes: Annotated[list[str], operator.add]

    error: str | None
