"""Data shapes.

Two kinds of models live here. The LLM-facing ones (RequestAssessment, SearchPlan,
BatchAnalysis, BriefDraft) are what the model is asked to return through structured
output. The rest are built in Python, so nothing the client reads is parsed from free text.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

Confidence = Literal["High", "Medium", "Low"]
Outlook = Literal["Favourable", "Competitive", "Hard to fill"]
PayPeriod = Literal["year", "month", "hour"]


class Posting(BaseModel):
    id: str
    source: Literal["adzuna", "jsearch"] = "adzuna"
    title: str
    company: str | None = None
    location: str = ""
    created: datetime
    description: str = ""
    url: str = ""
    salary_min: float | None = None
    salary_max: float | None = None
    salary_period: str | None = None  # when the source states it
    salary_predicted: bool = False  # Adzuna's own estimate, not the employer's figure
    contract_time: str | None = None
    contract_type: str | None = None
    remote: bool = False
    query: str = ""


# ---- LLM outputs -------------------------------------------------------------------


class Question(BaseModel):
    text: str = Field(description="One short, targeted question.")
    options: list[str] = Field(
        default_factory=list,
        description="2-4 likely answers the user can pick from. Empty if open-ended.",
    )


class RequestAssessment(BaseModel):
    role: str = Field(
        description="Job title as a recruiter would search it, e.g. 'Software Engineer'."
    )
    location: str = Field(
        description="City or region to search. Empty string means the whole country."
    )
    country: str = Field(
        description="Two-letter Adzuna country code in lower case, e.g. 'in', 'us', 'gb'."
    )
    seniority: str | None = Field(
        default=None, description="e.g. junior, mid, senior. Null if not stated."
    )
    work_mode: Literal["onsite", "remote", "hybrid", "any"] = "any"
    currency: str | None = Field(
        default=None, description="ISO currency the user asked for, else null."
    )
    pay_period: PayPeriod | None = Field(
        default=None, description="Pay period the user asked for, else null."
    )
    is_clear: bool = Field(description="True only if role family and search area are unambiguous.")
    questions: list[Question] = Field(
        default_factory=list, description="1-3 questions when is_clear is false. Empty otherwise."
    )
    assumptions: list[str] = Field(default_factory=list, description="Anything you had to assume.")


class SearchPlan(BaseModel):
    titles: list[str] = Field(description="2-3 job title variants employers actually use.")
    location: str = Field(
        description="Adzuna 'where' value. Empty string searches the whole country."
    )
    country: str
    max_days_old: int = Field(description="Only postings newer than this many days (7-90).")
    target_postings: int = Field(description="How many postings to aim for (50-300).")
    exclude: list[str] = Field(
        default_factory=list,
        description="Words that mark a posting as the wrong role, e.g. 'civil'.",
    )
    rationale: str = Field(description="One sentence on why this plan fits the request.")


class PostingTags(BaseModel):
    id: str
    relevant: bool = Field(
        description="False if the posting is a different role from the one requested."
    )
    seniority: Literal["intern", "junior", "mid", "senior", "lead", "unknown"] = "unknown"
    skills: list[str] = Field(
        default_factory=list, description="Skills and tools the posting asks for."
    )
    pay_period: Literal["year", "month", "week", "day", "hour", "unknown"] = Field(
        default="unknown", description="Pay period the text states for its salary, if any."
    )
    pay_min: float | None = Field(
        default=None, description="Lowest salary the text states, as a plain number. Null if none."
    )
    pay_max: float | None = Field(
        default=None, description="Highest salary the text states, as a plain number. Null if none."
    )


class BatchAnalysis(BaseModel):
    postings: list[PostingTags]


class InsightDraft(BaseModel):
    text: str = Field(
        description="One specific finding. Every number must be copied from the cited facts."
    )
    fact_ids: list[str] = Field(description="IDs of the facts this finding rests on, e.g. ['F3'].")


class BriefDraft(BaseModel):
    summary: str = Field(description="2-3 sentences on the market for this role and location.")
    insights: list[InsightDraft] = Field(description="4-7 findings.")
    job_title: str = Field(description="Suggested ad title, chosen from the candidate titles.")
    lead_skills: list[str] = Field(description="3-6 skills to lead the job description with.")
    outlook_reason: str = Field(description="One line explaining the given hiring outlook.")


# ---- Built by Python ---------------------------------------------------------------


class Clarification(BaseModel):
    question: str
    answer: str


class Fact(BaseModel):
    """A number computed from postings. Insights may only cite facts."""

    id: str
    label: str
    value: str
    postings: int
    confidence: Confidence
    posting_ids: list[str] = Field(default_factory=list)


class Insight(BaseModel):
    text: str
    confidence: Confidence
    postings: int
    evidence: list[str]


class SalaryBand(BaseModel):
    currency: str
    period: PayPeriod
    low: float
    median: float
    high: float
    postings_with_pay: int
    disclosed_share: float


class Recommendations(BaseModel):
    job_title: str
    salary_band: SalaryBand | None
    lead_skills: list[str]


class HiringOutlook(BaseModel):
    rating: Outlook
    reason: str
    signals: list[str]
    confidence: Confidence


class RunNotes(BaseModel):
    questions: list[Clarification]
    postings_fetched: int
    postings_unique: int
    postings_analysed: int
    postings_relevant: int
    market_total: int
    sources: list[str]
    searches: list[str]
    retries: int
    assumptions: list[str]
    model: str


class MarketBrief(BaseModel):
    role: str
    location: str
    generated_at: datetime
    summary: str
    insights: list[Insight]
    recommendations: Recommendations
    outlook: HiringOutlook
    run_notes: RunNotes
    facts: list[Fact]
