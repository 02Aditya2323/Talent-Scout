"""Model access. Structured calls retry once on malformed output, then fall back.

Gemini's free tier caps each model at a small number of requests a day and is often
overloaded, so a chain of models is configured: each failure moves to the next one.
"""

import os
from functools import cache

from langchain_core.exceptions import OutputParserException
from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import Runnable
from langchain_google_genai import ChatGoogleGenerativeAI
from pydantic import BaseModel, ValidationError

PRIMARY = os.getenv("SCOUT_MODEL", "gemini-3.5-flash-lite")
FALLBACKS = [
    m.strip()
    for m in os.getenv("SCOUT_FALLBACK_MODELS", "gemini-3.1-flash-lite,gemini-3.8-flash").split(",")
    if m.strip() and m.strip() != PRIMARY
]
MALFORMED = (OutputParserException, ValidationError)


@cache
def chat(model: str = PRIMARY) -> BaseChatModel:
    # One transport retry only: on a 429 or 503 it is faster to switch model than to wait.
    return ChatGoogleGenerativeAI(model=model, max_retries=1, timeout=60)


def chain(build) -> Runnable:
    first = build(PRIMARY)
    return first.with_fallbacks([build(m) for m in FALLBACKS]) if FALLBACKS else first


def structured(schema: type[BaseModel]) -> Runnable:
    """Schema-validated output. A reply that fails Pydantic validation is asked for again
    once; any other failure (quota, overload, timeout, a second bad reply) moves on."""
    return chain(
        lambda model: (
            chat(model)
            .with_structured_output(schema)
            .with_retry(retry_if_exception_type=MALFORMED, stop_after_attempt=2)
        )
    )


def with_tools(tools: list) -> Runnable:
    return chain(lambda model: chat(model).bind_tools(tools))


def describe() -> str:
    return PRIMARY + (f" (fallbacks {', '.join(FALLBACKS)})" if FALLBACKS else "")
