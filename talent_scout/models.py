"""Pydantic models: the request, what the LLM must return, and (later) the brief.

Models the LLM fills in have no default values, because OpenAI strict
structured output requires every field to be present in the answer.
"""

from typing import Literal

from pydantic import BaseModel, Field, model_validator

from talent_scout.settings import USE_CACHE

WorkMode = Literal["remote", "hybrid", "on-site"]
Currency = Literal["INR", "USD"]


class HiringRequest(BaseModel):
    """What the user asks for. Only role and location are required."""

    role: str = Field(min_length=1)
    location: str = Field(min_length=1)
    seniority: str | None = None
    work_mode: WorkMode | None = None
    currency: Currency | None = None
    use_cache: bool = USE_CACHE  # default from .env; the web page has a checkbox


class RequestCheck(BaseModel):
    """LLM verdict on whether the request is clear enough to search for."""

    is_clear: bool = Field(description="True only if both the role and the location are specific enough to search for.")
    reason: str = Field(description="One sentence explaining the verdict.")
    role: str = Field(description="The role as you understand it.")
    location: str = Field(description="The location as you understand it.")
    country_code: str = Field(description="Two-letter lowercase ISO country code of the location, e.g. 'in', 'us', 'gb', 'bd'.")
    clarifying_questions: list[str] | None = Field(
        min_length=1,
        max_length=3,
        description="1 to 3 short, targeted questions if the request is unclear; null if it is clear.",
    )
    location_is_broad_area: bool = Field(
        description="True if the location is a whole state, province or region; false if it is a city."
    )

    @model_validator(mode="after")
    def questions_match_verdict(self):
        if not self.is_clear and not self.clarifying_questions:
            raise ValueError("An unclear request needs 1 to 3 clarifying questions.")
        if self.is_clear and self.clarifying_questions:
            raise ValueError("A clear request must not have clarifying questions.")
        return self


class ClarifiedRequest(BaseModel):
    """The request after reading the user's answers to the clarifying questions."""

    role: str = Field(description="Specific role to search for.")
    location: str = Field(description="Location to search in, as Adzuna would understand it (city, state or region).")
    country_code: str = Field(description="Two-letter lowercase ISO country code.")
    seniority: str | None = Field(description="Seniority if stated or assumed, e.g. 'mid-level'; null if not relevant.")
    assumptions: list[str] = Field(
        description="One entry per vague or missing answer, saying what default you chose and why. Empty if none."
    )


class SearchPlan(BaseModel):
    """The search plan the user approves or edits before any posting is fetched."""

    title_variants: list[str] = Field(
        min_length=1, max_length=5, description="1 to 5 job titles employers use for this role, most common first."
    )
    location: str = Field(
        description="Where to search, as Adzuna would understand it. Empty string for the whole country."
    )
    country_code: str = Field(description="Two-letter lowercase ISO country code.")
    max_days_old: int = Field(ge=1, le=90, description="Only postings from the last N days (1 to 90).")
    target_postings: int = Field(ge=10, le=500, description="How many postings to aim for (10 to 500).")


class PlanReview(BaseModel):
    """What the user sends back at the plan pause (pause 2).

    approved=True with no edits keeps the plan; edits change single fields,
    e.g. {"max_days_old": 60}; approved=False cancels the run.
    """

    approved: bool = True
    edits: dict = Field(default_factory=dict)
