"""Model access. Structured calls retry once on malformed output, then fall back.

Gemini's free tier is limited per Google Cloud project (Flash-Lite models: 15 requests a
minute, 500 a day) and is often overloaded. So calls go down a chain of model and key
pairs: each failure moves to the next. Keys from different projects add their quotas.
"""

import os
from functools import cache

from langchain_core.exceptions import OutputParserException
from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import Runnable
from langchain_google_genai import ChatGoogleGenerativeAI
from pydantic import BaseModel, ValidationError

MODELS = [
    m.strip()
    for m in os.getenv(
        "SCOUT_MODELS", "gemini-3.5-flash-lite,gemini-3.1-flash-lite,gemini-3.8-flash"
    ).split(",")
    if m.strip()
]
MALFORMED = (OutputParserException, ValidationError)


def api_keys() -> list[str]:
    """GEMINI_API_KEY, then GEMINI_API_KEY_1, _2, ... in order, without duplicates."""
    names = ["GEMINI_API_KEY"] + [f"GEMINI_API_KEY_{i}" for i in range(1, 10)]
    return list(dict.fromkeys(k for name in names if (k := os.getenv(name, "").strip())))


def targets() -> list[tuple[str, int]]:
    """(model, key index) pairs, best model first; every key is tried before a lesser model."""
    keys = api_keys() or [""]  # an empty key fails loudly on the first call
    return [(model, i) for model in MODELS for i in range(len(keys))]


@cache
def chat(model: str, key_index: int = 0) -> BaseChatModel:
    # One transport retry only: on a 429 or 503 it is faster to move on than to wait.
    keys = api_keys() or [""]
    return ChatGoogleGenerativeAI(model=model, api_key=keys[key_index], max_retries=1, timeout=60)


def chain(build) -> Runnable:
    first, *rest = [build(chat(model, key)) for model, key in targets()]
    return first.with_fallbacks(rest) if rest else first


def structured(schema: type[BaseModel]) -> Runnable:
    """Schema-validated output. A reply that fails Pydantic validation is asked for again
    once; any other failure (quota, overload, timeout, a second bad reply) moves on."""
    return chain(
        lambda model: model.with_structured_output(schema).with_retry(
            retry_if_exception_type=MALFORMED, stop_after_attempt=2
        )
    )


def with_tools(tools: list) -> Runnable:
    return chain(lambda model: model.bind_tools(tools))


def describe() -> str:
    keys = len(api_keys())
    return f"{' > '.join(MODELS)} across {keys} API key{'s' if keys != 1 else ''}"
