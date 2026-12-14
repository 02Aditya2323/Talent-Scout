"""Model access. Structured calls retry once on malformed output, then fall back."""

import os
from functools import cache

from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import Runnable
from langchain_google_genai import ChatGoogleGenerativeAI
from pydantic import BaseModel

PRIMARY = os.getenv("SCOUT_MODEL", "gemini-4-hydrogen")
FALLBACK = os.getenv("SCOUT_FALLBACK_MODEL", "gemini-3.8-flash")


@cache
def chat(model: str = PRIMARY) -> BaseChatModel:
    return ChatGoogleGenerativeAI(model=model, max_retries=3, timeout=90)


def structured(schema: type[BaseModel]) -> Runnable:
    """Schema-validated output from the primary model, falling back to the second model.

    `with_retry` re-asks when Gemini returns JSON that fails Pydantic validation;
    `with_fallbacks` switches model if the primary keeps failing or is unavailable.
    """
    primary = chat(PRIMARY).with_structured_output(schema).with_retry(stop_after_attempt=2)
    if FALLBACK == PRIMARY:
        return primary
    fallback = chat(FALLBACK).with_structured_output(schema).with_retry(stop_after_attempt=2)
    return primary.with_fallbacks([fallback])


def with_tools(tools: list) -> Runnable:
    primary = chat(PRIMARY).bind_tools(tools)
    if FALLBACK == PRIMARY:
        return primary
    return primary.with_fallbacks([chat(FALLBACK).bind_tools(tools)])
