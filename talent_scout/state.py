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
    approved_titles: list[str]  # the title variants the user approved (broadening may add more to the plan)
    plan_changes: list[str]  # the same edits in plain words, e.g. "Date range: 30 → 60 days"

    # Fetch
    broaden_attempts: int  # 0 to 2; drives route_after_fetch
    adzuna_calls_used: int  # real Adzuna calls so far, checked against MAX_ADZUNA_CALLS_PER_RUN
    cache_hits: int  # Adzuna responses served from the 24-hour disk cache
    adzuna_retries: int  # retries after 429, 5xx or timeouts
    fetch_errors: list[str]  # Adzuna errors from the latest fetch (empty if none)
    postings: list[dict]  # relevant postings, de-duplicated, across all fetches
    repeated_ad_ids: list[str]  # ids of relevant ads left out as repeats of one already kept
    postings_trimmed: bool  # True when only the most recent postings were kept (more matched than the target)
    data_area: str  # the area the fetched data covers (may be wider than the request after broadening)
    market_size: int | None  # Adzuna's total count of matching jobs (market-wide, not what we fetched)
    salary_histogram: dict | None  # Adzuna's market-wide salary histogram {salary bucket: job count}, local currency

    # Analysis (plain Python)
    currency: str  # "INR" or "USD", annual pay
    currency_source: str  # "request", "saved preference" or "country default"
    market_stats: dict  # fetched_postings section (pay, recency, employers) and adzuna_market section, kept apart;
    # pay is filled in by merge_batch_results

    # Parallel batch analysis (Send fan-out)
    batch_results: Annotated[list[dict], operator.add]  # one entry per batch; the reducer merges the parallel results
    skill_counts: list[dict]  # top skills: skill, postings asking for it, share
    work_mode_shares: dict  # remote / hybrid / on-site / unknown -> postings, share
    seniority_shares: dict  # entry / mid / senior / unknown -> postings, share
    requested_seniority_matches: dict | None  # postings matching the requested seniority, if one was given
    requested_work_mode_matches: dict | None  # postings matching the requested work mode, if one was given
    postings_analysed: int  # postings the model returned an analysis for
    postings_with_skills: int  # analysed postings that name at least one concrete skill

    # Time spent waiting for the user, left out of the processing time
    paused_at: float  # Unix time, set by the node just before a pause
    paused_seconds: float  # total of both pauses

    # Outlook and brief
    run_started_at: float  # Unix time, set by load_preferences; the brief records the total run time
    outlook: dict  # label (decided in Python), signals with value, level and source
    brief: dict  # MarketBrief as a dict

    # Collected along the way (each node adds to these)
    assumptions: Annotated[list[str], operator.add]
    notes: Annotated[list[str], operator.add]

    # Failure
    error: str | None  # clear message when the run cannot finish
