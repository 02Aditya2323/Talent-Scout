"""Graph state and run context."""

import operator
import re
from dataclasses import dataclass
from typing import Annotated, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages

from .schemas import (
    BriefDraft,
    Clarification,
    MarketBrief,
    Posting,
    PostingTags,
    RequestAssessment,
    SearchPlan,
)
from .stats import Market

CITY_ALIASES = {
    "bengaluru": "bangalore",
    "bombay": "mumbai",
    "gurugram": "gurgaon",
    "new delhi": "delhi",
    "madras": "chennai",
    "new york city": "new york",
}


def _norm(text: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def fingerprint(posting: Posting) -> str:
    """Same job, same employer, same city: one posting, whichever board or API it came from."""
    city = _norm(posting.location.split(",")[0])
    city = CITY_ALIASES.get(city, city)
    return "|".join((_norm(posting.title), _norm(posting.company), city))


def merge_postings(old: dict[str, Posting], new: dict[str, Posting]) -> dict[str, Posting]:
    """Reducer: a retry adds postings without duplicating ones already found."""
    merged = dict(old)
    for posting in new.values():
        merged.setdefault(fingerprint(posting), posting)
    return merged


def merge_dicts(old: dict, new: dict) -> dict:
    return {**old, **new}


class ScoutState(TypedDict, total=False):
    # Intake
    request: str  # the hiring request as typed
    prefs: dict  # long-term preferences loaded from the Store
    # Clarify
    assessment: RequestAssessment  # parsed request, rewritten after each answer
    clarifications: Annotated[list[Clarification], operator.add]  # every question and answer
    clarify_rounds: int  # pauses so far; capped so a vague user cannot loop forever
    # Plan and fetch
    plan: SearchPlan  # current plan; replaced when the search is broadened
    attempt: int  # fetch attempts so far (1 = first try, 3 = two retries used)
    messages: Annotated[list[AnyMessage], add_messages]  # tool-calling exchange only
    postings: Annotated[dict[str, Posting], merge_postings]  # deduped by fingerprint
    fetched: Annotated[int, operator.add]  # raw count before dedupe
    market_total: int  # Adzuna's total match count across searches (max per search)
    searches: Annotated[list[str], operator.add]  # one line per tool call, for run notes
    sources: list[str]  # job APIs that returned ads on this run
    candidates: list[str]  # ids that pass the title filter, kept across retries
    fetch_failed: bool  # every call failed with a non-retryable error (e.g. bad API key)
    # Analyse
    tags: Annotated[dict[str, PostingTags], merge_dicts]  # LLM tags per posting, from batches
    market: Market  # computed numbers, facts and outlook
    # Write
    draft: BriefDraft
    feedback: list[str]  # grounding-check failures sent back to the writer
    drafts: int  # write attempts so far
    brief: MarketBrief
    markdown: str
    notes: Annotated[list[str], operator.add]  # assumptions and anything the brief must admit


class BatchInput(TypedDict):
    """What one parallel analysis branch receives through Send."""

    batch_id: int
    role: str
    titles: list[str]
    postings: list[Posting]


@dataclass
class ScoutContext:
    """Per-run settings that are not state: they never change during the run."""

    user_id: str = "default"
    review_plan: bool = True
