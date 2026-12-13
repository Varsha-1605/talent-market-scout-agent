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


class StatedPay(BaseModel):
    """Pay explicitly written in a posting's text. Python checks pay_quote against the posting and parses it."""

    min: float | None = Field(description="Lowest amount as written, or null.")
    max: float | None = Field(description="Highest amount as written, or null.")
    period: Literal["year", "month", "hour", "unknown"] = Field(description="Pay period stated in the text.")
    currency: str | None = Field(description="Three-letter currency code if stated or obvious (e.g. INR for LPA), else null.")
    pay_quote: str = Field(description="The exact words from the posting that state the pay, copied character for character.")


class PostingAnalysis(BaseModel):
    """What the fast model reads from one posting."""

    posting_id: str = Field(description="The posting's id exactly as given.")
    skills: list[str] = Field(
        description="Skills, tools, technologies, methods and certifications the posting asks for, using their common "
        "canonical names (e.g. 'PostgreSQL', 'Microsoft Excel', 'Power BI'). Each skill once. Empty if none."
    )
    work_mode: Literal["remote", "hybrid", "on-site", "unknown"] = Field(
        description="Only if the posting says so; otherwise unknown."
    )
    seniority: Literal["entry", "mid", "senior", "unknown"] = Field(
        description="From the title or years of experience: entry (0-2 years, junior, graduate), mid (3-5 years), "
        "senior (6+ years, senior, lead, principal); unknown if not stated."
    )
    stated_pay: StatedPay | None = Field(description="Only if pay is explicitly written in the text; otherwise null.")


class BatchAnalysis(BaseModel):
    """The fast model's answer for one batch of postings: one entry per posting."""

    postings: list[PostingAnalysis]


class SkillGroupMember(BaseModel):
    name: str = Field(description="A name from the list, copied exactly.")
    relation: Literal["spelling", "abbreviation", "full_name", "version", "part_of", "related"] = Field(
        description="How this name relates to the display name. part_of: a tool, product or specialism inside it. "
        "related: a different skill in the same area."
    )


class SkillGroup(BaseModel):
    display_name: str = Field(description="The name to report, copied exactly from the list.")
    members: list[SkillGroupMember] = Field(description="The other names from the list in this group.")


class SkillGroups(BaseModel):
    """Spelling variants and synonyms grouped under one name. Python checks every group."""

    groups: list[SkillGroup] = Field(description="Only groups of 2 or more names that mean the same skill.")


class PlanReview(BaseModel):
    """What the user sends back at the plan pause (pause 2).

    approved=True with no edits keeps the plan; edits change single fields,
    e.g. {"max_days_old": 60}; approved=False cancels the run.
    """

    approved: bool = True
    edits: dict = Field(default_factory=dict)
